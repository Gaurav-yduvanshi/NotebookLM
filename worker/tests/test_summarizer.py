"""
worker/tests/test_summarizer.py
===============================
Unit test suite for per-source map_summary generation in the ingestion pipeline.

Tests:
- Successful structured JSON generation via LLMGateway.
- Bounded document excerpting respecting token budget limits.
- Rejection and fallback on malformed model outputs.
- Graceful extractive fallback on LLMGateway failures/exceptions.
- Handling empty document edge cases.
- JSON cleaning utility handling markdown code fences.
"""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.llm.gateway import LLMResponse, TokenUsage
from app.models.orm import ParentChunk
from worker.ingestion.summarizer import (
    MAX_INPUT_EXCERPT_TOKENS,
    MapSummary,
    SourceSummarizer,
    _clean_json_text,
    _generate_extractive_fallback,
    build_bounded_document_excerpt,
)
from worker.ingestion.tokens import count_tokens


def make_dummy_parent_chunk(
    ordinal: int,
    text: str,
    section_path: str = "Introduction",
    token_count: int | None = None,
) -> ParentChunk:
    chunk = MagicMock(spec=ParentChunk)
    chunk.ordinal = ordinal
    chunk.text = text
    chunk.section_path = section_path
    chunk.token_count = token_count or count_tokens(text)
    return chunk


@pytest.mark.asyncio
async def test_map_summary_successful_generation() -> None:
    """Verifies that valid LLM output produces a fully-populated MapSummary dictionary."""
    mock_llm_json = {
        "thesis": "Distributed consensus protocols ensure data consistency across asynchronous networks.",
        "themes": ["Consensus", "Fault Tolerance", "State Replication"],
        "entities": ["Raft", "Paxos", "Etcd", "Lamport Timestamps"],
        "key_points": [
            "Raft decomposes consensus into leader election, log replication, and safety.",
            "Paxos uses two-phase commits to reach majority quorum agreement.",
            "State machine replication guarantees linearizable client operations.",
        ],
        "summary": (
            "Distributed consensus protocols are central to building fault-tolerant storage engines. "
            "This document presents a rigorous comparative analysis of Paxos and Raft, explaining "
            "quorum intersection properties, leader election timeouts, and log compaction mechanisms. "
            "By formalizing safety and liveness invariants, the system guarantees linearizable consistency "
            "even in the presence of arbitrary network partitions and server crashes."
        ),
    }

    mock_gateway = MagicMock()
    mock_gateway.complete = AsyncMock(
        return_value=LLMResponse(
            text=f"```json\n{json.dumps(mock_llm_json)}\n```",
            provider="openai",
            model="gpt-4o-mini",
            usage=TokenUsage(
                input_tokens=500,
                output_tokens=150,
                total_tokens=650,
                cost_usd=0.001,
                estimated_tokens=False,
                pricing_known=True,
            ),
        )
    )

    chunks = [
        make_dummy_parent_chunk(0, "Raft is a consensus protocol for replicated logs."),
        make_dummy_parent_chunk(1, "Paxos requires a two-phase protocol with accept and commit phases."),
    ]

    summarizer = SourceSummarizer(gateway=mock_gateway)
    res = await summarizer.generate_map_summary(
        source_title="Distributed Consensus",
        parent_chunks=chunks,
        total_chunks=8,
    )

    assert res["title"] == "Distributed Consensus"
    assert res["thesis"] == mock_llm_json["thesis"]
    assert res["themes"] == ["Consensus", "Fault Tolerance", "State Replication"]
    assert "Raft" in res["entities"]
    assert len(res["key_points"]) == 3
    assert res["token_count"] > 20
    assert res["total_chunks"] == 8
    mock_gateway.complete.assert_awaited_once()


def test_map_summary_uses_bounded_document_excerpts() -> None:
    """Verifies that large documents exceeding context budgets are bounded and sampled."""
    # Create 120 parent chunks, each containing ~100 tokens (total ~12,000 tokens)
    chunks = []
    for i in range(120):
        c = make_dummy_parent_chunk(
            ordinal=i,
            text=f"Section {i} paragraph text detailing distributed storage design principles and invariants. " * 8,
            section_path=f"Chapter {i // 20} > Section {i}",
            token_count=100,
        )
        chunks.append(c)

    excerpt = build_bounded_document_excerpt(chunks, max_tokens=MAX_INPUT_EXCERPT_TOKENS)
    excerpt_tokens = count_tokens(excerpt)

    # Excerpt should be within budget limit
    assert excerpt_tokens <= MAX_INPUT_EXCERPT_TOKENS + 200
    # Excerpt should contain leading chunks
    assert "Section 0" in excerpt
    # Excerpt should contain intermediate chunks
    assert "Chapter 2" in excerpt or "Chapter 3" in excerpt
    # Excerpt should contain trailing chunks
    assert "Section 119" in excerpt or "Section 118" in excerpt


@pytest.mark.asyncio
async def test_map_summary_rejects_malformed_model_output() -> None:
    """Verifies that invalid or truncated JSON triggers graceful fallback without raising."""
    mock_gateway = MagicMock()
    # LLM returns invalid/truncated JSON string
    mock_gateway.complete = AsyncMock(
        return_value=LLMResponse(
            text='{"thesis": "Incomplete json string without closing braces...',
            provider="openai",
            model="gpt-4o-mini",
            usage=TokenUsage(
                input_tokens=100,
                output_tokens=50,
                total_tokens=150,
                cost_usd=0.0001,
                estimated_tokens=False,
                pricing_known=True,
            ),
        )
    )

    chunks = [
        make_dummy_parent_chunk(
            0,
            "Neural networks utilize backpropagation to optimize loss functions over multiple iterations.",
            section_path="Deep Learning",
        ),
        make_dummy_parent_chunk(
            1,
            "Stochastic gradient descent updates model weights proportionally to the gradient.",
            section_path="Optimization",
        ),
    ]

    summarizer = SourceSummarizer(gateway=mock_gateway)
    res = await summarizer.generate_map_summary(
        source_title="Machine Learning Foundations",
        parent_chunks=chunks,
        total_chunks=2,
    )

    # Fallback must be populated and valid
    assert res["title"] == "Machine Learning Foundations"
    assert "Neural networks" in res["thesis"]
    assert "Deep Learning" in res["themes"] or "Optimization" in res["themes"]
    assert len(res["key_points"]) >= 1
    assert res["token_count"] > 0
    assert res["total_chunks"] == 2


@pytest.mark.asyncio
async def test_map_summary_falls_back_to_real_source_excerpt_on_gateway_failure() -> None:
    """Verifies that an exception during LLM invocation falls back to real source excerpts."""
    mock_gateway = MagicMock()
    mock_gateway.complete = AsyncMock(side_effect=RuntimeError("Gateway timeout or API key missing"))

    real_text_1 = "Quantum computing relies on qubits exhibiting superposition and entanglement."
    real_text_2 = "Shor's algorithm provides exponential speedup for integer factorization."
    chunks = [
        make_dummy_parent_chunk(0, real_text_1, section_path="Quantum Physics"),
        make_dummy_parent_chunk(1, real_text_2, section_path="Algorithms"),
    ]

    summarizer = SourceSummarizer(gateway=mock_gateway)
    res = await summarizer.generate_map_summary(
        source_title="Quantum Computing",
        parent_chunks=chunks,
        total_chunks=5,
    )

    assert res["title"] == "Quantum Computing"
    # Fallback must be grounded in the actual document chunks
    assert "Quantum computing" in res["thesis"] or "superposition" in res["summary"]
    assert "Quantum Physics" in res["themes"] or "Algorithms" in res["themes"]
    assert res["token_count"] > 0
    assert res["total_chunks"] == 5


@pytest.mark.asyncio
async def test_map_summary_empty_document() -> None:
    """Verifies that an empty chunk list generates a graceful fallback structure."""
    summarizer = SourceSummarizer()
    res = await summarizer.generate_map_summary(
        source_title="Empty PDF",
        parent_chunks=[],
        total_chunks=0,
    )

    assert res["title"] == "Empty PDF"
    assert "Empty" in res["thesis"] or "Empty" in res["summary"]
    assert res["total_chunks"] == 0
    assert res["token_count"] > 0


def test_clean_json_text_markdown_fences() -> None:
    """Verifies stripping of markdown code fences and conversational preamble/postscript."""
    raw = "Here is the summary:\n```json\n{\n  \"thesis\": \"Valid test.\"\n}\n```\nHope this helps!"
    cleaned = _clean_json_text(raw)
    assert cleaned == '{\n  "thesis": "Valid test."\n}'

    plain = '{"thesis": "Direct json"}'
    assert _clean_json_text(plain) == plain


@pytest.mark.asyncio
async def test_map_summary_preserves_nvidia_max_tokens_budget() -> None:
    """Verifies SourceSummarizer preserves NVIDIA_MAX_TOKENS headroom for reasoning models."""
    from types import SimpleNamespace

    mock_gateway = MagicMock()
    mock_gateway.provider_name = "nvidia"
    mock_gateway.config = SimpleNamespace(NVIDIA_MAX_TOKENS=16384)
    mock_gateway.complete = AsyncMock(
        return_value=LLMResponse(
            text=json.dumps({
                "thesis": "Compact thesis.",
                "themes": ["Theme A"],
                "entities": ["Entity A"],
                "key_points": ["Point 1"],
                "summary": "Summary content.",
            }),
            provider="nvidia",
            model="nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
            usage=TokenUsage(50, 50, 100, 0.0, False, False),
        )
    )

    chunks = [make_dummy_parent_chunk(0, "Test chunk content.")]
    summarizer = SourceSummarizer(gateway=mock_gateway)
    await summarizer.generate_map_summary(
        source_title="Test Doc",
        parent_chunks=chunks,
        total_chunks=1,
    )

    assert mock_gateway.complete.call_args.kwargs["max_tokens"] == 16384
