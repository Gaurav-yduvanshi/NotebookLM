"""
apps/api/app/core/metrics.py
============================
Centralized Prometheus metrics registry and fail-safe instrumentation helpers (Day 24).

Placed in `app/core/` so FastAPI API Gateway, LLMGateway, Studio TTS, and Celery
workers (`worker-io`, `worker-ml`) share identical metric families and low-cardinality
label schemas without circular imports.

Supports both single-process `prometheus_client.REGISTRY` (development & unit tests)
and `PROMETHEUS_MULTIPROC_DIR` aggregation (multi-worker Uvicorn / prefork Celery).
"""
from __future__ import annotations

import functools
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, Literal, TypeVar, cast

import structlog

log = structlog.get_logger(__name__)

try:
    from prometheus_client import (
        CONTENT_TYPE_LATEST,
        REGISTRY,
        CollectorRegistry,
        Counter,
        Gauge,
        Histogram,
        generate_latest,
        multiprocess,
        start_http_server,
    )

    _PROMETHEUS_AVAILABLE = True
except ImportError:  # pragma: no cover - fallback for stripped environments
    _PROMETHEUS_AVAILABLE = False
    CONTENT_TYPE_LATEST = "text/plain; version=0.0.4; charset=utf-8"
    REGISTRY = None  # type: ignore[assignment]
    CollectorRegistry = None  # type: ignore[assignment,misc]
    multiprocess = None  # type: ignore[assignment]
    start_http_server = None  # type: ignore[assignment]


class _NoopMetric:
    """No-op stand-in used only when prometheus_client is absent."""

    def labels(self, *args: Any, **kwargs: Any) -> _NoopMetric:  # noqa: ARG002
        return self

    def inc(self, amount: float = 1.0) -> None:  # noqa: ARG002
        return None

    def dec(self, amount: float = 1.0) -> None:  # noqa: ARG002
        return None

    def observe(self, amount: float) -> None:  # noqa: ARG002
        return None

    def set(self, value: float) -> None:  # noqa: ARG002
        return None


def _counter(name: str, documentation: str, labelnames: tuple[str, ...]) -> Any:
    if not _PROMETHEUS_AVAILABLE:
        return _NoopMetric()
    return Counter(name, documentation, labelnames=labelnames)


def _histogram(
    name: str,
    documentation: str,
    labelnames: tuple[str, ...],
    *,
    buckets: tuple[float, ...],
) -> Any:
    if not _PROMETHEUS_AVAILABLE:
        return _NoopMetric()
    return Histogram(name, documentation, labelnames=labelnames, buckets=buckets)


_MultiprocessMode = Literal[
    "all",
    "liveall",
    "min",
    "livemin",
    "max",
    "livemax",
    "sum",
    "livesum",
    "mostrecent",
    "livemostrecent",
]


def _gauge(
    name: str,
    documentation: str,
    labelnames: tuple[str, ...],
    *,
    multiprocess_mode: _MultiprocessMode = "all",
) -> Any:
    if not _PROMETHEUS_AVAILABLE:
        return _NoopMetric()
    return Gauge(
        name,
        documentation,
        labelnames=labelnames,
        multiprocess_mode=multiprocess_mode,
    )


# ── HTTP Layer Metrics ────────────────────────────────────────────────────────
HTTP_REQUESTS_TOTAL = _counter(
    "notebook_http_requests_total",
    "Total HTTP requests processed by the FastAPI gateway",
    ("method", "route", "status_code"),
)
HTTP_REQUEST_DURATION_SECONDS = _histogram(
    "notebook_http_request_duration_seconds",
    "HTTP request and SSE stream duration in seconds",
    ("method", "route"),
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
)
HTTP_REQUESTS_IN_PROGRESS = _gauge(
    "notebook_http_requests_in_progress",
    "In-flight HTTP requests currently executing",
    ("method",),
    multiprocess_mode="livesum",
)

# ── RAG Pipeline Metrics ──────────────────────────────────────────────────────
RAG_STAGE_DURATION_SECONDS = _histogram(
    "notebook_rag_stage_duration_seconds",
    "Latency of individual RAG pipeline stages in seconds",
    ("stage",),
    buckets=(
        0.002,
        0.005,
        0.01,
        0.025,
        0.05,
        0.1,
        0.2,
        0.35,
        0.5,
        0.75,
        1.0,
        1.5,
        2.0,
        3.0,
        5.0,
        10.0,
        30.0,
    ),
)
RAG_QUERIES_TOTAL = _counter(
    "notebook_rag_queries_total",
    "Completed RAG queries segmented by intent and outcome",
    ("intent", "outcome"),
)
RAG_CACHE_EVENTS_TOTAL = _counter(
    "notebook_rag_cache_events_total",
    "Redis RAG query cache lookup outcomes",
    ("result",),
)
RAG_CITATIONS_TOTAL = _counter(
    "notebook_rag_citations_total",
    "Sentence-level citation verification results",
    ("status",),
)

# ── LLM Gateway Metrics ───────────────────────────────────────────────────────
LLM_REQUESTS_TOTAL = _counter(
    "notebook_llm_requests_total",
    "LLM gateway completion and streaming calls",
    ("provider", "model", "mode", "status"),
)
LLM_REQUEST_DURATION_SECONDS = _histogram(
    "notebook_llm_request_duration_seconds",
    "LLM gateway execution duration in seconds",
    ("provider", "model", "mode"),
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 40.0, 60.0),
)
LLM_TOKENS_TOTAL = _counter(
    "notebook_llm_tokens_total",
    "LLM tokens consumed across providers and directions",
    ("provider", "model", "direction"),
)
LLM_COST_USD_TOTAL = _counter(
    "notebook_llm_cost_usd_total",
    "Estimated cumulative LLM cost in USD",
    ("provider", "model"),
)

# ── Security & Rate Limiting Metrics ──────────────────────────────────────────
RATE_LIMIT_DECISIONS_TOTAL = _counter(
    "notebook_rate_limit_decisions_total",
    "Token-bucket rate-limiter decisions per policy",
    ("policy", "decision"),
)
PROMPT_INJECTION_SIGNALS_TOTAL = _counter(
    "notebook_prompt_injection_signals_total",
    "Prompt-injection boundary signals detected across untrusted surfaces",
    ("surface", "risk_level"),
)

# ── Studio & TTS Metrics ──────────────────────────────────────────────────────
TTS_SYNTHESIS_DURATION_SECONDS = _histogram(
    "notebook_tts_synthesis_duration_seconds",
    "End-to-end TTS script synthesis duration in seconds",
    ("provider", "runtime_device", "status"),
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0),
)
TTS_TURNS_TOTAL = _counter(
    "notebook_tts_turns_total",
    "Individual TTS dialogue turn synthesis attempts and outcomes",
    ("provider", "status"),
)
STUDIO_ARTIFACTS_TOTAL = _counter(
    "notebook_studio_artifacts_total",
    "Studio artifact generation executions",
    ("kind", "status"),
)
STUDIO_ARTIFACT_DURATION_SECONDS = _histogram(
    "notebook_studio_artifact_duration_seconds",
    "Studio artifact generation duration in seconds",
    ("kind", "status"),
    buckets=(0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 180.0),
)

# ── Celery & Ingestion Pipeline Metrics ───────────────────────────────────────
CELERY_TASKS_TOTAL = _counter(
    "notebook_celery_tasks_total",
    "Celery background task executions",
    ("task_name", "queue", "status"),
)
CELERY_TASK_DURATION_SECONDS = _histogram(
    "notebook_celery_task_duration_seconds",
    "Celery background task execution duration in seconds",
    ("task_name", "queue"),
    buckets=(0.05, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 30.0, 60.0, 180.0, 600.0),
)
INGESTION_SOURCES_TOTAL = _counter(
    "notebook_ingestion_sources_total",
    "Document and media ingestion final outcomes",
    ("source_type", "status"),
)
EMBEDDING_CACHE_EVENTS_TOTAL = _counter(
    "notebook_embedding_cache_events_total",
    "Persistent PostgreSQL embedding cache lookup outcomes",
    ("result",),
)

_WORKER_METRICS_LOCK = threading.Lock()
_WORKER_METRICS_PORT_STARTED: int | None = None


def resolve_route_template(scope: dict[str, Any]) -> str:
    """Resolve low-cardinality FastAPI route template from ASGI scope."""
    telemetry = scope.get("fastapi.telemetry")
    telemetry_route = getattr(telemetry, "route", None)
    if isinstance(telemetry_route, str) and telemetry_route:
        return telemetry_route

    fastapi_scope = scope.get("fastapi")
    if isinstance(fastapi_scope, dict):
        eff_ctx = fastapi_scope.get("effective_route_context")
        path_fmt = getattr(eff_ctx, "path_format", None)
        if isinstance(path_fmt, str) and path_fmt:
            return path_fmt
        inc_router = fastapi_scope.get("included_router")
        prefix = getattr(getattr(inc_router, "include_context", None), "prefix", "")
        route = scope.get("route")
        route_path = getattr(route, "path", None)
        if isinstance(route_path, str) and route_path:
            return f"{prefix}{route_path}" if prefix else route_path

    route = scope.get("route")
    route_path = getattr(route, "path", None)
    if isinstance(route_path, str) and route_path:
        root_path = str(scope.get("root_path", "") or "")
        return f"{root_path}{route_path}" if root_path else route_path
    path = scope.get("path")
    if path in ("/health", "/health/ready", "/metrics"):
        return str(path)
    return "unmatched"


def get_metrics_registry() -> Any:
    """Return active Prometheus CollectorRegistry (multiprocess-aware)."""
    if not _PROMETHEUS_AVAILABLE:
        return None
    multiproc_dir = os.getenv("PROMETHEUS_MULTIPROC_DIR", "").strip()
    if multiproc_dir:
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)  # type: ignore[no-untyped-call]
        return registry
    return REGISTRY


def render_prometheus_metrics() -> tuple[bytes, str]:
    """Serialize all registered Prometheus metrics into text exposition format."""
    if not _PROMETHEUS_AVAILABLE:
        return b"", CONTENT_TYPE_LATEST
    registry = get_metrics_registry()
    return generate_latest(registry), CONTENT_TYPE_LATEST


def start_worker_metrics_server(port: int) -> bool:
    """Start Prometheus HTTP exporter inside a live Celery worker process if configured."""
    global _WORKER_METRICS_PORT_STARTED
    if port <= 0 or not _PROMETHEUS_AVAILABLE or start_http_server is None:
        return False
    with _WORKER_METRICS_LOCK:
        if _WORKER_METRICS_PORT_STARTED is not None:
            return True
        registry = get_metrics_registry()
        start_http_server(port, registry=registry)
        _WORKER_METRICS_PORT_STARTED = port
        log.info("prometheus.worker_exporter_started", port=port)
        return True


def observe_http_request(
    *,
    method: str,
    route: str,
    status_code: int,
    duration_seconds: float,
) -> None:
    """Record HTTP request count and duration histogram safely."""
    try:
        norm_method = (method or "UNKNOWN").upper()
        HTTP_REQUESTS_TOTAL.labels(
            method=norm_method,
            route=route,
            status_code=str(status_code),
        ).inc()
        HTTP_REQUEST_DURATION_SECONDS.labels(
            method=norm_method,
            route=route,
        ).observe(max(0.0, float(duration_seconds)))
    except Exception:
        pass


def observe_rag_stage(stage: str, duration_seconds: float) -> None:
    """Record a single RAG pipeline stage duration safely."""
    try:
        RAG_STAGE_DURATION_SECONDS.labels(stage=stage).observe(
            max(0.0, float(duration_seconds))
        )
    except Exception:
        pass


def record_rag_query(intent: str, outcome: str) -> None:
    """Increment completed RAG query counter safely."""
    try:
        RAG_QUERIES_TOTAL.labels(
            intent=intent or "unknown",
            outcome=outcome or "unknown",
        ).inc()
    except Exception:
        pass


def record_rag_cache(result: str) -> None:
    """Increment Redis query cache lookup counter safely."""
    try:
        RAG_CACHE_EVENTS_TOTAL.labels(result=result).inc()
    except Exception:
        pass


def record_rag_citations(*, verified: bool, count: int = 1) -> None:
    """Increment verified/unverified citation counter safely."""
    if count <= 0:
        return
    try:
        RAG_CITATIONS_TOTAL.labels(status="verified" if verified else "unverified").inc(count)
    except Exception:
        pass


def record_llm_call(
    *,
    provider: str,
    model: str,
    mode: str,
    status: str,
    duration_seconds: float,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_usd: float = 0.0,
) -> None:
    """Record LLM request count, latency, token consumption, and USD cost safely."""
    try:
        prov = provider or "unknown"
        mod = model or "unknown"
        LLM_REQUESTS_TOTAL.labels(
            provider=prov,
            model=mod,
            mode=mode,
            status=status,
        ).inc()
        LLM_REQUEST_DURATION_SECONDS.labels(
            provider=prov,
            model=mod,
            mode=mode,
        ).observe(max(0.0, float(duration_seconds)))
        if input_tokens > 0:
            LLM_TOKENS_TOTAL.labels(
                provider=prov,
                model=mod,
                direction="input",
            ).inc(input_tokens)
        if output_tokens > 0:
            LLM_TOKENS_TOTAL.labels(
                provider=prov,
                model=mod,
                direction="output",
            ).inc(output_tokens)
        if cost_usd > 0.0:
            LLM_COST_USD_TOTAL.labels(provider=prov, model=mod).inc(float(cost_usd))
    except Exception:
        pass


def record_rate_limit_decision(policy: str, decision: str) -> None:
    """Increment token-bucket rate limiter decision counter safely."""
    try:
        RATE_LIMIT_DECISIONS_TOTAL.labels(policy=policy, decision=decision).inc()
    except Exception:
        pass


def record_prompt_injection_signal(surface: str, risk_level: str) -> None:
    """Increment prompt-injection detection counter safely."""
    try:
        PROMPT_INJECTION_SIGNALS_TOTAL.labels(
            surface=surface or "generic",
            risk_level=risk_level or "low",
        ).inc()
    except Exception:
        pass


def record_tts_turn(provider: str, status: str) -> None:
    """Increment per-turn TTS synthesis counter safely."""
    try:
        TTS_TURNS_TOTAL.labels(provider=provider or "unknown", status=status).inc()
    except Exception:
        pass


def observe_tts_synthesis(
    provider: str,
    runtime_device: str,
    *,
    status: str,
    duration_seconds: float,
) -> None:
    """Record full-script TTS synthesis latency safely."""
    try:
        TTS_SYNTHESIS_DURATION_SECONDS.labels(
            provider=provider or "unknown",
            runtime_device=runtime_device or "unknown",
            status=status,
        ).observe(max(0.0, float(duration_seconds)))
    except Exception:
        pass


def record_studio_artifact(kind: str, status: str, duration_seconds: float) -> None:
    """Record Studio artifact count and generation duration safely."""
    try:
        STUDIO_ARTIFACTS_TOTAL.labels(kind=kind or "unknown", status=status or "unknown").inc()
        STUDIO_ARTIFACT_DURATION_SECONDS.labels(
            kind=kind or "unknown",
            status=status or "unknown",
        ).observe(max(0.0, float(duration_seconds)))
    except Exception:
        pass


def record_ingestion_source(source_type: str, status: str) -> None:
    """Increment final ingestion source counter safely."""
    try:
        INGESTION_SOURCES_TOTAL.labels(
            source_type=source_type or "unknown",
            status=status or "unknown",
        ).inc()
    except Exception:
        pass


def record_embedding_cache(result: str, count: int = 1) -> None:
    """Increment persistent embedding cache hit/miss counter safely."""
    if count <= 0:
        return
    try:
        EMBEDDING_CACHE_EVENTS_TOTAL.labels(result=result).inc(count)
    except Exception:
        pass


def record_celery_task(
    task_name: str,
    queue: str,
    status: str,
    duration_seconds: float,
) -> None:
    """Record Celery task execution count and duration safely."""
    try:
        CELERY_TASKS_TOTAL.labels(
            task_name=task_name,
            queue=queue or "default",
            status=status,
        ).inc()
        CELERY_TASK_DURATION_SECONDS.labels(
            task_name=task_name,
            queue=queue or "default",
        ).observe(max(0.0, float(duration_seconds)))
    except Exception:
        pass


_F = TypeVar("_F", bound=Callable[..., Any])


@contextmanager
def track_celery_task(task_name: str, queue: str) -> Iterator[None]:
    """Context manager recording Celery task success/error counts and duration."""
    start = time.perf_counter()
    status = "ok"
    try:
        yield
    except Exception:
        status = "error"
        raise
    finally:
        record_celery_task(
            task_name=task_name,
            queue=queue,
            status=status,
            duration_seconds=time.perf_counter() - start,
        )


def instrument_celery_task(task_name: str, queue: str) -> Callable[[_F], _F]:
    """Decorator recording Celery task counts and durations with zero re-indentation."""

    def decorator(fn: _F) -> _F:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            with track_celery_task(task_name, queue):
                return fn(*args, **kwargs)

        return cast(_F, wrapper)

    return decorator
