"""Evidence sufficiency checks kept separate from reranker score calibration."""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.config import settings
from app.rag.query_intent import QueryIntent, classify_query_intent
from app.rag.reranker import RerankResult

_GENERIC_QUERY_TERMS = {
    "a", "about", "an", "and", "are", "as", "at", "be", "brief", "can", "could", "describe",
    "did", "do", "does", "document", "explain", "find", "for", "from", "give", "has", "have",
    "how", "i", "in", "information", "is", "it", "its", "main", "me", "of", "on", "or", "please",
    "provide", "say", "show", "source", "sources", "tell", "that", "the", "their", "this", "to",
    "was", "what", "when", "where", "which", "who", "why", "with", "would", "you",
}


@dataclass(frozen=True, slots=True)
class EvidenceDecision:
    """Decision and safe diagnostics for whether retrieved text supports answering."""

    sufficient: bool
    reason: str
    matched_terms: int
    query_terms: int


def _meaningful_terms(query: str) -> set[str]:
    terms = {
        term.lower()
        for term in re.findall(r"\b[\w'-]+\b", query, flags=re.UNICODE)
        if len(term) > 1
    }
    return terms - _GENERIC_QUERY_TERMS


class EvidenceEvaluator:
    """Evaluate evidence using model scores or lexical support, never mixed scales."""

    def __init__(
        self,
        *,
        fallback_min_coverage: float | None = None,
    ) -> None:
        self.fallback_min_coverage = (
            settings.RERANKER_FALLBACK_MIN_COVERAGE
            if fallback_min_coverage is None
            else fallback_min_coverage
        )

    def evaluate(
        self,
        query: str,
        rerank_result: RerankResult,
        *,
        intent: QueryIntent | None = None,
    ) -> EvidenceDecision:
        """Check retrieved support for factual, conceptual, and overview queries."""
        effective_intent = intent or classify_query_intent(query)
        chunks = [item.chunk for item in rerank_result.chunks if item.chunk.text.strip()]
        if not chunks:
            return EvidenceDecision(False, "no_retrieved_evidence", 0, 0)

        if effective_intent == QueryIntent.OVERVIEW:
            return EvidenceDecision(True, "representative_document_evidence", 0, 0)

        query_terms = _meaningful_terms(query)
        if not query_terms:
            return EvidenceDecision(False, "no_specific_evidence_terms", 0, 0)

        candidate_terms = [
            set(
                term.lower()
                for term in re.findall(r"\b[\w'-]+\b", chunk.text, flags=re.UNICODE)
            )
            for chunk in chunks
        ]
        best_matches = max(
            (len(query_terms & terms) for terms in candidate_terms),
            default=0,
        )
        union_matches = len(query_terms & set.union(*candidate_terms))
        best_coverage = best_matches / len(query_terms)
        union_coverage = union_matches / len(query_terms)
        lexical_support = (
            best_coverage >= self.fallback_min_coverage
            or (
                union_matches >= 2
                and union_coverage >= self.fallback_min_coverage
            )
        )

        if rerank_result.reranker_type == "heuristic":
            return EvidenceDecision(
                lexical_support,
                "lexical_support" if lexical_support else "heuristic_without_query_support",
                union_matches,
                len(query_terms),
            )

        top_score = rerank_result.top_score
        if top_score is None:
            top_score = max((item.rerank_score for item in rerank_result.chunks), default=None)
        score_support = top_score is not None and top_score >= rerank_result.min_score
        sufficient = score_support or lexical_support
        reason = (
            "reranker_score"
            if score_support
            else "lexical_support"
            if lexical_support
            else "insufficient_relevance"
        )
        return EvidenceDecision(sufficient, reason, union_matches, len(query_terms))
