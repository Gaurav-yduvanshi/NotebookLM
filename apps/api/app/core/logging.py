"""
apps/api/app/core/logging.py
=============================
Structured JSON logging with request trace-IDs using structlog.
In development, renders colored human-readable output.
In production, renders newline-delimited JSON for log aggregators (Loki, Cloud Logging).
"""
from __future__ import annotations

import logging
import sys
import uuid
from contextvars import ContextVar
from typing import Any

import structlog
from opentelemetry import trace

from app.core.config import settings

# ── Context variable for per-request trace ID ─────────────────────────────────
request_id_var: ContextVar[str] = ContextVar("request_id", default="")


def get_request_id() -> str:
    """Return the current request trace ID, or generate a new one."""
    rid = request_id_var.get()
    if not rid:
        rid = str(uuid.uuid4())
        request_id_var.set(rid)
    return rid


def add_request_id(
    logger: object,
    method: str,
    event_dict: dict[str, Any],
) -> dict[str, Any]:  # noqa: ARG001
    """structlog processor: inject request_id into every log record."""
    event_dict["request_id"] = get_request_id()
    return event_dict


def add_trace_context(
    logger: object,
    method: str,
    event_dict: dict[str, Any],
) -> dict[str, Any]:  # noqa: ARG001
    """structlog processor: inject active OpenTelemetry trace_id and span_id."""
    span = trace.get_current_span()
    ctx = span.get_span_context() if span is not None else None
    if ctx is not None and ctx.is_valid:
        event_dict["trace_id"] = f"{ctx.trace_id:032x}"
        event_dict["span_id"] = f"{ctx.span_id:016x}"
    return event_dict


def configure_logging() -> None:
    """Configure structlog + standard library logging for the application."""
    log_level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)

    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso"),
        add_request_id,
        add_trace_context,
        structlog.processors.StackInfoRenderer(),
    ]

    renderer: Any
    if settings.is_production:
        # JSON output for aggregators
        renderer = structlog.processors.JSONRenderer()
    else:
        # Pretty colored output for development
        renderer = structlog.dev.ConsoleRenderer(colors=True)

    structlog.configure(
        processors=shared_processors + [
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
        foreign_pre_chain=shared_processors,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.handlers = [handler]
    root_logger.setLevel(log_level)

    # Quiet noisy libraries
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
