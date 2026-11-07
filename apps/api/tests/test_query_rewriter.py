"""Unit coverage for QueryRewriter heuristic bypass and LLM fallback."""
from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.llm.gateway import LLMResponse, TokenUsage
from app.rag.query_rewriter import QueryRewriter


def _mock_response(text: str) -> LLMResponse:
    usage = TokenUsage(
        input_tokens=10,
        output_tokens=5,
        total_tokens=15,
        cost_usd=0.0001,
        estimated_tokens=False,
        pricing_known=True,
    )
    return LLMResponse(
        text=text,
        provider="nvidia",
        model="test-model",
        usage=usage,
    )


def test_has_anaphora_detection() -> None:
    assert QueryRewriter.has_anaphora("What about its secondary effects?") is True
    assert QueryRewriter.has_anaphora("Can you explain that further?") is True
    assert QueryRewriter.has_anaphora("How does this compare to the previous method?") is True
    assert QueryRewriter.has_anaphora("What do they say about water salinity?") is True

    # Standalone queries without anaphora
    assert QueryRewriter.has_anaphora("What is the salinity of the coastal aquifer?") is False
    assert (
        QueryRewriter.has_anaphora("Heuristic search algorithms in artificial intelligence")
        is False
    )


def test_should_rewrite_bypasses_without_history() -> None:
    rewriter = QueryRewriter(gateway=AsyncMock())
    # Even if pronouns are present, first turn question has no context to resolve against
    assert rewriter.should_rewrite("What is this method?", history=None) is False
    assert rewriter.should_rewrite("What is this method?", history=[]) is False

    # Standalone query with history also bypassed
    history: list[dict[str, Any]] = [
        {"role": "user", "content": "Tell me about solar energy."},
        {"role": "assistant", "content": "Solar energy is renewable power from the sun."},
    ]
    assert rewriter.should_rewrite("How does geothermal energy work?", history=history) is False

    # Anaphoric follow-up with history requires rewriting
    assert rewriter.should_rewrite("How efficient is it?", history=history) is True


@pytest.mark.asyncio
async def test_rewrite_standalone_skips_llm() -> None:
    mock_gateway = AsyncMock()
    rewriter = QueryRewriter(gateway=mock_gateway)

    result = await rewriter.rewrite("What is hydraulic conductivity?", history=None)
    assert result == "What is hydraulic conductivity?"
    mock_gateway.complete.assert_not_called()


@pytest.mark.asyncio
async def test_rewrite_calls_llm_when_anaphora_present() -> None:
    mock_gateway = AsyncMock()
    mock_gateway.complete.return_value = _mock_response("Solar panel efficiency ratings")
    rewriter = QueryRewriter(gateway=mock_gateway)

    history = [
        {"role": "user", "content": "Tell me about solar panels."},
        {"role": "assistant", "content": "Photovoltaic panels convert sunlight into electricity."},
    ]

    result = await rewriter.rewrite("How efficient are they?", history=history)
    assert result == "Solar panel efficiency ratings"
    mock_gateway.complete.assert_called_once()


@pytest.mark.asyncio
async def test_rewrite_graceful_fallback_on_llm_error() -> None:
    mock_gateway = AsyncMock()
    mock_gateway.complete.side_effect = RuntimeError("API rate limit exceeded")
    rewriter = QueryRewriter(gateway=mock_gateway)

    history = [{"role": "user", "content": "Previous question."}]
    result = await rewriter.rewrite("What about that?", history=history)

    # Should fall back gracefully to raw query
    assert result == "What about that?"
