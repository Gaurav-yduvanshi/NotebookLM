"""Automated offline tests for Day 25 end-to-end smoke test harness."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import httpx
import pytest

from eval.smoke_test import (
    build_smoke_pdf_bytes,
    format_smoke_summary,
    run_smoke_suite,
)
from eval.smoke_test import (
    main as smoke_cli,
)


def test_build_smoke_pdf_bytes_valid_pdf() -> None:
    raw = build_smoke_pdf_bytes("test-run")
    assert raw.startswith(b"%PDF-")
    assert len(raw) > 200


@pytest.mark.asyncio
async def test_local_asgi_smoke_suite_passes_all_8_stages() -> None:
    report = await run_smoke_suite(mode="local", include_audio=True, audio_provider="mock")
    assert report.passed is True, format_smoke_summary(report)
    assert len(report.stages) == 8
    assert [s.name for s in report.stages] == [
        "1_health_readiness_metrics",
        "2_auth_and_rate_limit_headers",
        "3_notebook_crud_and_tenant_isolation",
        "4_upload_ingest_and_presigned_view",
        "5_grounded_sse_chat_and_latency_sla",
        "6_query_cache_and_grounded_refusal",
        "7_usage_ledger_and_studio_artifacts",
        "8_cascade_teardown",
    ]
    stage_7 = report.stages[6].details
    assert stage_7["assistant_messages"] >= 2
    assert stage_7["cache_hits"] >= 1
    assert "audio_artifact_id" in stage_7


def test_smoke_cli_local_writes_json_report(tmp_path: Path) -> None:
    out = tmp_path / "smoke_report.json"
    code = smoke_cli(["--mode", "local", "--output", str(out)])
    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["passed"] is True
    assert len(payload["stages"]) == 8


@pytest.mark.asyncio
async def test_live_smoke_mock_transport_detects_sla_breach() -> None:
    nb_id = str(uuid.uuid4())
    src_id = str(uuid.uuid4())
    art_id = str(uuid.uuid4())
    chat_idx = 0
    s3_store: dict[str, bytes] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal chat_idx
        path = request.url.path
        if request.url.host == "web.test":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.host == "s3.test":
            if request.method == "PUT":
                s3_store[path] = request.content
                return httpx.Response(200)
            return httpx.Response(200, content=s3_store.get(path, b"%PDF-1.4\n"))
        if path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if path == "/health/ready":
            return httpx.Response(200, json={"status": "ready"})
        if path == "/metrics":
            return httpx.Response(200, text="notebook_http_requests_total 1\n")
        if path == "/auth/register":
            return httpx.Response(
                201,
                json={"token": "jwt-tok"},
                headers={"X-RateLimit-Limit": "10", "X-RateLimit-Remaining": "9"},
            )
        if path == "/notebooks" and request.method == "POST":
            return httpx.Response(201, json={"id": nb_id, "title": "Smoke"})
        if path == f"/notebooks/{nb_id}":
            if request.method == "DELETE":
                return httpx.Response(200, json={"success": True})
            return httpx.Response(404, json={"detail": "Notebook not found"})
        if path == f"/notebooks/{nb_id}/usage":
            return httpx.Response(404, json={"detail": "Notebook not found"})
        if path == f"/notebooks/{nb_id}/sources/upload-url":
            return httpx.Response(
                200,
                json={
                    "source_id": src_id,
                    "put_url": f"http://s3.test/uploads/{src_id}.pdf",
                    "headers": {"Content-Type": "application/pdf"},
                },
            )
        if path == f"/sources/{src_id}/confirm":
            return httpx.Response(200, json={"status": "queued"})
        if path == f"/sources/{src_id}":
            return httpx.Response(200, json={"id": src_id, "status": "ready"})
        if path == f"/sources/{src_id}/events":
            return httpx.Response(
                200,
                text='event: source.ready\nid: 0-0\ndata: {"status":"ready"}\n\n',
            )
        if path == f"/sources/{src_id}/view-url":
            return httpx.Response(200, json={"get_url": f"http://s3.test/uploads/{src_id}.pdf"})
        if path == f"/sources/{src_id}/content":
            return httpx.Response(
                200,
                json={"id": src_id, "title": "smoke.pdf", "type": "pdf", "content": "Mandvi-W04 3,420"},
            )
        if path == f"/notebooks/{nb_id}/chat":
            chat_idx += 1
            # Return retrieval=550ms on first query to trigger SLA failure
            cite = json.dumps({"marker": 1, "verified": True, "source_id": src_id})
            sse = (
                'event: stream_start\ndata: {"message_id":"m1","conversation_id":"c1"}\n\n'
                'event: token\ndata: {"text":"Mandvi-W04 recorded 3,420 mg/L TDS [1]."}\n\n'
                f'event: citation_verify\ndata: {cite}\n\n'
                'event: done\ndata: {"message_id":"m1","usage":{"cost_usd":0.001,"latency_ms":{"retrieval":550,"rerank":80,"ttft":900,"total":1200}}}\n\n'
            )
            return httpx.Response(200, text=sse, headers={"Content-Type": "text/event-stream"})
        if path == f"/artifacts/{art_id}" and request.method == "DELETE":
            return httpx.Response(200, json={"success": True})
        raise AssertionError(f"Unexpected path: {request.method} {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
        report = await run_smoke_suite(
            mode="live",
            api_base_url="http://api.test",
            web_base_url="http://web.test",
            max_retrieval_ms=400.0,
            client=mock_client,
        )
        assert report.passed is False
        assert report.stages[-1].name == "5_grounded_sse_chat_and_latency_sla"
        assert report.stages[-1].passed is False
        assert "550" in (report.stages[-1].error or "")
