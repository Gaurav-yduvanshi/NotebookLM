"""
worker/ingestion/events.py
==========================
Redis Stream event publisher for document ingestion status and progress.

Key specifications:
- Stream key: `source:events:{source_id}`.
- Retention: 24-hour event backlog (TTL 86400).
- Standard event types:
    - source.parsing
    - source.progress
    - source.ready
    - source.failed
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

import redis
import structlog

log = structlog.get_logger(__name__)

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
_redis_client: redis.Redis | None = None


def get_redis_client() -> redis.Redis:
    """Return a shared Redis client instance."""
    global _redis_client
    if _redis_client is None:
        _redis_client = redis.from_url(REDIS_URL, decode_responses=True)
    return _redis_client


def publish_source_event(
    source_id: str,
    event: str,
    status: str | None = None,
    processed_units: int | None = None,
    total_units: int | None = None,
    percent: float | None = None,
    total_chunks: int | None = None,
    error: str | None = None,
    **extra: Any,
) -> str:
    """
    Publish a structured SSE-ready event to Redis Stream `source:events:{source_id}`.

    Returns:
        str: Generated Redis Stream event ID (e.g. '1717148000000-0').
    """
    r = get_redis_client()
    stream_key = f"source:events:{source_id}"

    # Calculate percent if not provided
    calculated_percent = percent
    if calculated_percent is None and processed_units is not None and total_units and total_units > 0:
        calculated_percent = round(min(100.0, (processed_units / total_units) * 100.0), 1)

    payload: dict[str, Any] = {
        "source_id": str(source_id),
        "status": status or ("ready" if event == "source.ready" else "failed" if event == "source.failed" else "parsing"),
        "timestamp": time.time(),
    }

    if processed_units is not None:
        payload["processed_units"] = processed_units
    if total_units is not None:
        payload["total_units"] = total_units
    if calculated_percent is not None:
        payload["percent"] = calculated_percent
    if total_chunks is not None:
        payload["total_chunks"] = total_chunks
    if error is not None:
        payload["error"] = error
    if extra:
        payload.update(extra)

    fields = {
        "event": event,
        "data": json.dumps(payload),
    }

    try:
        event_id = r.xadd(stream_key, fields, maxlen=2000, approximate=True)
        # Ensure 24-hour retention
        r.expire(stream_key, 86400)
        log.info("source_event_published", source_id=source_id, event_type=event, event_id=event_id, status=payload.get("status"))
        return str(event_id)
    except Exception as exc:
        log.error("source_event_publish_failed", source_id=source_id, event_type=event, error=str(exc))
        return f"{int(time.time() * 1000)}-0"
