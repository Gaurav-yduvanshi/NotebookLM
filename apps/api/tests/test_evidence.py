from __future__ import annotations

import uuid

from app.rag.evidence import EvidenceEvaluator
from app.rag.query_intent import QueryIntent, classify_query_intent
from app.rag.reranker import RerankedChunk, RerankResult
from app.rag.retrieval import RetrievedChunk


def _rerank_result(
    texts: list[str],
    *,
    reranker_type: str = "heuristic",
    score: float = 0.1,
    min_score: float = 0.25,
) -> RerankResult:
    chunks = [
        RetrievedChunk(
            id=uuid.uuid4(),
            parent_id=uuid.uuid4(),
            source_id=uuid.uuid4(),
            notebook_id=uuid.uuid4(),
            text=text,
            section_path="Section",
            page_number=index + 1,
            bboxes=None,
            char_start=None,
            char_end=None,
            timestamp_start=None,
            timestamp_end=None,
            rrf_score=1 / (60 + index),
            vector_distance=None,
            bm25_score=None,
            vector_rank=None,
            bm25_rank=None,
        )
        for index, text in enumerate(texts)
    ]
    return RerankResult(
        chunks=[
            RerankedChunk(chunk=chunk, rerank_score=score, rerank_rank=index + 1)
            for index, chunk in enumerate(chunks)
        ],
        refusal_triggered=False,
        top_score=score,
        reranker_type=reranker_type,
        min_score=min_score,
    )


def test_summary_and_document_overview_queries_use_overview_intent() -> None:
    for query in (
        "Summarize this document",
        "What does this notebook contain?",
        "Explain the main concepts discussed in the document",
    ):
        assert classify_query_intent(query) == QueryIntent.OVERVIEW
        decision = EvidenceEvaluator().evaluate(
            query,
            _rerank_result(["BFS explores graph nodes using a queue."]),
        )
        assert decision.sufficient is True
        assert decision.reason == "representative_document_evidence"


def test_specific_factual_question_requires_matching_evidence() -> None:
    query = "Explain BFS"
    result = _rerank_result(["Breadth-first search (BFS) explores a graph level by level."])

    decision = EvidenceEvaluator().evaluate(query, result)

    assert decision.sufficient is True
    assert decision.reason == "lexical_support"


def test_multi_chunk_evidence_is_aggregated_without_comparing_heuristic_score() -> None:
    query = "Explain BFS traversal in grid world with visited nodes and queue operations"
    result = _rerank_result(
        [
            "BFS explores graph nodes.",
            "Traversal visits grid world cells.",
            "A queue stores visited nodes.",
        ],
        score=0.18,
        min_score=0.25,
    )

    decision = EvidenceEvaluator().evaluate(query, result)

    assert decision.sufficient is True
    assert decision.matched_terms >= 2
    assert decision.reason == "lexical_support"


def test_cross_encoder_threshold_is_used_only_for_cross_encoder_scores() -> None:
    query = "Explain BFS"
    candidates = ["Breadth-first search (BFS) visits graph nodes."]

    heuristic = _rerank_result(
        candidates,
        reranker_type="heuristic",
        score=0.1,
        min_score=0.99,
    )
    cross_encoder = _rerank_result(
        candidates,
        reranker_type="cross_encoder",
        score=0.1,
        min_score=0.99,
    )
    cross_encoder_without_support = _rerank_result(
        ["Marine biology describes whale migration."],
        reranker_type="cross_encoder",
        score=0.1,
        min_score=0.99,
    )

    assert EvidenceEvaluator().evaluate(query, heuristic).sufficient is True
    assert EvidenceEvaluator().evaluate(query, cross_encoder).sufficient is True
    assert EvidenceEvaluator().evaluate(query, cross_encoder_without_support).sufficient is False


def test_unsupported_question_is_refused_even_when_candidates_exist() -> None:
    query = "What information is not available about Mars?"
    result = _rerank_result(["BFS explores graph nodes using a queue."])

    decision = EvidenceEvaluator().evaluate(query, result)

    assert decision.sufficient is False
    assert decision.reason == "heuristic_without_query_support"
