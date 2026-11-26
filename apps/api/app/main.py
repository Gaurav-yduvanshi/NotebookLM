"""
apps/api/app/main.py
=====================
FastAPI application entry point.
Configures middleware, CORS, routers, lifespan events, and health endpoint.
"""
from __future__ import annotations

import importlib.util
import os
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.core.logging import configure_logging, request_id_var

# Configure logging before importing anything that logs
configure_logging()
log = structlog.get_logger(__name__)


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
    log.info(
        "rag_model_runtime",
        sentence_transformers_available=sentence_transformers_available,
        embedding_model=settings.EMBEDDING_MODEL_ID,
        reranker_model=settings.RERANKER_MODEL_ID,
        reranker_device=settings.RERANKER_DEVICE,
        model_cache=os.getenv("HF_HOME") or os.getenv("SENTENCE_TRANSFORMERS_HOME"),
        reranker_local_files_only=settings.RERANKER_LOCAL_FILES_ONLY,
        model_loading="lazy_on_first_query",
    )
    if not sentence_transformers_available:
        log.error("rag_model_dependency_missing", dependency="sentence-transformers")
    yield
    rate_limiter = getattr(app.state, "rate_limiter", None)
    if rate_limiter is not None:
        await rate_limiter.aclose()
        app.state.rate_limiter = None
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
        "X-RateLimit-Limit",
        "X-RateLimit-Remaining",
        "X-RateLimit-Reset",
        "Retry-After",
    ],
)


# ── Request trace-ID middleware ───────────────────────────────────────────────
@app.middleware("http")
async def trace_id_middleware(request: Request, call_next) -> Response:  # type: ignore[type-arg]
    """Inject a unique request trace ID into context and response headers."""
    import uuid
    rid = request.headers.get("X-Request-Id") or str(uuid.uuid4())
    request_id_var.set(rid)
    start = time.perf_counter()
    response: Response = await call_next(request)
    latency_ms = (time.perf_counter() - start) * 1000
    response.headers["X-Request-Id"] = rid
    rate_headers = getattr(request.state, "rate_limit_headers", None)
    if isinstance(rate_headers, dict):
        for header_name, header_val in rate_headers.items():
            response.headers.setdefault(header_name, header_val)
    log.info(
        "http_request",
        method=request.method,
        path=request.url.path,
        status=response.status_code,
        latency_ms=round(latency_ms, 2),
    )
    return response


# ── Health endpoints ──────────────────────────────────────────────────────────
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
