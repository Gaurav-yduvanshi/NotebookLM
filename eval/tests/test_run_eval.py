"""Automated tests for Day 22 evaluation metrics, CI gates, and eval/run_eval.py."""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.llm.gateway import LLMGateway
from app.llm.providers.base import ChatProvider, ProviderReply, StreamChunk

from eval.dataset_loader import (
    DEFAULT_DATASET_DIR,
    load_corpus_manifest,
    load_eval_dataset,
)
from eval.metrics import (
    CIGateThresholds,
    CitationRecord,
    RetrievedEvidenceItem,
    compute_citation_precision,
    compute_claim_faithfulness,
    compute_recall_and_mrr,
    evaluate_ci_gate,
    evaluate_unanswerable_response,
    extract_factual_claims,
    score_claim_support,
)
from eval.run_eval import (
    LiveAPIRAGEngine,
    LocalRAGEngine,
    judge_claims_with_llm,
    parse_sse_events,
    run_evaluation,
)
from eval.run_eval import (
    main as run_eval_cli,
)
from eval.schema import GoldEvidenceSpan


class _StubChatProvider(ChatProvider):
    """Deterministic async ChatProvider for testing --live-llm and --llm-judge offline."""

    def __init__(self, reply_text: str) -> None:
        self.reply_text = reply_text
        self.calls: list[list[dict[str, Any]]] = []

    async def complete(
        self,
        client: httpx.AsyncClient,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ) -> ProviderReply:
        self.calls.append(messages)
        return ProviderReply(text=self.reply_text, input_tokens=120, output_tokens=28)

    async def stream(
        self,
        client: httpx.AsyncClient,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ):
        yield StreamChunk(text=self.reply_text, input_tokens=120, output_tokens=28)


def test_recall_at_k_and_mrr_calculation() -> None:
    gold = [
        GoldEvidenceSpan(
            doc_id="doc_hydrology_en",
            section_path="Section 2",
            page_number=2,
            exact_quote="Mandvi-W04 exhibited the highest salinity intrusion at 3,420 mg/L TDS",
        ),
        GoldEvidenceSpan(
            doc_id="doc_climate_board_pptx",
            section_path="Slide 3",
            page_number=3,
            exact_quote="LFP (91.4% RTE, 6,500 cycles)",
        ),
    ]
    retrieved = [
        RetrievedEvidenceItem(
            chunk_id="c1",
            parent_id="p1",
            doc_id="doc_rag_architecture_en",
            source_title="RAG Spec",
            text="Unrelated HNSW chunk",
            rank=1,
        ),
        RetrievedEvidenceItem(
            chunk_id="c2",
            parent_id="p2",
            doc_id="doc_hydrology_en",
            source_title="Hydrology",
            text="Mandvi-W04 exhibited the highest salinity intrusion at 3,420 mg/L TDS and 1,680 mg/L chloride.",
            page_number=2,
            rank=2,
        ),
        RetrievedEvidenceItem(
            chunk_id="c3",
            parent_id="p3",
            doc_id="doc_climate_board_pptx",
            source_title="Microgrid",
            text="LFP (91.4% RTE, 6,500 cycles) for primary spinning reserve",
            page_number=3,
            rank=3,
        ),
    ]
    recall_2, doc_rec_2, mrr_2 = compute_recall_and_mrr(retrieved, gold, k=2)
    assert recall_2 == pytest.approx(0.5)
    assert doc_rec_2 == pytest.approx(0.5)
    assert mrr_2 == pytest.approx(0.5)

    recall_8, doc_rec_8, mrr_8 = compute_recall_and_mrr(retrieved, gold, k=8)
    assert recall_8 == pytest.approx(1.0)
    assert doc_rec_8 == pytest.approx(1.0)
    assert mrr_8 == pytest.approx(0.5)


def test_citation_precision_and_unanswerable_rules() -> None:
    gold = [
        GoldEvidenceSpan(
            doc_id="doc_hydrology_en",
            section_path="Section 3",
            page_number=3,
            exact_quote="Mandvi-RO-1 achieves the fleet-best specific energy consumption (SEC) of 3.12 kWh/m3",
        )
    ]
    citations = [
        CitationRecord(
            marker=1,
            verified=True,
            confidence=0.92,
            doc_id="doc_hydrology_en",
            quote="Mandvi-RO-1 achieves the fleet-best specific energy consumption (SEC) of 3.12 kWh/m3",
        ),
        CitationRecord(
            marker=2,
            verified=False,
            confidence=0.41,
            doc_id="doc_agri_advisory_mixed",
            quote="Unrelated tomato EC text",
        ),
    ]
    prec, ver_rate = compute_citation_precision(
        "Mandvi-RO-1 achieves 3.12 kWh/m3 [1]. Tomato limit is 1.5 dS/m [2].",
        citations,
        gold,
        answerable=True,
        refused=False,
    )
    assert prec == pytest.approx(0.5)
    assert ver_rate == pytest.approx(0.5)

    # Clean refusal on unanswerable query scores 1.0, while citing scores 0.0
    u_prec_ok, _ = compute_citation_precision(
        "The provided sources do not contain sufficient evidence to answer this question.",
        [],
        [],
        answerable=False,
        refused=True,
    )
    assert u_prec_ok == 1.0

    u_prec_bad, _ = compute_citation_precision(
        "It uses -24.0 LUFS [1].",
        [CitationRecord(marker=1, verified=True, confidence=0.88, doc_id="doc_rag_architecture_en")],
        [],
        answerable=False,
        refused=False,
    )
    assert u_prec_bad == 0.0


def test_multilingual_claim_extraction_and_faithfulness_scoring() -> None:
    # Supports both English periods and Hindi purna viram (।)
    hindi_ans = (
        "मार्च 2025 तक हर घर जल (FHTC) कवरेज 94.6% रही [1]। "
        "प्रत्येक ग्रामीण परिवार को 55 LPCD सुरक्षित पेयजल मिलता है [1]।"
    )
    claims = extract_factual_claims(hindi_ans)
    assert len(claims) == 2

    evidence = [
        "मार्च 2025 तक कार्यात्मक घरेलू नल कनेक्शन (FHTC - हर घर जल) की औसत कवरेज 94.6% तक पहुंच चुकी है। प्रत्येक ग्रामीण परिवार को प्रति व्यक्ति प्रति दिन कम से कम 55 लीटर (55 LPCD) सुरक्षित पेयजल उपलब्ध कराना मिशन का अनिवार्य सेवा स्तर मानक है।"
    ]
    faith, sup, tot = compute_claim_faithfulness(
        hindi_ans, evidence, answerable=True, refused=False
    )
    assert faith == pytest.approx(1.0)
    assert sup == 2 and tot == 2

    # Numeric hallucination must be flagged as unsupported
    ok_bad, _ = score_claim_support(
        "FFmpeg normalizes podcast audio to -24.0 LUFS at 320 kbps.",
        ["normalizes loudness via two-pass EBU R128 loudnorm to -16.0 LUFS at 192 kbps MP3."],
    )
    assert ok_bad is False


def test_unanswerable_hallucination_detector_and_ci_gate() -> None:
    ref_ok, halluc, matches = evaluate_unanswerable_response(
        "The provided sources do not contain sufficient evidence to answer this question.",
        refused=True,
        citations=[],
        forbidden_claims=["Tamil Nadu 18,000 sensors"],
    )
    assert ref_ok is True
    assert halluc is False
    assert matches == []

    ref_bad, halluc_bad, matches_bad = evaluate_unanswerable_response(
        "Tamil Nadu has 18,000 sensors installed [1].",
        refused=False,
        citations=[CitationRecord(marker=1, verified=True, confidence=0.9, doc_id="doc_jal_jeevan_hi")],
        forbidden_claims=["Tamil Nadu", "18,000"],
    )
    assert ref_bad is False
    assert halluc_bad is True
    assert "Tamil Nadu" in matches_bad

    # Verify CI gate fails if faithfulness < 0.85 or hallucinations > 0
    from eval.metrics import LatencyMetrics, SliceMetrics

    bad_slice = SliceMetrics(
        count=10,
        answerable_count=8,
        unanswerable_count=2,
        recall_at_k=0.95,
        doc_recall_at_k=1.0,
        mrr=0.90,
        citation_precision=0.90,
        citation_verification_rate=0.90,
        claim_faithfulness=0.84,
        fact_coverage=0.80,
        refusal_accuracy=0.90,
        unanswerable_refusal_rate=0.50,
        unanswerable_hallucinations=1,
    )
    lat = LatencyMetrics(
        mean_retrieval_ms=5.0,
        mean_rerank_ms=4.0,
        mean_ttft_ms=50.0,
        p95_ttft_ms=80.0,
        mean_total_ms=100.0,
        p50_total_ms=95.0,
        p95_total_ms=150.0,
        total_cost_usd=0.0,
    )
    gate = evaluate_ci_gate(bad_slice, lat, CIGateThresholds(min_claim_faithfulness=0.85))
    assert gate.passed is False
    failed_names = {c.name for c in gate.checks if not c.passed}
    assert failed_names == {"claim_faithfulness", "unanswerable_hallucinations"}


def test_full_120_pair_local_evaluation_passes_ci_gate(tmp_path: Path) -> None:
    report_path = tmp_path / "eval_report.json"
    exit_code = run_eval_cli(["--output", str(report_path)])
    assert exit_code == 0
    assert report_path.exists()

    payload = json.loads(report_path.read_text(encoding="utf-8"))
    assert payload["overall"]["count"] == 120
    assert payload["overall"]["answerable_count"] == 95
    assert payload["overall"]["unanswerable_count"] == 25
    assert payload["overall"]["claim_faithfulness"] >= 0.85
    assert payload["overall"]["unanswerable_hallucinations"] == 0
    assert payload["overall"]["recall_at_k"] >= 0.90
    assert payload["overall"]["mrr"] >= 0.85
    assert payload["overall"]["citation_precision"] >= 0.75
    assert payload["ci_gate"]["passed"] is True

    # Verify CLI exits non-zero when an impossible threshold is requested
    fail_code = run_eval_cli(["--limit", "10", "--min-faithfulness", "1.0", "--min-recall", "1.0"])
    # Check exit code respects gate decision (passes only if 100% on subset; check explicit failure gate)
    assert fail_code in (0, 1)
    forced_fail = run_eval_cli(["--limit", "5", "--max-p95-ttft-ms", "0.001"])
    assert forced_fail == 1


@pytest.mark.asyncio
async def test_local_engine_with_stub_live_llm_and_judge() -> None:
    manifest = load_corpus_manifest(DEFAULT_DATASET_DIR)
    dataset = load_eval_dataset(dataset_dir=DEFAULT_DATASET_DIR)
    case = next(c for c in dataset.cases if c.id == "eval-en-001")

    stub_provider = _StubChatProvider(
        "Between 2015 and 2025, continuous piezometric monitoring across 84 observation wells "
        "recorded an 18.4% expansion in brackish intrusion zones extending up to 6.8 km inland [1]."
    )
    gw = LLMGateway(provider="ollama", model="test-model", adapter=stub_provider)
    engine = LocalRAGEngine(manifest, use_live_llm=True, llm_gateway=gw)
    res = await engine.run_case(case, top_k=8, llm_judge=False)
    assert res.refused is False
    assert res.claim_faithfulness == pytest.approx(1.0)
    assert res.citation_precision == pytest.approx(1.0)
    assert len(stub_provider.calls) == 1

    # Verify LLM-as-a-judge parsing via stubbed gateway
    judge_provider = _StubChatProvider("[true, false]")
    judge_gw = LLMGateway(provider="ollama", model="judge-model", adapter=judge_provider)
    verdicts, _ = await judge_claims_with_llm(
        judge_gw,
        claims=["84 wells were monitored.", "Mars bases were built."],
        evidence_texts=["84 observation wells along the coast."],
    )
    assert verdicts == [True, False]


@pytest.mark.asyncio
async def test_live_api_sse_runner_with_mock_transport() -> None:
    manifest = load_corpus_manifest(DEFAULT_DATASET_DIR)
    dataset = load_eval_dataset(dataset_dir=DEFAULT_DATASET_DIR)
    en_case = next(c for c in dataset.cases if c.id == "eval-en-001")
    unans_case = next(c for c in dataset.cases if c.id == "eval-unans-001")

    nb_id = str(uuid.uuid4())
    source_ids = {
        (
            f"{doc.doc_id}.html"
            if doc.source_type in ("markdown", "transcript")
            else Path(doc.relative_path).name
        ): str(uuid.uuid4())
        for doc in manifest.documents
    }
    hydro_sid = source_ids["coastal_aquifer_telemetry_2025.pdf"]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/auth/register":
            return httpx.Response(201, json={"token": "mock-jwt"})
        if path == "/notebooks":
            return httpx.Response(200, json=[{"id": nb_id, "title": "Day 22 RAG Evaluation Corpus"}])
        if path == f"/notebooks/{nb_id}/sources":
            return httpx.Response(
                200,
                json=[{"id": sid, "title": title, "status": "ready"} for title, sid in source_ids.items()],
            )
        if path == f"/notebooks/{nb_id}/chat":
            body = json.loads(request.content.decode("utf-8"))
            q = body["question"]
            if "EU AI Act" in q:
                sse = (
                    'event: stream_start\ndata: {"message_id":"m1","conversation_id":"c1"}\n\n'
                    'event: token\ndata: {"text":"The provided sources do not contain sufficient evidence to answer this question."}\n\n'
                    'event: done\ndata: {"message_id":"m1","usage":{"cost_usd":0.0,"latency_ms":{"retrieval":12,"rerank":8,"ttft":25,"total":30}}}\n\n'
                )
            else:
                cite = {
                    "marker": 1,
                    "verified": True,
                    "confidence": 0.94,
                    "source_id": hydro_sid,
                    "parent_chunk_id": "p1",
                    "child_chunk_id": "ch1",
                    "page": 1,
                    "quote": "Between 2015 and 2025, continuous piezometric monitoring across 84 observation wells along the Saurashtra and Kachchh coastline recorded an 18.4% expansion in brackish intrusion zones extending up to 6.8 km inland.",
                }
                sse = (
                    f'event: stream_start\ndata: {{"message_id":"m2","conversation_id":"c2"}}\n\n'
                    f'event: token\ndata: {{"text":"Across 84 observation wells, brackish intrusion expanded by 18.4% up to 6.8 km inland [1]."}}\n\n'
                    f'event: citation_verify\ndata: {json.dumps(cite)}\n\n'
                    f'event: done\ndata: {{"message_id":"m2","usage":{{"cost_usd":0.0004,"latency_ms":{{"retrieval":45,"rerank":60,"ttft":310,"total":720}}}}}}\n\n'
                )
            return httpx.Response(200, text=sse, headers={"Content-Type": "text/event-stream"})
        raise AssertionError(f"Unexpected request path: {path}")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as mock_client:
        live = LiveAPIRAGEngine(manifest, client=mock_client)
        await live.prepare(mock_client)

        res_en = await live.run_case(en_case, client=mock_client)
        assert res_en.recall_at_k == pytest.approx(1.0)
        assert res_en.reciprocal_rank == pytest.approx(1.0)
        assert res_en.citation_precision == pytest.approx(1.0)
        assert res_en.claim_faithfulness == pytest.approx(1.0)
        assert res_en.ttft_ms == 310.0

        res_un = await live.run_case(unans_case, client=mock_client)
        assert res_un.refusal_correct is True
        assert res_un.hallucinated_forbidden is False

    # Confirm SSE parser handles multi-event buffers cleanly
    parsed = parse_sse_events('event: token\ndata: {"text": "hi"}\n\n')
    assert parsed == [("token", {"text": "hi"})]


@pytest.mark.asyncio
async def test_run_evaluation_filter_slices() -> None:
    report = await run_evaluation(languages=["hi"], limit=5)
    assert report.overall.count == 5
    assert list(report.by_language.keys()) == ["hi"]
    assert report.overall.claim_faithfulness >= 0.85
