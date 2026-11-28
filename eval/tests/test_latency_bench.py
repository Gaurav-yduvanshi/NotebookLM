"""Unit tests for Day 25 RAG latency optimizations and latency_bench SLA runner."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import httpx
import pytest
from app.core.config import Settings
from app.rag.embeddings import QueryEmbeddingProvider
from app.services.chat_service import ChatService

from eval.dataset_loader import DEFAULT_DATASET_DIR, load_corpus_manifest
from eval.latency_bench import (
    compute_stage_stats,
    parse_prometheus_stage_counts,
    run_latency_benchmark,
)
from eval.latency_bench import (
    main as latency_bench_cli,
)


def test_compute_stage_stats_and_prometheus_parsing() -> None:
    stats = compute_stage_stats([100.0, 200.0, 300.0, 400.0])
    assert stats.mean_ms == 250.0
    assert stats.p50_ms == 250.0
    assert stats.p95_ms == 385.0
    assert stats.max_ms == 400.0

    prom_text = (
        '# TYPE notebook_rag_stage_duration_seconds histogram\n'
        'notebook_rag_stage_duration_seconds_count{stage="retrieve"} 12.0\n'
        'notebook_rag_stage_duration_seconds_count{stage="ttft"} 12.0\n'
    )
    assert parse_prometheus_stage_counts(prom_text) == {"retrieve": 12, "ttft": 12}


@pytest.mark.asyncio
async def test_async_embedding_and_chat_thinking_override(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = QueryEmbeddingProvider(model_id="test-model", dim=1024)
    vec = await provider.aget_query_embedding_optional("coastal groundwater salinity")
    assert vec is not None and len(vec) == 1024

    # Ensure NVIDIA_CHAT_ENABLE_THINKING overrides NVIDIA_ENABLE_THINKING only on ChatService
    from app.services import chat_service as cs_mod

    monkeypatch.setattr(
        cs_mod,
        "settings",
        Settings(
            LLM_PROVIDER="nvidia",
            NVIDIA_API_KEY="test-key",
            NVIDIA_ENABLE_THINKING=True,
            NVIDIA_CHAT_ENABLE_THINKING=False,
        ),
    )
    service = ChatService()
    assert service.llm_gateway.config.NVIDIA_ENABLE_THINKING is False


def test_latency_bench_local_backend_passes_sla(tmp_path: Path) -> None:
    out_file = tmp_path / "latency_local.json"
    exit_code = latency_bench_cli(
        [
            "--backend",
            "local",
            "--queries",
            "4",
            "--warmup",
            "1",
            "--output",
            str(out_file),
        ]
    )
    assert exit_code == 0
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["passed"] is True
    assert payload["queries_measured"] == 4
    assert payload["retrieval"]["p95_ms"] < 400.0
    assert payload["server_ttft"]["p95_ms"] < 2000.0


@pytest.mark.asyncio
async def test_latency_bench_live_api_mock_transport_and_sla_breach_detection() -> None:
    manifest = load_corpus_manifest(DEFAULT_DATASET_DIR)
    nb_id = str(uuid.uuid4())
    source_ids = {
        (
            f"{doc.doc_id}.html"
            if doc.source_type in ("markdown", "transcript")
            else Path(doc.relative_path).name
        ): str(uuid.uuid4())
        for doc in manifest.documents
    }
    chat_calls = 0
    prom_scrapes = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal chat_calls, prom_scrapes
        path = request.url.path
        if path == "/auth/register":
            return httpx.Response(201, json={"token": "bench-jwt"})
        if path == "/notebooks":
            return httpx.Response(200, json=[{"id": nb_id, "title": "Day 22 RAG Evaluation Corpus"}])
        if path == f"/notebooks/{nb_id}" and request.method == "PATCH":
            return httpx.Response(200, json={"id": nb_id, "title": "Day 22 RAG Evaluation Corpus"})
        if path == f"/notebooks/{nb_id}/sources":
            return httpx.Response(
                200,
                json=[{"id": sid, "title": title, "status": "ready"} for title, sid in source_ids.items()],
            )
        if path == "/metrics":
            prom_scrapes += 1
            count = 10 + chat_calls
            return httpx.Response(
                200,
                text=(
                    f'notebook_rag_stage_duration_seconds_count{{stage="retrieve"}} {count}\n'
                    f'notebook_rag_stage_duration_seconds_count{{stage="ttft"}} {count}\n'
                ),
            )
        if path == f"/notebooks/{nb_id}/chat":
            chat_calls += 1
            is_cache_check = chat_calls == 5  # 1 warmup + 3 bench + 1 cache check
            usage = {
                "cost_usd": 0.0 if is_cache_check else 0.0002,
                "cache_hit": is_cache_check,
                "latency_ms": {
                    "retrieval": 0 if is_cache_check else 145,
                    "rerank": 0 if is_cache_check else 120,
                    "ttft": 18 if is_cache_check else 620,
                    "total": 25 if is_cache_check else 910,
                },
            }
            sse = (
                'event: stream_start\ndata: {"message_id":"m1","conversation_id":"c1"}\n\n'
                'event: token\ndata: {"text":"Mandvi-W04 recorded 3,420 mg/L TDS [1]."}\n\n'
                f'event: done\ndata: {json.dumps({"message_id": "m1", "usage": usage})}\n\n'
            )
            return httpx.Response(200, text=sse, headers={"Content-Type": "text/event-stream"})
        raise AssertionError(f"Unexpected path: {path}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
        report = await run_latency_benchmark(
            backend="live-api",
            queries=3,
            warmup=1,
            check_cache=True,
            max_p95_retrieval_ms=400.0,
            max_p95_ttft_ms=2000.0,
            client=mock_client,
        )
        assert report.passed is True
        assert report.retrieval.p95_ms == 145.0
        assert report.server_ttft.p95_ms == 620.0
        assert report.cache_hit_verified is True
        assert report.prometheus_stage_counts_delta.get("retrieve", 0) > 0

        # Ensure strict breach fails SLA gate cleanly
        breach = await run_latency_benchmark(
            backend="live-api",
            queries=2,
            warmup=0,
            check_cache=False,
            max_p95_retrieval_ms=100.0,
            client=mock_client,
        )
        assert breach.passed is False
        assert any(not c.passed and c.name == "p95_retrieval_ms" for c in breach.sla_checks)
