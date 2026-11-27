"""
worker/telemetry.py
===================
Celery signal hooks for OpenTelemetry W3C TraceContext propagation,
structured log trace correlation, and worker Prometheus metrics export (Day 24).
"""
from __future__ import annotations

import os
from typing import Any

import structlog
from app.core.config import settings
from app.core.logging import configure_logging
from app.core.metrics import start_worker_metrics_server
from app.core.tracing import (
    configure_tracing,
    extract_trace_context,
    get_current_trace_ids,
    get_tracer,
    install_sqlalchemy_tracing,
    record_span_exception,
    shutdown_tracing,
)
from celery.signals import (
    before_task_publish,
    task_failure,
    task_postrun,
    task_prerun,
    worker_process_init,
    worker_ready,
    worker_shutdown,
)
from opentelemetry import context as otel_context
from opentelemetry import trace as otel_trace
from opentelemetry.trace import SpanKind, Status, StatusCode

log = structlog.get_logger(__name__)

_SIGNALS_REGISTERED = False


def on_before_task_publish(
    sender: str | None = None,
    headers: dict[str, Any] | None = None,
    **kwargs: Any,
) -> None:
    """Inject active W3C traceparent/tracestate headers into Celery task messages."""
    if headers is None or not settings.OTEL_ENABLED:
        return
    from app.core.tracing import inject_trace_headers

    headers.update(inject_trace_headers())


def on_task_prerun(
    sender: Any = None,
    task_id: str | None = None,
    task: Any = None,
    **kwargs: Any,
) -> None:
    """Extract parent trace context, open CONSUMER span, and bind trace IDs to logs."""
    task_obj = task or sender
    task_name = getattr(task_obj, "name", None) or str(sender or "celery.task")
    req = getattr(task_obj, "request", None)
    raw_headers = getattr(req, "headers", None) if req is not None else None
    delivery_info = getattr(req, "delivery_info", None) if req is not None else None
    queue_name = (
        delivery_info.get("routing_key", "default")
        if isinstance(delivery_info, dict)
        else "default"
    )

    if settings.OTEL_ENABLED:
        parent_ctx = extract_trace_context(
            raw_headers if isinstance(raw_headers, dict) else None
        )
        span = get_tracer("notebook_clone.celery").start_span(
            f"celery.task/{task_name}",
            context=parent_ctx,
            kind=SpanKind.CONSUMER,
            attributes={
                "messaging.system": "celery",
                "messaging.destination.name": str(queue_name),
                "messaging.message.id": str(task_id or ""),
                "celery.task_name": task_name,
            },
        )
        token = otel_context.attach(otel_trace.set_span_in_context(span, parent_ctx))
        if req is not None:
            req._otel_span = span
            req._otel_token = token

    trace_id_hex, span_id_hex = get_current_trace_ids()
    log_ctx: dict[str, Any] = {"celery_task": task_name}
    if task_id:
        log_ctx["celery_task_id"] = str(task_id)
    if trace_id_hex:
        log_ctx["trace_id"] = trace_id_hex
    if span_id_hex:
        log_ctx["span_id"] = span_id_hex
    structlog.contextvars.bind_contextvars(**log_ctx)


def on_task_failure(
    sender: Any = None,
    task_id: str | None = None,
    exception: BaseException | None = None,
    **kwargs: Any,
) -> None:
    """Record exception details on active Celery task span."""
    task_obj = sender
    req = getattr(task_obj, "request", None)
    span = getattr(req, "_otel_span", None) if req is not None else None
    if span is not None and exception is not None:
        record_span_exception(span, exception)


def on_task_postrun(
    sender: Any = None,
    task_id: str | None = None,
    task: Any = None,
    state: str | None = None,
    **kwargs: Any,
) -> None:
    """Close Celery task span, detach OTel context, and clear structlog bindings."""
    task_obj = task or sender
    req = getattr(task_obj, "request", None)
    if req is not None:
        span = getattr(req, "_otel_span", None)
        token = getattr(req, "_otel_token", None)
        if span is not None:
            if state and state.upper() == "FAILURE":
                span.set_status(Status(StatusCode.ERROR, "Celery task failure"))
            elif state and state.upper() == "SUCCESS":
                span.set_status(Status(StatusCode.OK))
            span.end()
            req._otel_span = None
        if token is not None:
            otel_context.detach(token)
            req._otel_token = None
    structlog.contextvars.unbind_contextvars(
        "celery_task", "celery_task_id", "trace_id", "span_id"
    )


def on_worker_process_init(**kwargs: Any) -> None:
    """Initialize logging, tracing, and DB hooks inside forked worker child processes."""
    configure_logging()
    service_name = os.getenv("OTEL_SERVICE_NAME", "notebook-worker")
    configure_tracing(service_name=service_name)
    try:
        from app.db.session import engine

        install_sqlalchemy_tracing(engine.sync_engine)
    except Exception:
        pass


def on_worker_ready(**kwargs: Any) -> None:
    """Expose optional Prometheus worker HTTP server when CELERY_METRICS_PORT > 0."""
    port = int(os.getenv("CELERY_METRICS_PORT", str(settings.CELERY_METRICS_PORT or 0)))
    if port > 0:
        start_worker_metrics_server(port)


def on_worker_shutdown(**kwargs: Any) -> None:
    """Flush pending OpenTelemetry spans on worker exit."""
    shutdown_tracing()


def register_celery_telemetry() -> None:
    """Connect Celery telemetry signal handlers idempotently."""
    global _SIGNALS_REGISTERED
    if _SIGNALS_REGISTERED:
        return
    before_task_publish.connect(on_before_task_publish, weak=False)
    task_prerun.connect(on_task_prerun, weak=False)
    task_failure.connect(on_task_failure, weak=False)
    task_postrun.connect(on_task_postrun, weak=False)
    worker_process_init.connect(on_worker_process_init, weak=False)
    worker_ready.connect(on_worker_ready, weak=False)
    worker_shutdown.connect(on_worker_shutdown, weak=False)
    _SIGNALS_REGISTERED = True
