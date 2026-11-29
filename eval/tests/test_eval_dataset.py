"""Automated validation suite for Day 21 multilingual & unanswerable RAG eval dataset."""
from __future__ import annotations

import json
import uuid
from unittest.mock import MagicMock

import pymupdf
import pytest
from app.rag.parent_context import ParentContext
from app.rag.prompt_builder import PromptBuilder
from app.rag.query_rewriter import QueryRewriter
from pydantic import ValidationError

from eval.dataset_loader import (
    DEFAULT_DATASET_DIR,
    build_canonical_text,
    extract_document_blocks,
    load_corpus_manifest,
    load_eval_dataset,
    sha256_file,
    validate_dataset_integrity,
)
from eval.schema import EvalDataset, QAEvalCase
from eval.validate_dataset import main as validate_cli_main
from worker.ingestion.chunker import StructureAwareChunker


def test_corpus_manifest_integrity_and_formats() -> None:
    manifest = load_corpus_manifest(DEFAULT_DATASET_DIR)
    assert len(manifest.documents) == 6

    formats = {doc.source_type for doc in manifest.documents}
    assert formats == {"pdf", "html", "markdown", "pptx", "transcript"}

    languages = {doc.language for doc in manifest.documents}
    assert languages == {"en", "hi", "mixed"}

    for doc in manifest.documents:
        path = DEFAULT_DATASET_DIR / doc.relative_path
        assert path.exists(), f"Missing corpus file: {path}"
        assert sha256_file(path) == doc.sha256
        assert doc.word_count > 100
        assert doc.token_count > 100


def test_eval_dataset_volume_and_stratified_distribution() -> None:
    dataset = load_eval_dataset(dataset_dir=DEFAULT_DATASET_DIR)
    stats = dataset.compute_statistics()

    assert stats.total_cases >= 100
    assert stats.total_cases == 120
    assert stats.answerable_cases == 95
    assert stats.unanswerable_cases == 25

    assert stats.by_language["en"] >= 40
    assert stats.by_language["hi"] >= 25
    assert stats.by_language["mixed"] >= 25
    assert stats.answerable_by_language == {"en": 45, "hi": 25, "mixed": 25}
    assert stats.unanswerable_by_language == {"en": 19, "hi": 3, "mixed": 3}

    for reason_cat in (
        "unanswerable_ood",
        "unanswerable_near_miss",
        "unanswerable_false_premise",
        "unanswerable_temporal_mismatch",
    ):
        assert stats.by_category.get(reason_cat, 0) >= 4

    assert stats.by_category.get("multi_hop", 0) >= 5
    assert stats.by_category.get("cross_document", 0) >= 5
    assert stats.by_category.get("table_reasoning", 0) >= 10
    assert stats.by_category.get("temporal_media", 0) >= 2
    assert stats.multi_turn_cases >= 6
    assert stats.scoped_filter_cases >= 6

    # Every corpus document must be substantially represented in gold citations
    manifest = load_corpus_manifest(DEFAULT_DATASET_DIR)
    for doc in manifest.documents:
        assert stats.by_document_citations.get(doc.doc_id, 0) >= 10


def test_full_dataset_validation_and_chunk_grounding() -> None:
    report = validate_dataset_integrity(
        DEFAULT_DATASET_DIR,
        verify_chunks=True,
        min_total_cases=100,
    )
    assert report.valid is True, f"Validation errors: {report.errors}"
    assert report.errors == []
    assert report.document_count == 6
    assert report.total_parent_chunks >= 30
    assert report.total_child_chunks >= 50


def test_rotated_pdf_pptx_notes_and_transcript_locators() -> None:
    manifest = load_corpus_manifest(DEFAULT_DATASET_DIR)

    # 1. Verify rotated PDF page 4 normalizes bounding boxes to [0, 1]
    pdf_doc = manifest.get_document("doc_hydrology_en")
    pdf_path = DEFAULT_DATASET_DIR / pdf_doc.relative_path
    with pymupdf.open(str(pdf_path)) as raw_pdf:
        assert raw_pdf[3].rotation == 90

    pdf_blocks = extract_document_blocks(pdf_doc, DEFAULT_DATASET_DIR)
    page4_blocks = [b for b in pdf_blocks if b.page == 4]
    assert page4_blocks
    for blk in page4_blocks:
        assert blk.bbox is not None
        x0, y0, x1, y1 = blk.bbox
        assert 0.0 <= x0 < x1 <= 1.0
        assert 0.0 <= y0 < y1 <= 1.0

    # 2. Verify PPTX speaker notes are extracted with Slide N > Speaker Notes path
    pptx_doc = manifest.get_document("doc_climate_board_pptx")
    pptx_blocks = extract_document_blocks(pptx_doc, DEFAULT_DATASET_DIR)
    notes_blocks = [b for b in pptx_blocks if "Speaker Notes" in b.heading_path]
    assert len(notes_blocks) == 5

    # 3. Verify transcript blocks preserve monotonic time_span locators
    tr_doc = manifest.get_document("doc_field_podcast_transcript")
    tr_blocks = extract_document_blocks(tr_doc, DEFAULT_DATASET_DIR)
    assert len(tr_blocks) == 7
    prev_end = -1.0
    for blk in tr_blocks:
        assert blk.kind == "transcript"
        assert blk.time_span is not None
        assert blk.time_span[0] > prev_end
        assert blk.time_span[1] > blk.time_span[0]
        prev_end = blk.time_span[1]


def test_prompt_builder_and_query_rewriter_compatibility() -> None:
    manifest = load_corpus_manifest(DEFAULT_DATASET_DIR)
    dataset = load_eval_dataset(dataset_dir=DEFAULT_DATASET_DIR)

    # Multi-turn English cases should trigger QueryRewriter anaphora detection
    rewriter = QueryRewriter(gateway=MagicMock())
    en_multi_turn = [
        c for c in dataset.cases if c.language == "en" and c.conversation_history
    ]
    assert len(en_multi_turn) == 6
    for case in en_multi_turn:
        history = [t.model_dump() for t in case.conversation_history]
        assert rewriter.should_rewrite(case.question, history) is True

    # Chunked multilingual blocks format cleanly inside XML <source_context>
    hi_doc = manifest.get_document("doc_jal_jeevan_hi")
    hi_blocks = extract_document_blocks(hi_doc, DEFAULT_DATASET_DIR)
    parents, _ = StructureAwareChunker().chunk(hi_blocks, source_title=hi_doc.title)
    ctx = ParentContext(
        citation_index=1,
        parent_id=uuid.uuid4(),
        source_id=uuid.uuid4(),
        notebook_id=uuid.uuid4(),
        source_title=hi_doc.title,
        section_path=parents[0].section_path,
        text=parents[0].text,
        page_start=None,
        page_end=None,
        token_count=parents[0].token_count,
        best_rerank_score=0.95,
        primary_child_id=uuid.uuid4(),
    )
    built = PromptBuilder().build_prompt("कुल सेंसर नोड्स कितने हैं?", [ctx])
    assert '<source_context id="1"' in built.context_blocks
    assert "48,500" in built.context_blocks
    assert len(build_canonical_text(hi_blocks)) > 1000


def test_schema_rejects_invalid_qa_cases() -> None:
    # Answerable case without gold_evidence must fail
    with pytest.raises(ValidationError):
        QAEvalCase(
            id="eval-en-901",
            language="en",
            answerable=True,
            category="single_hop",
            difficulty="medium",
            notebook_group="coastal_water_and_grid",
            question="What is the TDS at Mandvi-W04?",
            expected_answer="3,420 mg/L",
            expected_refusal=False,
            required_facts=["3,420 mg/L"],
            gold_evidence=[],
        )

    # Unanswerable case with expected_refusal=False or empty forbidden_claims must fail
    with pytest.raises(ValidationError):
        QAEvalCase(
            id="eval-unans-901",
            language="en",
            answerable=False,
            category="unanswerable_ood",
            difficulty="medium",
            notebook_group="coastal_water_and_grid",
            question="What is the 2026 tariff in Singapore?",
            expected_answer="The provided sources do not contain sufficient evidence.",
            expected_refusal=False,
            unanswerable_reason="out_of_corpus",
            forbidden_claims=["SGD 1.40"],
        )

    # Duplicate IDs across dataset must fail
    sample = {
        "id": "eval-en-902",
        "language": "en",
        "answerable": False,
        "category": "unanswerable_ood",
        "difficulty": "medium",
        "notebook_group": "cross_domain",
        "question": "First unique out-of-corpus question?",
        "expected_answer": "Insufficient evidence.",
        "expected_refusal": True,
        "unanswerable_reason": "out_of_corpus",
        "forbidden_claims": ["fake claim"],
    }
    with pytest.raises(ValidationError):
        EvalDataset(
            version="1.0.0",
            name="dup_test",
            description="Duplicate ID test",
            cases=[sample, {**sample, "question": "Second distinct out-of-corpus question?"}],
        )


def test_validate_dataset_cli_json_output(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = validate_cli_main(["--json"])
    assert exit_code == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["valid"] is True
    assert payload["statistics"]["total_cases"] == 120
    assert payload["errors"] == []
