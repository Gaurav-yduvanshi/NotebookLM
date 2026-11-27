"""
apps/api/app/services/usage_service.py
======================================
Tenant-isolated per-notebook token, cost, cache-hit, and TTFT aggregation (Day 24).
"""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tracing import start_span
from app.models.orm import Conversation, Message
from app.models.schemas import UsageOut
from app.services.notebook_service import get_user_notebook


def _as_non_negative_int(value: Any) -> int:
    try:
        parsed = int(value)
        return max(0, parsed)
    except (TypeError, ValueError):
        return 0


def _as_non_negative_float(value: Any) -> float:
    try:
        parsed = float(value)
        return max(0.0, parsed)
    except (TypeError, ValueError):
        return 0.0


async def get_notebook_usage(
    db: AsyncSession,
    *,
    notebook_id: uuid.UUID,
    user_id: uuid.UUID,
) -> UsageOut:
    """Aggregate prompt/completion tokens, USD cost, cache hits, and TTFT for a notebook."""
    notebook = await get_user_notebook(db=db, notebook_id=notebook_id, user_id=user_id)
    if not notebook:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notebook not found",
        )

    with start_span(
        "usage.aggregate",
        tracer_name="notebook_clone.usage",
        attributes={"notebook.id": str(notebook_id)},
    ) as span:
        stmt = (
            select(Message.usage)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .where(
                Conversation.notebook_id == notebook_id,
                Message.role == "assistant",
            )
        )
        res = await db.execute(stmt)
        rows = res.scalars().all()

        prompt_tokens = 0
        completion_tokens = 0
        cost_usd = 0.0
        assistant_messages = 0
        cache_hits = 0
        ttft_samples: list[float] = []

        for raw_usage in rows:
            assistant_messages += 1
            if not isinstance(raw_usage, dict):
                continue
            prompt_tokens += _as_non_negative_int(raw_usage.get("prompt_tokens"))
            completion_tokens += _as_non_negative_int(raw_usage.get("completion_tokens"))
            cost_usd += _as_non_negative_float(raw_usage.get("cost_usd"))
            if bool(raw_usage.get("cache_hit")):
                cache_hits += 1
            latency = raw_usage.get("latency_ms")
            if isinstance(latency, dict) and latency.get("ttft") is not None:
                try:
                    ttft_val = float(latency["ttft"])
                    if ttft_val >= 0.0:
                        ttft_samples.append(ttft_val)
                except (TypeError, ValueError):
                    pass

        avg_ttft_ms = (
            round(sum(ttft_samples) / len(ttft_samples), 2)
            if ttft_samples
            else None
        )
        total_tokens = prompt_tokens + completion_tokens
        rounded_cost = round(cost_usd, 6)

        if span is not None:
            span.set_attribute("usage.assistant_messages", assistant_messages)
            span.set_attribute("usage.total_tokens", total_tokens)
            span.set_attribute("usage.cost_usd", rounded_cost)

        return UsageOut(
            notebook_id=notebook_id,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cost_usd=rounded_cost,
            assistant_messages=assistant_messages,
            cache_hits=cache_hits,
            avg_ttft_ms=avg_ttft_ms,
        )
