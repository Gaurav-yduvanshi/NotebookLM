"""
apps/api/app/rag/citation_verifier.py
=====================================
Sentence-level Citation Verifier with Parent-to-Child Sub-Alignment.

As LLM tokens stream, sentences are segmented via regex (r'([.!?]\\s+)').
Each cited block [n] refers to a 600-800 token ParentChunk. This verifier
resolves [n] down to the exact 150-200 token ChildChunk that best supports
the claim using Cosine Similarity + Fast NLI Entailment scoring.

If confidence >= 0.70:
    Emits verified: true with child_chunk_id, bounding boxes, page number, and quote.
If confidence < 0.70:
    Emits verified: false with reason "Low support" (amber badge in UI).
"""
from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass
from typing import Any

import structlog

from app.rag.embeddings import QueryEmbeddingProvider, get_embedding_provider
from app.rag.parent_context import PreloadedContext, SiblingChildChunk

log = structlog.get_logger(__name__)

# Common English stop words filtered out during NLI token containment checks
_STOP_WORDS = {
    "a", "about", "above", "after", "again", "against", "all", "am", "an", "and", "any", "are",
    "aren't", "as", "at", "be", "because", "been", "before", "being", "below", "between", "both",
    "but", "by", "can", "can't", "cannot", "could", "couldn't", "did", "didn't", "do", "does",
    "doesn't", "doing", "don't", "down", "during", "each", "few", "for", "from", "further",
    "had", "hadn't", "has", "hasn't", "have", "haven't", "having", "he", "he'd", "he'll",
    "he's", "her", "here", "here's", "hers", "herself", "him", "himself", "his", "how",
    "how's", "i", "i'd", "i'll", "i'm", "i've", "if", "in", "into", "is", "isn't", "it",
    "it's", "its", "itself", "let's", "me", "more", "most", "mustn't", "my", "myself",
    "no", "nor", "not", "of", "off", "on", "once", "only", "or", "other", "ought", "our",
    "ours", "ourselves", "out", "over", "own", "same", "shan't", "she", "she'd", "she'll",
    "she's", "should", "shouldn't", "so", "some", "such", "than", "that", "that's", "the",
    "their", "theirs", "them", "themselves", "then", "there", "there's", "these", "they",
    "they'd", "they'll", "they're", "they've", "this", "those", "through", "to", "too",
    "under", "until", "up", "very", "was", "wasn't", "we", "we'd", "we'll", "we're",
    "we've", "were", "weren't", "what", "what's", "when", "when's", "where", "where's",
    "which", "while", "who", "who's", "whom", "why", "why's", "with", "won't", "would",
    "wouldn't", "you", "you'd", "you'll", "you're", "you've", "your", "yours", "yourself",
    # Attribution, discourse, and hedging tokens common in grounded answers
    "according", "reported", "studies", "study", "document", "source", "sources", "states",
    "notes", "shows", "indicates", "suggests", "recent", "findings", "author", "authors",
    "specifically", "furthermore", "additionally", "overall", "report", "claims", "evidence",
}

# Regex to detect sentence completions as tokens stream
SENTENCE_SPLIT_REGEX = re.compile(r"([.!?]+(?:\s+|\n+|$))")
# Regex to extract [1], [2], [12] citation markers
CITATION_MARKER_REGEX = re.compile(r"\[(\d+)\]")


@dataclass(frozen=True, slots=True)
class CitationVerificationResult:
    """Outcome of sentence-level citation verification."""

    marker: int
    verified: bool
    confidence: float
    parent_chunk_id: uuid.UUID | None = None
    child_chunk_id: uuid.UUID | None = None
    source_id: uuid.UUID | None = None
    page: int | None = None
    bboxes: list[dict[str, Any]] | None = None
    char_start: int | None = None
    char_end: int | None = None
    timestamp_start: float | None = None
    timestamp_end: float | None = None
    quote: str | None = None
    reason: str | None = None
    source_type: str | None = None

    def locator_type(self) -> str:
        """Infer the viewer locator family from source type and child coordinates."""
        if self.source_type == "image":
            return "image"
        if self.page is not None or self.bboxes:
            return "pdf"
        if self.timestamp_start is not None or self.timestamp_end is not None:
            return "audio"
        if self.char_start is not None or self.char_end is not None:
            return "text"
        return "pdf"

    def locator_payload(self) -> dict[str, Any]:
        """Return all available coordinates in the shared citation locator shape."""
        return {
            "type": self.locator_type(),
            "page": self.page,
            "bboxes": self.normalized_bboxes(),
            "char_start": self.char_start,
            "char_end": self.char_end,
            "timestamp_start": self.timestamp_start,
            "timestamp_end": self.timestamp_end,
        }

    def to_sse_payload(self) -> dict[str, Any]:
        """Format payload for the 'citation_verify' SSE event."""
        payload: dict[str, Any] = {
            "marker": self.marker,
            "verified": self.verified,
            "confidence": round(self.confidence, 3),
        }
        if self.verified:
            payload.update({
                "parent_chunk_id": str(self.parent_chunk_id) if self.parent_chunk_id else None,
                "child_chunk_id": str(self.child_chunk_id) if self.child_chunk_id else None,
                "source_id": str(self.source_id) if self.source_id else None,
                "page": self.page,
                "bboxes": self.normalized_bboxes(),
                "char_start": self.char_start,
                "char_end": self.char_end,
                "timestamp_start": self.timestamp_start,
                "timestamp_end": self.timestamp_end,
                "locator": self.locator_payload(),
                "quote": self.quote,
            })
        else:
            payload["reason"] = self.reason or "Low support"
        return payload

    def normalized_bboxes(self) -> list[list[float]]:
        """Normalize bboxes to standard [[x0, y0, x1, y1]] float arrays."""
        if not self.bboxes:
            return []
        page_rects: list[list[float]] = []
        fallback_rects: list[list[float]] = []
        for b in self.bboxes:
            rect: list[float] | None = None
            if isinstance(b, dict) and "x0" in b:
                rect = [float(b["x0"]), float(b["y0"]), float(b["x1"]), float(b["y1"])]
            elif (
                isinstance(b, dict)
                and isinstance(b.get("rect"), (list, tuple))
                and len(b["rect"]) >= 4
            ):
                rect = [float(x) for x in b["rect"][:4]]
            elif isinstance(b, (list, tuple)) and len(b) >= 4:
                rect = [float(x) for x in b[:4]]

            if rect is not None:
                fallback_rects.append(rect)
                if not (
                    isinstance(b, dict)
                    and "page" in b
                    and self.page is not None
                    and b["page"] != self.page
                ):
                    page_rects.append(rect)
        return page_rects or fallback_rects

    def to_db_dict(self) -> dict[str, Any]:
        """Format dictionary for persistence in PostgreSQL messages.citations."""
        return {
            "marker": self.marker,
            "verified": self.verified,
            "confidence": round(self.confidence, 3),
            "parent_chunk_id": str(self.parent_chunk_id) if self.parent_chunk_id else None,
            "child_chunk_id": str(self.child_chunk_id) if self.child_chunk_id else None,
            "source_id": str(self.source_id) if self.source_id else None,
            "char_start": self.char_start if self.verified else None,
            "char_end": self.char_end if self.verified else None,
            "timestamp_start": self.timestamp_start if self.verified else None,
            "timestamp_end": self.timestamp_end if self.verified else None,
            "locator": self.locator_payload() if self.verified else None,
            "quote": self.quote,
        }


class SentenceBuffer:
    """Incremental streaming buffer segmenting LLM tokens into complete sentences."""

    def __init__(self) -> None:
        self._buffer: str = ""

    def append(self, token: str) -> list[str]:
        """Append token and return list of newly completed sentences, if any."""
        self._buffer += token
        sentences: list[str] = []

        # Find all punctuation delimiters followed by space or newline
        while True:
            match = SENTENCE_SPLIT_REGEX.search(self._buffer)
            if not match:
                break
            end_pos = match.end()
            sentence = self._buffer[:end_pos].strip()
            self._buffer = self._buffer[end_pos:]
            if sentence:
                sentences.append(sentence)

        return sentences

    def flush(self) -> list[str]:
        """Return any remaining text in the buffer as the final sentence."""
        remaining = self._buffer.strip()
        self._buffer = ""
        return [remaining] if remaining else []


class CitationVerifier:
    """Async citation verifier with Cosine + NLI parent-to-child sub-alignment."""

    def __init__(
        self,
        embedding_provider: QueryEmbeddingProvider | None = None,
        confidence_threshold: float = 0.70,
    ) -> None:
        self.embedding_provider = embedding_provider or get_embedding_provider()
        self.confidence_threshold = confidence_threshold

    @staticmethod
    def parse_markers(text: str) -> list[int]:
        """Extract unique sorted citation numbers [n] from text."""
        markers: set[int] = set()
        for match in CITATION_MARKER_REGEX.finditer(text):
            try:
                val = int(match.group(1))
                if val > 0:
                    markers.add(val)
            except ValueError:
                continue
        return sorted(markers)

    def compute_cosine_similarity(self, vec_a: list[float], vec_b: list[float]) -> float:
        """Compute cosine similarity between two normalized vectors."""
        if not vec_a or not vec_b:
            return 0.0
        dot = sum(a * b for a, b in zip(vec_a, vec_b))
        # Ensure clamped into [0.0, 1.0] for support scoring
        return max(0.0, min(1.0, (dot + 1.0) / 2.0 if dot < 0 else dot))

    def compute_nli_entailment_score(self, sentence: str, premise: str) -> float:
        """Fast directional NLI entailment heuristic based on weighted claim support.

        Computes the ratio of substantive claims, numbers, entities, and keywords
        in the hypothesis (sentence) that are affirmed/entailed in the premise.
        """
        clean_sentence = re.sub(r"\[\d+\]", " ", sentence).lower()
        sentence_words = re.findall(r"\b[a-z0-9_%.-]+\b", clean_sentence)
        premise_tokens = re.findall(r"\b[a-z0-9_%.-]+\b", premise.lower())
        premise_words = set(premise_tokens)

        substantive = [w for w in sentence_words if w not in _STOP_WORDS]
        if not substantive:
            return 0.5

        total_weight = 0.0
        supported_weight = 0.0

        for word in substantive:
            # Digits, percentages, and metrics receive high weighting (vital factual claims)
            if re.search(r"\d", word):
                weight = 2.5
            elif len(word) >= 5:
                weight = 1.5
            else:
                weight = 1.0

            total_weight += weight
            if word in premise_words:
                supported_weight += weight

        if total_weight == 0.0:
            return 0.7

        base_score = supported_weight / total_weight

        # Continuous 3-gram match bonus for exact sub-phrase alignments
        if len(sentence_words) >= 3 and len(premise_tokens) >= 3:
            s_3grams = {tuple(sentence_words[i:i+3]) for i in range(len(sentence_words)-2)}
            p_3grams = {tuple(premise_tokens[i:i+3]) for i in range(len(premise_tokens)-2)}
            if s_3grams and (s_3grams & p_3grams):
                base_score = min(1.0, base_score + 0.15)

        return max(0.0, min(1.0, base_score))

    def score_child_support(
        self,
        sentence: str,
        child: SiblingChildChunk,
        sentence_vec: list[float] | None = None,
    ) -> float:
        """Score how strongly a sibling child chunk supports a given sentence."""
        clean_sentence = re.sub(r"\[\d+\]", "", sentence).strip()
        if not clean_sentence:
            return 0.0

        # 1. Cosine similarity
        if sentence_vec is None:
            sentence_vec = self.embedding_provider.get_query_embedding_optional(clean_sentence)
        child_vec = self.embedding_provider.get_query_embedding_optional(child.text)
        cosine_score = (
            self.compute_cosine_similarity(sentence_vec, child_vec)
            if sentence_vec is not None and child_vec is not None
            else 0.0
        )

        # 2. Fast NLI Entailment
        nli_score = self.compute_nli_entailment_score(clean_sentence, child.text)

        # 3. Composite Support Score:
        # NLI remains the support signal when model-based cosine is unavailable.
        if cosine_score >= 0.65:
            composite = 0.4 * cosine_score + 0.6 * nli_score
        else:
            composite = max(nli_score, 0.3 * cosine_score + 0.7 * nli_score)

        return round(composite, 4)

    def verify_sentence(
        self,
        sentence: str,
        preloaded: PreloadedContext,
    ) -> list[CitationVerificationResult]:
        """Verify all citation markers in a sentence against sibling child chunks."""
        markers = self.parse_markers(sentence)
        if not markers:
            return []

        clean_sentence = re.sub(r"\[\d+\]", "", sentence).strip()
        sentence_vec = (
            self.embedding_provider.get_query_embedding_optional(clean_sentence)
            if clean_sentence
            else None
        )

        results: list[CitationVerificationResult] = []

        for marker in markers:
            # 1. Map 1-based citation index [1]..[k] to parent context
            if marker < 1 or marker > len(preloaded.parents):
                results.append(
                    CitationVerificationResult(
                        marker=marker,
                        verified=False,
                        confidence=0.0,
                        reason=f"Citation [{marker}] exceeds retrieved sources ({len(preloaded.parents)})",
                    )
                )
                continue

            parent = preloaded.parents[marker - 1]
            sibling_children = preloaded.parent_to_children.get(marker, [])

            # If no sibling children preloaded, fallback unverified
            if not sibling_children:
                results.append(
                    CitationVerificationResult(
                        marker=marker,
                        verified=False,
                        confidence=0.0,
                        parent_chunk_id=parent.parent_id,
                        reason="No child chunks preloaded for parent",
                    )
                )
                continue

            # 2. Sub-align sentence against each sibling child chunk
            best_child: SiblingChildChunk | None = None
            best_score = -1.0

            for child in sibling_children:
                score = self.score_child_support(sentence, child, sentence_vec=sentence_vec)
                if score > best_score:
                    best_score = score
                    best_child = child

            # 3. Apply calibrated verification threshold (0.70)
            if best_child is not None and best_score >= self.confidence_threshold:
                results.append(
                    CitationVerificationResult(
                        marker=marker,
                        verified=True,
                        confidence=best_score,
                        parent_chunk_id=parent.parent_id,
                        child_chunk_id=best_child.id,
                        source_id=best_child.source_id,
                        page=best_child.page_number,
                        bboxes=best_child.bboxes or [],
                        char_start=best_child.char_start,
                        char_end=best_child.char_end,
                        timestamp_start=best_child.timestamp_start,
                        timestamp_end=best_child.timestamp_end,
                        quote=best_child.text[:280],
                        source_type=parent.source_type,
                    )
                )
            else:
                results.append(
                    CitationVerificationResult(
                        marker=marker,
                        verified=False,
                        confidence=max(0.0, best_score),
                        parent_chunk_id=parent.parent_id,
                        child_chunk_id=best_child.id if best_child else None,
                        source_id=best_child.source_id if best_child else parent.source_id,
                        reason="Low support (confidence below threshold)",
                    )
                )

        return results
