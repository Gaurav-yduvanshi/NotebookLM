"""
apps/api/app/main.py
=====================
FastAPI application entry point.
Configures middleware, CORS, routers, lifespan events, and health endpoint.
"""
from __future__ import annotations

import asyncio
import importlib.util
import os
import secrets
import time
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from opentelemetry import context as otel_context
from opentelemetry import trace as otel_trace
from opentelemetry.trace import SpanKind, Status, StatusCode
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings
from app.core.logging import configure_logging, request_id_var
from app.core.metrics import (
    HTTP_REQUESTS_IN_PROGRESS,
    observe_http_request,
    render_prometheus_metrics,
    resolve_route_template,
)
from app.core.tracing import (
    configure_tracing,
    extract_trace_context,
    get_current_trace_ids,
    get_tracer,
    install_sqlalchemy_tracing,
    record_span_exception,
    shutdown_tracing,
)
from app.db.session import engine

# Configure logging & distributed tracing before importing anything that logs
configure_logging()
configure_tracing()
install_sqlalchemy_tracing(engine.sync_engine)
log = structlog.get_logger(__name__)


def _warmup_rag_models() -> dict[str, bool]:
    """Pre-load embedding, cross-encoder, and tiktoken BPE tables off the event loop."""
    from app.rag.embeddings import get_embedding_provider
    from app.rag.reranker import LocalCrossEncoderBackend

    emb_ready = get_embedding_provider().warmup()
    reranker_ready = True
    if not settings.COHERE_API_KEY:
        reranker_ready = LocalCrossEncoderBackend().warmup()
    tiktoken_ready = False
    try:
        import tiktoken

        tiktoken.get_encoding("cl100k_base")
        tiktoken_ready = True
    except Exception:
        tiktoken_ready = False
    return {
        "embedding_ready": emb_ready,
        "reranker_ready": reranker_ready,
        "tiktoken_ready": tiktoken_ready,
    }


# ── Lifespan ──────────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application startup / shutdown lifecycle."""
    log.info(
        "Starting NotebookLM Clone API",
        env=settings.APP_ENV,
        embedding_model=settings.EMBEDDING_MODEL_ID,
    )
    sentence_transformers_available = (
        importlib.util.find_spec("sentence_transformers") is not None
    )
    warmup_enabled = (
        settings.RAG_WARMUP_ON_STARTUP and os.getenv("FAST_EMBEDDING_FALLBACK") != "1"
    )
    log.info(
        "rag_model_runtime",
        sentence_transformers_available=sentence_transformers_available,
        embedding_model=settings.EMBEDDING_MODEL_ID,
        reranker_model=settings.RERANKER_MODEL_ID,
        reranker_device=settings.RERANKER_DEVICE,
        model_cache=os.getenv("HF_HOME") or os.getenv("SENTENCE_TRANSFORMERS_HOME"),
        reranker_local_files_only=settings.RERANKER_LOCAL_FILES_ONLY,
        model_loading="startup_warmup" if warmup_enabled else "lazy_on_first_query",
    )
    if not sentence_transformers_available:
        log.error("rag_model_dependency_missing", dependency="sentence-transformers")
    elif warmup_enabled:
        t_warm = time.perf_counter()
        try:
            status_map = await asyncio.to_thread(_warmup_rag_models)
            log.info(
                "rag_models_warmed",
                warmup_ms=round((time.perf_counter() - t_warm) * 1000, 1),
                **status_map,
            )
        except Exception as exc:
            log.warning("rag_models_warmup_failed", error=str(exc))
    yield
    rate_limiter = getattr(app.state, "rate_limiter", None)
    if rate_limiter is not None:
        await rate_limiter.aclose()
        app.state.rate_limiter = None
    shutdown_tracing()
    log.info("Shutting down NotebookLM Clone API")


# ── App factory ───────────────────────────────────────────────────────────────
app = FastAPI(
    title="NotebookLM Clone API",
    description=(
        "Production-grade RAG API with two-stage PDF ingestion, hybrid retrieval "
        "(HNSW + BM25), cross-encoder reranking, and streaming citation verification."
    ),
    version="0.1.0",
    docs_url="/docs" if not settings.is_production else None,
    redoc_url="/redoc" if not settings.is_production else None,
    lifespan=lifespan,
)

# ── CORS ─────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=[str(o).rstrip("/") for o in settings.CORS_ORIGINS],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "X-Request-Id",
        "X-Trace-Id",
        "X-RateLimit-Limit",
        "X-RateLimit-Remaining",
        "X-RateLimit-Reset",
        "Retry-After",
    ],
)


# ── Request trace-ID, OpenTelemetry & Prometheus ASGI middleware ──────────────
class MetricsAndRequestIdMiddleware:
    """Pure ASGI middleware for request trace-IDs, OTel spans, rate headers, and metrics.

    Using a raw ASGI middleware (rather than BaseHTTPMiddleware) ensures SSE
    `StreamingResponse` bodies are traced and timed over their complete streaming
    lifetime without buffering.
    """

    def __init__(self, app_inner: ASGIApp) -> None:
        self.app = app_inner

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        req_headers = Headers(scope=scope)
        rid = req_headers.get("X-Request-Id") or str(uuid.uuid4())
        rid_token = request_id_var.set(rid)
        scope.setdefault("state", {})

        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", "/"))
        start = time.perf_counter()
        status_code = 500
        otel_active = settings.OTEL_ENABLED and path != "/metrics"

        span = None
        otel_token = None
        if otel_active:
            existing_span = otel_trace.get_current_span()
            has_upstream_server_span = "fastapi.telemetry" in scope or (
                existing_span is not None and existing_span.get_span_context().is_valid
            )
            if has_upstream_server_span:
                if existing_span is not None:
                    existing_span.set_attribute("notebook.request_id", rid)
            else:
                parent_ctx = extract_trace_context(req_headers)
                span = get_tracer("notebook_clone.http").start_span(
                    f"{method} {path}",
                    context=parent_ctx,
                    kind=SpanKind.SERVER,
                    attributes={
                        "http.request.method": method,
                        "url.path": path,
                        "notebook.request_id": rid,
                    },
                )
                otel_token = otel_context.attach(
                    otel_trace.set_span_in_context(span, parent_ctx)
                )

        track_in_progress = settings.PROMETHEUS_ENABLED and path != "/metrics"
        if track_in_progress:
            HTTP_REQUESTS_IN_PROGRESS.labels(method=method).inc()

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message.get("status", 500))
                headers = MutableHeaders(scope=message)
                headers["X-Request-Id"] = rid
                trace_id_hex, _ = get_current_trace_ids()
                if trace_id_hex:
                    headers["X-Trace-Id"] = trace_id_hex
                state_dict = scope.get("state")
                if isinstance(state_dict, dict):
                    rate_headers = state_dict.get("rate_limit_headers")
                    if isinstance(rate_headers, dict):
                        for header_name, header_val in rate_headers.items():
                            headers.setdefault(header_name, header_val)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except BaseException as exc:
            record_span_exception(span, exc)
            raise
        finally:
            duration_sec = time.perf_counter() - start
            if track_in_progress:
                HTTP_REQUESTS_IN_PROGRESS.labels(method=method).dec()
            route = resolve_route_template(scope)
            if span is not None:
                span.set_attribute("http.route", route)
                span.set_attribute("http.response.status_code", status_code)
                if route != "unmatched":
                    span.update_name(f"{method} {route}")
                if status_code >= 500:
                    span.set_status(Status(StatusCode.ERROR, f"HTTP {status_code}"))
                elif status_code < 400:
                    span.set_status(Status(StatusCode.OK))
                span.end()
            if otel_token is not None:
                otel_context.detach(otel_token)
            if settings.PROMETHEUS_ENABLED and route != "/metrics":
                observe_http_request(
                    method=method,
                    route=route,
                    status_code=status_code,
                    duration_seconds=duration_sec,
                )
            log.info(
                "http_request",
                method=method,
                path=path,
                route=route,
                status=status_code,
                latency_ms=round(duration_sec * 1000, 2),
            )
            request_id_var.reset(rid_token)


app.add_middleware(MetricsAndRequestIdMiddleware)


# ── Observability & Health endpoints ──────────────────────────────────────────
@app.get("/metrics", tags=["ops"], include_in_schema=False)
async def prometheus_metrics(request: Request) -> Response:
    """Expose Prometheus text-format metrics for scraping."""
    if not settings.PROMETHEUS_ENABLED:
        return JSONResponse(status_code=404, content={"detail": "Metrics disabled"})
    expected_token = settings.METRICS_AUTH_TOKEN.strip()
    if expected_token:
        auth_header = request.headers.get("Authorization", "")
        bearer_token = (
            auth_header[7:].strip()
            if auth_header.lower().startswith("bearer ")
            else ""
        )
        if not secrets.compare_digest(bearer_token, expected_token):
            return JSONResponse(
                status_code=401,
                content={"detail": "Invalid metrics bearer token"},
                headers={"WWW-Authenticate": "Bearer"},
            )
    payload, content_type = render_prometheus_metrics()
    return Response(content=payload, media_type=content_type)


@app.get("/health", tags=["ops"], summary="Liveness probe")
async def health() -> dict[str, str]:
    return {"status": "ok", "env": settings.APP_ENV}


@app.get("/health/ready", tags=["ops"], summary="Readiness probe")
async def ready() -> dict[str, str]:
    """
    Readiness probe — verify DB and Redis connectivity.
    Returns 503 if either dependency is unavailable.
    """
    from sqlalchemy import text
    from app.db.session import AsyncSessionLocal

    errors: dict[str, str] = {}

    # Check DB
    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))
    except Exception as exc:
        errors["db"] = str(exc)

    # Check Redis
    try:
        import redis.asyncio as aioredis  # noqa: PLC0415
        r = aioredis.from_url(settings.REDIS_URL, socket_timeout=2)
        await r.ping()
        await r.aclose()
    except ImportError:
        errors["redis"] = "redis package not installed"
    except Exception as exc:
        errors["redis"] = str(exc)

    if errors:
        return JSONResponse(status_code=503, content={"status": "unavailable", "errors": errors})

    return {"status": "ready"}


# ── Routers ───────────────────────────────────────────────────────────────────
# Day 2: Auth
from app.routers import auth  # noqa: E402
app.include_router(auth.router, prefix="/auth", tags=["auth"])

# Day 3: Notebooks & Sources
from app.routers import notebooks, sources  # noqa: E402
app.include_router(notebooks.router, prefix="/notebooks", tags=["notebooks"])
app.include_router(sources.router, prefix="/sources", tags=["sources"])

# Day 9: Chat & Conversation History
from app.routers import chat  # noqa: E402
app.include_router(chat.router, prefix="/notebooks", tags=["chat"])

# Day 17: Studio Artifacts (Executive Summary, FAQ, etc.)
from app.routers import artifacts  # noqa: E402
app.include_router(artifacts.notebook_artifacts_router, prefix="/notebooks", tags=["artifacts"])
app.include_router(artifacts.artifacts_router, prefix="/artifacts", tags=["artifacts"])
