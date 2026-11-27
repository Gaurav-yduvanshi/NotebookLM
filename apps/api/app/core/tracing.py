"""
apps/api/app/core/tracing.py
============================
OpenTelemetry distributed tracing, W3C TraceContext propagation, and SQLAlchemy
span instrumentation shared across the FastAPI gateway and Celery workers (Day 24).

Placed in `app/core/` so API, LLMGateway, Studio TTS, and Celery workers
(`worker-io`, `worker-ml`) share identical trace propagation without import cycles.
"""
from __future__ import annotations

import os
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import structlog
from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace import Span as SdkSpan
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter,
)
from opentelemetry.sdk.trace.sampling import TraceIdRatioBased
from opentelemetry.trace import Span, SpanKind, Status, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from app.core.config import settings

try:
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
except ImportError:  # pragma: no cover - optional in minimal builds
    OTLPSpanExporter = None  # type: ignore[assignment,misc]

log = structlog.get_logger(__name__)

_PROPAGATOR = TraceContextTextMapPropagator()
_TRACING_LOCK = threading.Lock()
_TRACER_PROVIDER: TracerProvider | None = None
_ACTIVE_EXPORTER_PROCESSOR: _HotSwappableSpanProcessor | None = None
_INSTRUMENTED_ENGINES: set[int] = set()


class _HotSwappableSpanProcessor(SpanProcessor):
    """Thread-safe delegating SpanProcessor enabling deterministic test swaps.

    OpenTelemetry allows setting the global TracerProvider only once per process;
    routing exports through a hot-swappable delegate allows tests to attach an
    InMemorySpanExporter without triggering global provider override warnings.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._delegate: SpanProcessor | None = None

    def set_delegate(self, processor: SpanProcessor | None) -> None:
        with self._lock:
            old = self._delegate
            self._delegate = processor
        if old is not None:
            try:
                old.shutdown()
            except Exception:
                pass

    def on_start(
        self,
        span: SdkSpan,
        parent_context: Context | None = None,
    ) -> None:
        delegate = self._delegate
        if delegate is not None:
            delegate.on_start(span, parent_context)

    def on_end(self, span: ReadableSpan) -> None:
        delegate = self._delegate
        if delegate is not None:
            delegate.on_end(span)

    def shutdown(self) -> None:
        self.set_delegate(None)

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        delegate = self._delegate
        if delegate is not None:
            return bool(delegate.force_flush(timeout_millis))
        return True


def _build_exporter(exporter_type: str, otlp_endpoint: str) -> SpanExporter | None:
    kind = (exporter_type or "none").strip().lower()
    if kind == "none":
        return None
    if kind == "console":
        return ConsoleSpanExporter()
    if kind == "otlp":
        if OTLPSpanExporter is None:
            log.warning("otel.otlp_exporter_unavailable")
            return None
        endpoint = otlp_endpoint.strip() or "http://localhost:4318/v1/traces"
        return OTLPSpanExporter(endpoint=endpoint)
    log.warning("otel.unknown_exporter_type", exporter_type=exporter_type)
    return None


def configure_tracing(
    *,
    service_name: str | None = None,
    exporter_type: str | None = None,
    otlp_endpoint: str | None = None,
    sample_ratio: float | None = None,
    span_exporter: SpanExporter | None = None,
    force: bool = False,
) -> TracerProvider | None:
    """Configure OpenTelemetry TracerProvider idempotently (or replace exporter in tests)."""
    global _TRACER_PROVIDER, _ACTIVE_EXPORTER_PROCESSOR

    if not settings.OTEL_ENABLED and span_exporter is None:
        return None

    svc = (
        service_name
        or os.getenv("OTEL_SERVICE_NAME", settings.OTEL_SERVICE_NAME)
        or "notebook-api"
    )
    exp_type = (
        exporter_type or os.getenv("OTEL_EXPORTER_TYPE", settings.OTEL_EXPORTER_TYPE) or "none"
    )
    endpoint = (
        otlp_endpoint
        or os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", settings.OTEL_EXPORTER_OTLP_ENDPOINT)
        or "http://localhost:4318/v1/traces"
    )
    ratio = (
        settings.OTEL_TRACES_SAMPLER_RATIO
        if sample_ratio is None
        else max(0.0, min(1.0, float(sample_ratio)))
    )

    with _TRACING_LOCK:
        if _TRACER_PROVIDER is not None and not force:
            return _TRACER_PROVIDER

        if _TRACER_PROVIDER is None:
            resource = Resource.create(
                {
                    "service.name": svc,
                    "service.version": "0.1.0",
                    "deployment.environment": settings.APP_ENV,
                }
            )
            processor = _HotSwappableSpanProcessor()
            provider = TracerProvider(
                resource=resource,
                sampler=TraceIdRatioBased(ratio),
            )
            provider.add_span_processor(processor)
            # Only install globally once; if a test runner already set one, keep functioning
            existing = trace.get_tracer_provider()
            if not isinstance(existing, TracerProvider):
                trace.set_tracer_provider(provider)
                _TRACER_PROVIDER = provider
                _ACTIVE_EXPORTER_PROCESSOR = processor
            else:
                _TRACER_PROVIDER = existing
                _ACTIVE_EXPORTER_PROCESSOR = processor
                existing.add_span_processor(processor)

        assert _ACTIVE_EXPORTER_PROCESSOR is not None
        if span_exporter is not None:
            _ACTIVE_EXPORTER_PROCESSOR.set_delegate(SimpleSpanProcessor(span_exporter))
        else:
            resolved_exporter = _build_exporter(exp_type, endpoint)
            if resolved_exporter is not None:
                _ACTIVE_EXPORTER_PROCESSOR.set_delegate(
                    BatchSpanProcessor(resolved_exporter)
                )
            else:
                _ACTIVE_EXPORTER_PROCESSOR.set_delegate(None)

        return _TRACER_PROVIDER


def reset_tracing_for_tests() -> None:
    """Detach any active test span exporter cleanly."""
    if _ACTIVE_EXPORTER_PROCESSOR is not None:
        _ACTIVE_EXPORTER_PROCESSOR.set_delegate(None)


def shutdown_tracing() -> None:
    """Flush and shut down active OpenTelemetry span processors."""
    if _ACTIVE_EXPORTER_PROCESSOR is not None:
        _ACTIVE_EXPORTER_PROCESSOR.force_flush()
        _ACTIVE_EXPORTER_PROCESSOR.shutdown()


def get_tracer(name: str = "notebook_clone") -> trace.Tracer:
    """Return an OpenTelemetry Tracer bound to the active provider."""
    if _TRACER_PROVIDER is not None:
        return _TRACER_PROVIDER.get_tracer(name)
    return trace.get_tracer(name)


def get_current_trace_ids() -> tuple[str | None, str | None]:
    """Return active (trace_id_hex, span_id_hex), or (None, None) when uninstrumented."""
    span = trace.get_current_span()
    ctx = span.get_span_context()
    if ctx is None or not ctx.is_valid:
        return None, None
    return f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}"


def extract_trace_context(headers: Mapping[str, Any] | None) -> Context:
    """Extract W3C traceparent/tracestate context from an HTTP or Celery header mapping."""
    if not headers:
        return otel_context.get_current()
    carrier: dict[str, str] = {}
    for key, val in headers.items():
        if isinstance(key, str) and val is not None:
            carrier[key.lower()] = str(val)
    return _PROPAGATOR.extract(carrier=carrier)


def inject_trace_headers(headers: Mapping[str, Any] | None = None) -> dict[str, str]:
    """Inject active W3C traceparent/tracestate headers into an outbound carrier dict."""
    carrier: dict[str, str] = {}
    if headers:
        for key, val in headers.items():
            if isinstance(key, str) and val is not None:
                carrier[key] = str(val)
    if settings.OTEL_ENABLED:
        _PROPAGATOR.inject(carrier=carrier)
    return carrier


def record_span_exception(span: Span | None, exc: BaseException) -> None:
    """Record an exception and error status on an OpenTelemetry span safely."""
    if span is None:
        return
    try:
        span.record_exception(exc)
        span.set_status(Status(StatusCode.ERROR, str(exc)))
    except Exception:
        pass


@contextmanager
def start_span(
    name: str,
    *,
    tracer_name: str = "notebook_clone",
    kind: SpanKind = SpanKind.INTERNAL,
    attributes: Mapping[str, Any] | None = None,
    context: Context | None = None,
) -> Iterator[Span | None]:
    """Context manager creating a child span when OTEL_ENABLED is True."""
    if not settings.OTEL_ENABLED:
        yield None
        return

    tracer = get_tracer(tracer_name)
    cleaned_attrs = (
        {k: v for k, v in attributes.items() if v is not None}
        if attributes
        else None
    )
    with tracer.start_as_current_span(
        name,
        context=context,
        kind=kind,
        attributes=cleaned_attrs,
    ) as span:
        try:
            yield span
        except BaseException as exc:
            record_span_exception(span, exc)
            raise


def install_sqlalchemy_tracing(sync_engine: Any) -> None:
    """Attach lightweight SQLAlchemy query span hooks onto a sync Engine idempotently."""
    engine_id = id(sync_engine)
    if engine_id in _INSTRUMENTED_ENGINES:
        return

    from sqlalchemy import event

    def _before_cursor_execute(
        conn: Any,
        cursor: Any,  # noqa: ARG001
        statement: str,
        parameters: Any,  # noqa: ARG001
        context: Any,  # noqa: ARG001
        executemany: bool,
    ) -> None:
        if not settings.OTEL_ENABLED:
            return
        stmt_clean = " ".join((statement or "").split())
        op = stmt_clean.split(" ", 1)[0].upper() if stmt_clean else "SQL"
        span = get_tracer("notebook_clone.db").start_span(
            f"db.{op}",
            kind=SpanKind.CLIENT,
            context=otel_context.get_current(),
            attributes={
                "db.system": "postgresql",
                "db.operation": op,
                "db.statement": stmt_clean[:300],
                "db.executemany": bool(executemany),
            },
        )
        stack: list[Span] = conn.info.setdefault("_otel_db_spans", [])
        stack.append(span)

    def _after_cursor_execute(
        conn: Any,
        cursor: Any,  # noqa: ARG001
        statement: str,  # noqa: ARG001
        parameters: Any,  # noqa: ARG001
        context: Any,  # noqa: ARG001
        executemany: bool,  # noqa: ARG001
    ) -> None:
        stack: list[Span] | None = conn.info.get("_otel_db_spans")
        if stack:
            span = stack.pop()
            span.set_status(Status(StatusCode.OK))
            span.end()

    def _handle_error(exception_context: Any) -> None:
        conn = getattr(exception_context, "connection", None)
        if conn is None:
            return
        stack: list[Span] | None = conn.info.get("_otel_db_spans")
        if stack:
            span = stack.pop()
            exc = getattr(exception_context, "original_exception", None) or getattr(
                exception_context, "sqlalchemy_exception", None
            )
            if isinstance(exc, BaseException):
                record_span_exception(span, exc)
            span.end()

    event.listen(sync_engine, "before_cursor_execute", _before_cursor_execute)
    event.listen(sync_engine, "after_cursor_execute", _after_cursor_execute)
    event.listen(sync_engine, "handle_error", _handle_error)
    _INSTRUMENTED_ENGINES.add(engine_id)
