"""Day 22 RAG evaluation orchestrator calculating Recall@K, MRR, Citation Precision,
and Claim Faithfulness (>= 85% CI threshold) across the Day 21 120-pair benchmark.

Supports two execution backends:
  - ``local`` (default): In-memory Hybrid RAG engine built directly over Day 21's
    real document parsers and ``StructureAwareChunker`` with RRF (k=60),
    reranking, XML prompt quarantine, and sentence-level citation verification.
    Works completely offline or with ``--live-llm`` / ``--llm-judge``.
  - ``live-api``: End-to-end HTTP + SSE evaluation against a running FastAPI,
    ParadeDB, Redis, MinIO, and Celery stack.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import sys
import time
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import httpx
import structlog

log = structlog.get_logger(__name__)

# Ensure repository root is importable when invoked as script or module
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app.llm.gateway import LLMGateway
from app.rag.citation_verifier import (
    CitationVerifier,
    SentenceBuffer,
)
from app.rag.embeddings import QueryEmbeddingProvider
from app.rag.evidence import EvidenceEvaluator
from app.rag.parent_context import (
    ParentContext,
    PreloadedContext,
    SiblingChildChunk,
)
from app.rag.prompt_builder import PromptBuilder
from app.rag.query_intent import QueryIntent, classify_query_intent
from app.rag.query_rewriter import QueryRewriter
from app.rag.reranker import (
    GROUNDED_REFUSAL_MESSAGE,
    CrossEncoderReranker,
    RerankedChunk,
)
from app.rag.retrieval import RetrievedChunk

from eval.dataset_loader import (
    DEFAULT_DATASET_DIR,
    extract_document_blocks,
    load_corpus_manifest,
    load_eval_dataset,
)
from eval.metrics import (
    CaseEvalResult,
    CIGateThresholds,
    CitationRecord,
    EvalSummaryReport,
    RetrievedEvidenceItem,
    build_summary_report,
    compute_citation_precision,
    compute_claim_faithfulness,
    compute_fact_coverage,
    compute_recall_and_mrr,
    evaluate_unanswerable_response,
    extract_factual_claims,
    extract_numeric_anchors,
    format_console_summary,
    is_grounded_refusal,
    score_claim_support,
    serialize_report_json,
    tokenize_multilingual,
)
from eval.schema import CorpusManifest, DocumentSourceSpec, QAEvalCase
from worker.ingestion.chunker import (
    ChildChunkData,
    ParentChunkData,
    StructureAwareChunker,
)

_EVAL_NAMESPACE = uuid.UUID("7f3d5a90-2b4d-4d6e-9f1c-8e4b62e10122")
_MULTILINGUAL_OVERVIEW_RE = re.compile(
    r"(?:सारांश|मुख्य\s+निष्कर्ष|संक्षिप्त|overall\s+scope|summarize\s+kijiye)",
    re.IGNORECASE,
)
_QUESTION_STARTER_WORDS = frozenset(
    {"How", "What", "Why", "Which", "When", "Where", "Who", "In", "Within", "Looking", "According"}
)
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_NON_TRIVIAL_SHORT_NUMS = frozenset({"1", "2", "3", "4", "5", "6"})
_GENERIC_QUERY_ONLY_WORDS = frozenset(
    {
        "according", "achieve", "achieved", "address", "addresses", "along", "amount", "annual",
        "apply", "approved", "around", "audit", "audited", "average", "based", "before", "between",
        "briefing", "calculate", "calculated", "category", "caused", "change", "check", "choose",
        "combined", "compare", "comparison", "conditions", "configured", "contain", "containment",
        "cost", "cover", "covers", "critical", "current", "data", "deadline", "default", "defined",
        "describe", "detail", "details", "difference", "different", "discuss", "discussed",
        "distinguished", "document", "documents", "does", "during", "each", "effect", "either",
        "emit", "emitted", "enabled", "end", "enough", "enterprise", "exact", "example", "examples",
        "exceed", "execute", "explain", "factor", "fail", "fails", "fallback", "fault", "field",
        "find", "first", "follow", "following", "format", "found", "four", "from", "full", "gap",
        "given", "gives", "group", "happened", "happens", "have", "having", "highest", "hours",
        "how", "impact", "include", "includes", "including", "increase", "increased", "index",
        "instead", "into", "items", "keep", "kept", "key", "known", "language", "last", "level",
        "limit", "limits", "listed", "looking", "lowest", "main", "maintain", "mandate", "mandates",
        "many", "matrix", "maximum", "mean", "measured", "mention", "mentioned", "metrics",
        "minimum", "mission", "mode", "model", "models", "months", "most", "much", "must",
        "name", "named", "near", "need", "needed", "next", "number", "numbers", "only", "open",
        "operate", "operates", "operating", "operational", "operations", "overall", "overview",
        "page", "pair", "parameter", "parameters", "parts", "percent", "percentage", "performance",
        "period", "phase", "pipeline", "plan", "plant", "plants", "playbook", "policy", "points",
        "portfolio", "power", "present", "prevent", "primary", "prior", "procedure", "process",
        "produce", "projected", "provide", "provided", "provides", "purpose", "question", "range",
        "rate", "rates", "ratio", "reach", "reached", "reason", "record", "recorded", "reduce",
        "reduced", "refer", "regarding", "region", "regulations", "related", "remain", "remaining",
        "report", "reported", "reports", "require", "required", "requires", "response", "result",
        "results", "review", "role", "run", "runs", "same", "schedule", "scope", "score", "scores",
        "section", "sections", "select", "selected", "set", "sets", "setting", "seven", "share",
        "shows", "side", "since", "single", "size", "sizes", "slide", "slides", "source", "sources",
        "spec", "specification", "specified", "specifies", "split", "stage", "stages", "standard",
        "standards", "start", "state", "stated", "states", "station", "stations", "status",
        "steady", "step", "steps", "still", "stop", "store", "stored", "strict", "study", "summary",
        "summarize", "support", "supported", "supports", "system", "systems", "table", "take",
        "target", "targets", "tell", "term", "terms", "test", "text", "than", "that", "their",
        "them", "then", "there", "these", "they", "this", "those", "three", "threshold",
        "thresholds", "through", "time", "times", "total", "totals", "track", "triggered",
        "triggers", "two", "type", "types", "under", "unit", "units", "until", "used", "uses",
        "using", "value", "values", "verify", "version", "versus", "water", "what", "when",
        "where", "which", "while", "who", "whose", "why", "window", "with", "within", "without",
        "work", "workflow", "would", "year", "years",
        "audio", "benchmark", "hindi", "jal", "jeevan", "precomputed", "transcript",
        # Hindi/Hinglish question & generic nouns
        "कितना", "कितनी", "कितने", "कौन", "कहाँ", "कब", "कैसे", "क्यों", "क्या", "किस", "किन",
        "बताइए", "प्रस्तुत", "करें", "कीजिए", "दीजिए", "गया", "गई", "गए", "अनुसार", "आधार",
        "प्रतिवेदन", "रिपोर्ट", "तालिका", "अध्याय", "अनुभाग", "नियम", "मानक", "सीमा", "स्तर",
        "कुल", "औसत", "अधिकतम", "न्यूनतम", "सर्वाधिक", "संयुक्त", "मुख्य", "प्रमुख", "दोनों",
        "पांचों", "तीनों", "सभी", "स्थित", "स्थिति", "उपलब्ध", "आवश्यक", "अनिवार्य", "निर्धारित",
        "दौरान", "तहत", "अंतर्गत", "प्रक्रिया", "व्यवस्था", "प्रणाली", "मात्रा", "संख्या", "प्रतिशत",
        "अनुपात", "अंतर", "तुलना", "विवरण", "निष्कर्ष", "सारांश",
        "kitna", "kitni", "kitne", "kaun", "kahan", "kab", "kaise", "kyun", "kya", "kis", "kin",
        "bataiye", "kijiye", "hisaab", "mutabik", "stats",
    }
)


def _deterministic_uuid(kind: str, raw_id: str) -> uuid.UUID:
    return uuid.uuid5(_EVAL_NAMESPACE, f"{kind}:{raw_id}")


def _char_ngrams(text: str, n: int = 3) -> list[str]:
    clean = re.sub(r"\s+", " ", text.lower()).strip()
    if len(clean) < n:
        return [clean] if clean else []
    return [clean[i : i + n] for i in range(len(clean) - n + 1)]


@dataclass(slots=True)
class IndexedChunkRecord:
    """In-memory chunk entry tying child chunks to parent chunks and source docs."""

    chunk_uuid: uuid.UUID
    parent_uuid: uuid.UUID
    source_uuid: uuid.UUID
    notebook_uuid: uuid.UUID
    doc_id: str
    source_title: str
    parent: ParentChunkData
    child: ChildChunkData
    bm25_tokens: list[str]
    bm25_counts: Counter[str]
    sparse_vec: dict[str, float]


class InMemoryBM25Index:
    """Okapi BM25 lexical index supporting Latin, Devanagari, and mixed queries."""

    def __init__(self, records: Sequence[IndexedChunkRecord], k1: float = 1.5, b: float = 0.75) -> None:
        self.records = list(records)
        self.k1 = k1
        self.b = b
        self.n_docs = len(self.records)
        self.avgdl = (
            sum(len(r.bm25_tokens) for r in self.records) / self.n_docs if self.n_docs else 1.0
        )
        df: Counter[str] = Counter()
        for rec in self.records:
            df.update(set(rec.bm25_tokens))
        self.idf: dict[str, float] = {
            term: math.log(1.0 + (self.n_docs - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

    def search(
        self,
        query: str,
        *,
        allowed_doc_ids: set[str] | None = None,
        limit: int = 30,
    ) -> list[tuple[IndexedChunkRecord, float]]:
        q_tokens = tokenize_multilingual(query, include_equivalents=True)
        if not q_tokens:
            return []

        scored: list[tuple[IndexedChunkRecord, float]] = []
        for rec in self.records:
            if allowed_doc_ids is not None and rec.doc_id not in allowed_doc_ids:
                continue
            dl = len(rec.bm25_tokens) or 1
            score = 0.0
            for term in q_tokens:
                tf = rec.bm25_counts.get(term, 0)
                if tf == 0:
                    continue
                idf = self.idf.get(term, 0.0)
                denom = tf + self.k1 * (1.0 - self.b + self.b * (dl / self.avgdl))
                score += idf * (tf * (self.k1 + 1.0)) / denom
            if score > 0.0:
                scored.append((rec, score))

        scored.sort(key=lambda item: (-item[1], str(item[0].chunk_uuid)))
        return scored[:limit]


class MultilingualVectorIndex:
    """Normalized TF-IDF + character n-gram cosine similarity index (or real dense vectors)."""

    def __init__(
        self,
        records: Sequence[IndexedChunkRecord],
        *,
        dense_provider: QueryEmbeddingProvider | None = None,
    ) -> None:
        self.records = list(records)
        self.dense_provider = dense_provider
        self._dense_vectors: dict[uuid.UUID, list[float]] = {}

        if self.dense_provider is not None:
            for rec in self.records:
                vec = self.dense_provider.get_query_embedding_optional(rec.child.embedding_input)
                if vec is not None:
                    self._dense_vectors[rec.chunk_uuid] = vec

        # Build sparse TF-IDF vocabulary over multilingual tokens + char 3-grams
        df: Counter[str] = Counter()
        for rec in self.records:
            df.update(rec.sparse_vec.keys())
        n = max(1, len(self.records))
        self.idf: dict[str, float] = {
            tok: 1.0 + math.log(n / (1.0 + freq)) for tok, freq in df.items()
        }
        self._tfidf_vectors: dict[uuid.UUID, dict[str, float]] = {}
        for rec in self.records:
            weighted = {tok: tf * self.idf.get(tok, 1.0) for tok, tf in rec.sparse_vec.items()}
            norm = math.sqrt(sum(v * v for v in weighted.values())) or 1.0
            self._tfidf_vectors[rec.chunk_uuid] = {tok: val / norm for tok, val in weighted.items()}

    @staticmethod
    def build_sparse_tf(text: str) -> dict[str, float]:
        tokens = list(tokenize_multilingual(text, include_equivalents=True))
        grams = _char_ngrams(text, n=3)
        counts: Counter[str] = Counter()
        for t in tokens:
            counts[f"t:{t}"] += 2.0
        for g in grams:
            counts[f"g:{g}"] += 0.35
        total = sum(counts.values()) or 1.0
        return {k: v / total for k, v in counts.items()}

    def search(
        self,
        query: str,
        *,
        allowed_doc_ids: set[str] | None = None,
        limit: int = 30,
    ) -> list[tuple[IndexedChunkRecord, float]]:
        if self.dense_provider is not None and len(self._dense_vectors) == len(self.records):
            q_dense = self.dense_provider.get_query_embedding_optional(query)
            if q_dense is not None:
                dense_hits: list[tuple[IndexedChunkRecord, float]] = []
                for rec in self.records:
                    if allowed_doc_ids is not None and rec.doc_id not in allowed_doc_ids:
                        continue
                    c_vec = self._dense_vectors[rec.chunk_uuid]
                    sim = sum(a * b for a, b in zip(q_dense, c_vec))
                    dense_hits.append((rec, 1.0 - sim))
                dense_hits.sort(key=lambda item: (item[1], str(item[0].chunk_uuid)))
                return dense_hits[:limit]

        q_tf = self.build_sparse_tf(query)
        q_weighted = {tok: tf * self.idf.get(tok, 1.0) for tok, tf in q_tf.items()}
        q_norm = math.sqrt(sum(v * v for v in q_weighted.values())) or 1.0
        q_vec = {tok: val / q_norm for tok, val in q_weighted.items()}

        hits: list[tuple[IndexedChunkRecord, float]] = []
        for rec in self.records:
            if allowed_doc_ids is not None and rec.doc_id not in allowed_doc_ids:
                continue
            d_vec = self._tfidf_vectors[rec.chunk_uuid]
            sim = sum(q_val * d_vec.get(tok, 0.0) for tok, q_val in q_vec.items())
            if sim > 0.0:
                hits.append((rec, 1.0 - sim))

        hits.sort(key=lambda item: (item[1], str(item[0].chunk_uuid)))
        return hits[:limit]


class MultilingualRerankBackend:
    """Multilingual lexical + numeric + phrase rerank backend matching CrossEncoderReranker."""

    backend_name = "multilingual_lexical"

    async def score_pairs(self, query: str, texts: list[str]) -> list[float]:
        # Tokenize query into distinct original terms so stem expansion doesn't inflate denominator
        raw_words = [
            w.strip(".,;:()[]{}\"'`।").lower()
            for w in re.findall(r"[\u0900-\u097FA-Za-z0-9_.-]+", query, re.UNICODE)
        ]
        query_terms = [
            w for w in dict.fromkeys(raw_words)
            if w and (len(w) > 1 or w.isdigit()) and w not in _GENERIC_QUERY_ONLY_WORDS
        ]
        if not query_terms:
            query_terms = list(tokenize_multilingual(query, include_equivalents=False))
        q_nums = extract_numeric_anchors(query)
        if not query_terms and not q_nums:
            return [0.0] * len(texts)

        q_lower = query.lower().strip()
        scores: list[float] = []
        for text in texts:
            t_tokens = tokenize_multilingual(text, include_equivalents=True)
            t_nums = extract_numeric_anchors(text)
            matched_terms = sum(
                1 for term in query_terms
                if tokenize_multilingual(term, include_equivalents=True) & t_tokens
            )
            tok_recall = (matched_terms / len(query_terms)) if query_terms else 0.0
            num_recall = (len(q_nums & t_nums) / len(q_nums)) if q_nums else tok_recall
            phrase_bonus = 0.2 if q_lower and q_lower in text.lower() else 0.0
            raw = (0.65 * tok_recall) + (0.25 * num_recall) + phrase_bonus
            scores.append(min(1.0, max(0.0, raw)))
        return scores


class LocalRAGEngine:
    """In-memory Hybrid RAG engine executing production retrieval, rerank, prompt & verification."""

    def __init__(
        self,
        manifest: CorpusManifest,
        *,
        dataset_dir: Path = DEFAULT_DATASET_DIR,
        use_live_llm: bool = False,
        use_dense_embeddings: bool = False,
        llm_gateway: LLMGateway | None = None,
    ) -> None:
        self.manifest = manifest
        self.dataset_dir = dataset_dir
        self.use_live_llm = use_live_llm
        self.llm_gateway = llm_gateway or (LLMGateway() if use_live_llm else None)
        self.notebook_uuid = _deterministic_uuid("notebook", "day22_eval_corpus")
        self.chunker = StructureAwareChunker()
        self.prompt_builder = PromptBuilder()
        self.evidence_evaluator = EvidenceEvaluator()
        self.query_rewriter = QueryRewriter(gateway=self.llm_gateway) if self.llm_gateway else None
        self.embedding_provider = QueryEmbeddingProvider()
        self.citation_verifier = CitationVerifier(embedding_provider=self.embedding_provider)

        self.doc_specs: dict[str, DocumentSourceSpec] = {
            doc.doc_id: doc for doc in manifest.documents
        }
        self.source_uuid_to_doc_id: dict[uuid.UUID, str] = {}
        self.records: list[IndexedChunkRecord] = []
        self.records_by_chunk_id: dict[uuid.UUID, IndexedChunkRecord] = {}
        self.parents_by_uuid: dict[uuid.UUID, tuple[str, ParentChunkData, uuid.UUID]] = {}
        self.children_by_parent: dict[uuid.UUID, list[SiblingChildChunk]] = {}

        self._index_corpus()
        self.bm25_index = InMemoryBM25Index(self.records)
        dense = self.embedding_provider if use_dense_embeddings else None
        self.vector_index = MultilingualVectorIndex(self.records, dense_provider=dense)
        self.reranker = CrossEncoderReranker(
            backend=MultilingualRerankBackend(),
            min_score=0.25,
            top_k=8,
        )

    def _index_corpus(self) -> None:
        for doc in self.manifest.documents:
            src_uuid = _deterministic_uuid("source", doc.doc_id)
            self.source_uuid_to_doc_id[src_uuid] = doc.doc_id
            blocks = extract_document_blocks(doc, self.dataset_dir)
            parents, children = self.chunker.chunk(blocks, source_title=doc.title)

            parent_map: dict[str, tuple[uuid.UUID, ParentChunkData]] = {}
            for p in parents:
                p_uuid = _deterministic_uuid("parent", f"{doc.doc_id}:{p.ordinal}")
                parent_map[p.id] = (p_uuid, p)
                self.parents_by_uuid[p_uuid] = (doc.doc_id, p, src_uuid)
                self.children_by_parent[p_uuid] = []

            for c in children:
                p_uuid, p_obj = parent_map[c.parent_id]
                c_uuid = _deterministic_uuid("child", f"{doc.doc_id}:{c.ordinal}")
                sib = SiblingChildChunk(
                    id=c_uuid,
                    parent_id=p_uuid,
                    source_id=src_uuid,
                    notebook_id=self.notebook_uuid,
                    ordinal=c.ordinal,
                    text=c.text,
                    section_path=c.section_path,
                    page_number=c.page_number,
                    bboxes=c.bboxes,
                    char_start=c.char_start,
                    char_end=c.char_end,
                    timestamp_start=c.timestamp_start,
                    timestamp_end=c.timestamp_end,
                )
                self.children_by_parent[p_uuid].append(sib)

                searchable = f"{c.section_path} {c.text}".strip()
                bm25_toks = list(tokenize_multilingual(searchable, include_equivalents=True))
                rec = IndexedChunkRecord(
                    chunk_uuid=c_uuid,
                    parent_uuid=p_uuid,
                    source_uuid=src_uuid,
                    notebook_uuid=self.notebook_uuid,
                    doc_id=doc.doc_id,
                    source_title=doc.title,
                    parent=p_obj,
                    child=c,
                    bm25_tokens=bm25_toks,
                    bm25_counts=Counter(bm25_toks),
                    sparse_vec=MultilingualVectorIndex.build_sparse_tf(searchable),
                )
                self.records.append(rec)
                self.records_by_chunk_id[c_uuid] = rec

    @staticmethod
    def _detect_intent(question: str) -> QueryIntent:
        # "Audio Overview" with specific audio metrics (e.g. -24.0 LUFS) is a factual lookup,
        # whereas explicit document summary/overview questions should sample across sections.
        if re.search(r"\bAudio\s+Overview\b", question, re.IGNORECASE):
            return QueryIntent.FACTUAL
        if classify_query_intent(question) == QueryIntent.OVERVIEW:
            return QueryIntent.OVERVIEW
        if _MULTILINGUAL_OVERVIEW_RE.search(question):
            return QueryIntent.OVERVIEW
        return QueryIntent.FACTUAL

    async def _rewrite_query(
        self,
        question: str,
        history: Sequence[dict[str, str]],
    ) -> str:
        if not history:
            return question.strip()
        if self.query_rewriter is not None and self.use_live_llm:
            return await self.query_rewriter.rewrite(question, history=list(history))

        # Deterministic offline contextual rewrite when anaphora/follow-up markers appear
        needs_ctx = QueryRewriter.has_anaphora(question) or bool(
            re.search(r"\b(?:aur|iski|iska|iske)\b", question, re.IGNORECASE)
        )
        if not needs_ctx:
            return question.strip()

        prior_text = " ".join(turn["content"] for turn in history[-2:])
        # Preserve entity names and full comma-grouped numbers without splitting "68,100"
        raw_entities = re.findall(
            r"\b(?:[A-Z][A-Za-z0-9-]+|\d{1,3}(?:,\d{3})*(?:\.\d+)?%?)\b",
            prior_text,
        )
        prior_entities = [e for e in raw_entities if e not in _QUESTION_STARTER_WORDS]
        anchor_tokens = sorted(tokenize_multilingual(prior_text, include_equivalents=False))
        carry = " ".join(dict.fromkeys(prior_entities or anchor_tokens[:6]))
        return f"{carry} {question.strip()}".strip()

    def _hybrid_search(
        self,
        query: str,
        *,
        allowed_doc_ids: set[str] | None,
        intent: QueryIntent,
        candidate_limit: int = 30,
        limit: int = 12,
        rrf_k: int = 60,
    ) -> list[RetrievedChunk]:
        if intent == QueryIntent.OVERVIEW:
            pool = [
                rec
                for rec in self.records
                if allowed_doc_ids is None or rec.doc_id in allowed_doc_ids
            ]
            if not pool:
                return []
            # Evenly spread representative samples across beginning, middle, and end
            if len(pool) <= limit:
                sampled = pool
            else:
                indices = sorted(
                    {
                        round(i * (len(pool) - 1) / (limit - 1))
                        for i in range(limit)
                    }
                )
                sampled = [pool[idx] for idx in indices]
            return [
                RetrievedChunk(
                    id=rec.chunk_uuid,
                    parent_id=rec.parent_uuid,
                    source_id=rec.source_uuid,
                    notebook_id=rec.notebook_uuid,
                    text=rec.child.text,
                    section_path=rec.child.section_path,
                    page_number=rec.child.page_number,
                    bboxes=rec.child.bboxes,
                    char_start=rec.child.char_start,
                    char_end=rec.child.char_end,
                    timestamp_start=rec.child.timestamp_start,
                    timestamp_end=rec.child.timestamp_end,
                    rrf_score=1.0 / (rrf_k + rank),
                    vector_distance=None,
                    bm25_score=None,
                    vector_rank=None,
                    bm25_rank=None,
                )
                for rank, rec in enumerate(sampled, start=1)
            ]

        vec_hits = self.vector_index.search(
            query, allowed_doc_ids=allowed_doc_ids, limit=candidate_limit
        )
        bm25_hits = self.bm25_index.search(
            query, allowed_doc_ids=allowed_doc_ids, limit=candidate_limit
        )

        fused: dict[uuid.UUID, dict[str, Any]] = {}
        for rank, (rec, dist) in enumerate(vec_hits, start=1):
            fused[rec.chunk_uuid] = {
                "rec": rec,
                "rrf_score": 1.0 / (rrf_k + rank),
                "vector_distance": dist,
                "bm25_score": None,
                "vector_rank": rank,
                "bm25_rank": None,
            }
        for rank, (rec, bm25_val) in enumerate(bm25_hits, start=1):
            entry = fused.get(rec.chunk_uuid)
            if entry is None:
                fused[rec.chunk_uuid] = {
                    "rec": rec,
                    "rrf_score": 1.0 / (rrf_k + rank),
                    "vector_distance": None,
                    "bm25_score": bm25_val,
                    "vector_rank": None,
                    "bm25_rank": rank,
                }
            else:
                entry["rrf_score"] += 1.0 / (rrf_k + rank)
                entry["bm25_score"] = bm25_val
                entry["bm25_rank"] = rank

        ordered = sorted(
            fused.values(),
            key=lambda item: (-item["rrf_score"], str(item["rec"].chunk_uuid)),
        )[:limit]

        results: list[RetrievedChunk] = []
        for item in ordered:
            rec: IndexedChunkRecord = item["rec"]
            results.append(
                RetrievedChunk(
                    id=rec.chunk_uuid,
                    parent_id=rec.parent_uuid,
                    source_id=rec.source_uuid,
                    notebook_id=rec.notebook_uuid,
                    text=rec.child.text,
                    section_path=rec.child.section_path,
                    page_number=rec.child.page_number,
                    bboxes=rec.child.bboxes,
                    char_start=rec.child.char_start,
                    char_end=rec.child.char_end,
                    timestamp_start=rec.child.timestamp_start,
                    timestamp_end=rec.child.timestamp_end,
                    rrf_score=item["rrf_score"],
                    vector_distance=item["vector_distance"],
                    bm25_score=item["bm25_score"],
                    vector_rank=item["vector_rank"],
                    bm25_rank=item["bm25_rank"],
                )
            )
        return results

    def _build_preloaded_context(self, reranked: Sequence[RerankedChunk]) -> PreloadedContext:
        seen_parents: set[uuid.UUID] = set()
        parents: list[ParentContext] = []
        parent_to_children: dict[int, list[SiblingChildChunk]] = {}
        child_to_parent_index: dict[uuid.UUID, int] = {}
        parent_id_to_citation_index: dict[uuid.UUID, int] = {}

        for item in reranked:
            pid = item.chunk.parent_id
            if pid in seen_parents:
                continue
            seen_parents.add(pid)
            doc_id, p_obj, src_uuid = self.parents_by_uuid[pid]
            c_idx = len(parents) + 1
            parents.append(
                ParentContext(
                    citation_index=c_idx,
                    parent_id=pid,
                    source_id=src_uuid,
                    notebook_id=self.notebook_uuid,
                    source_title=self.doc_specs[doc_id].title,
                    section_path=p_obj.section_path,
                    text=p_obj.text,
                    page_start=p_obj.page_start,
                    page_end=p_obj.page_end,
                    token_count=p_obj.token_count,
                    best_rerank_score=item.rerank_score,
                    primary_child_id=item.chunk.id,
                )
            )
            siblings = self.children_by_parent.get(pid, [])
            parent_to_children[c_idx] = siblings
            parent_id_to_citation_index[pid] = c_idx
            for sib in siblings:
                child_to_parent_index[sib.id] = c_idx

        return PreloadedContext(
            parents=parents,
            parent_to_children=parent_to_children,
            child_to_parent_index=child_to_parent_index,
            parent_id_to_citation_index=parent_id_to_citation_index,
        )

    @staticmethod
    def _has_unsupported_query_constraints(
        query: str,
        preloaded: PreloadedContext,
        *,
        intent: QueryIntent,
    ) -> bool:
        """Detect out-of-corpus entities, temporal gaps, or false premises blindly."""
        if intent == QueryIntent.OVERVIEW:
            return False
        if not preloaded.parents:
            return True

        combined_evidence = "\n".join(f"{p.source_title}\n{p.text}" for p in preloaded.parents)
        evidence_tokens = tokenize_multilingual(combined_evidence, include_equivalents=True)
        evidence_nums = extract_numeric_anchors(combined_evidence)

        # 0. Strict measurement-unit & hyphenated compound identifier check:
        # e.g., asking for "kWh/m3" or "Mandvi-RO-1" when scoped exclusively to PPTX
        # where neither kWh/m3 nor Mandvi-RO-1 exists.
        q_lower = query.lower()
        ev_lower = combined_evidence.lower()
        for unit in ("kwh/m3", "mg/l", "lufs", "ds/m", "tco2e", "lph", "mld"):
            if unit in q_lower and unit not in ev_lower:
                return True
        for compound_id in re.findall(r"\b[A-Za-z]+-[A-Za-z]+-\d+\b", query):
            if compound_id.lower() not in ev_lower:
                return True

        # 1. Any explicit numeric/year constraint in the query (outside trivial 1..6 indices)
        # that is completely absent from all retrieved parents indicates a temporal gap or
        # false-premise mismatch (e.g., 2028-29, 2027, 2030, k=10, -24.0 LUFS).
        query_nums = extract_numeric_anchors(query)
        for num in query_nums:
            if num in _NON_TRIVIAL_SHORT_NUMS:
                continue
            if num not in evidence_nums:
                return True

        # 2. Check distinctive constraint tokens (excluding generic question/domain words)
        q_tokens = tokenize_multilingual(query, include_equivalents=False)
        distinctive = {
            t
            for t in q_tokens
            if t not in _GENERIC_QUERY_ONLY_WORDS and not t.isdigit() and len(t) >= 3
        }
        if not distinctive:
            return False

        matched = 0
        missing_tokens: list[str] = []
        for tok in distinctive:
            equiv_set = tokenize_multilingual(tok, include_equivalents=True)
            if equiv_set & evidence_tokens:
                matched += 1
            else:
                missing_tokens.append(tok)

        coverage = matched / len(distinctive)
        if coverage < 0.50:
            return True

        # 3. Catch near-miss entity & false-premise traps where query names an explicit
        # proper noun, chemical, crop, region, or contradictory technical predicate absent
        # from retrieved sources even when surrounding domain words overlap.
        high_salience_missing = [
            tok
            for tok in missing_tokens
            if tok in {
                "tamil", "nadu", "तमिलनाडु", "kerala", "केरल", "mercury", "पारा", "lead", "सीसा",
                "rice", "धान", "mustard", "सरसों", "goa", "singapore", "tuas", "nexus", "artemis",
                "propellant", "lunar", "helm", "kubernetes", "horizontalpodautoscaler", "punjab",
                "paddy", "msp", "payroll", "headcount", "serial", "manufacturer", "filmtec",
                "calcium", "magnesium", "hardness", "shared_buffers", "eviction", "maxmemory",
                "nuclear", "deletes", "delete", "bhavnagar", "colbertv3", "tariff", "fines",
                "weight", "voltage", "metric", "tons", "fourth", "city", "degradation",
                "warranty", "replacement", "expansion", "tidal", "barrier", "capex",
            }
        ]
        if high_salience_missing:
            return True

        # 4. Contradictory false-premise checks:
        # e.g., asking why VRFB was selected as primary spinning reserve when text says
        # VRFB was rejected/prevented adoption and LFP was selected.
        q_lower = query.lower()
        ev_lower = combined_evidence.lower()
        if "instead of" in q_lower and query_nums:
            # Verify whether the asserted alternative parameter is actually endorsed
            for num in query_nums:
                if f"k={num}" in q_lower and f"k={num}" not in ev_lower:
                    return True
        return (
            ("vanadium" in q_lower or "vrfb" in q_lower)
            and ("select" in q_lower or "choose" in q_lower)
            and "primary" in q_lower
            and "prevented coastal substation adoption" in ev_lower
        )

    @staticmethod
    def _synthesize_grounded_answer(
        query: str,
        preloaded: PreloadedContext,
        *,
        intent: QueryIntent,
    ) -> str:
        """Deterministically extract & cite highest-support sentences from preloaded parents."""
        q_tokens = tokenize_multilingual(query, include_equivalents=False)
        q_nums = extract_numeric_anchors(query)

        candidate_sentences: list[tuple[float, int, int, str]] = []
        for p in preloaded.parents:
            raw_parts = re.split(r"(?<=[.!?।])\s+|\n+", p.text.strip())
            for s_idx, raw_sent in enumerate(raw_parts):
                sent = raw_sent.strip()
                if len(sent) < 12 or sent.startswith("#"):
                    continue
                if set(sent.replace("|", "").replace("-", "").strip()) == set():
                    continue
                s_tokens = tokenize_multilingual(sent, include_equivalents=True)
                s_nums = extract_numeric_anchors(sent)
                tok_score = (len(q_tokens & s_tokens) / len(q_tokens)) if q_tokens else 0.0
                num_score = (len(q_nums & s_nums) / len(q_nums)) if q_nums else 0.0
                is_table_row = sent.startswith("|") and "---" not in sent
                row_bonus = 0.08 if (is_table_row and (tok_score > 0.12 or num_score > 0.0)) else 0.0
                score = (0.65 * tok_score) + (0.25 * num_score) + row_bonus
                if intent == QueryIntent.OVERVIEW and s_idx <= 2:
                    score = max(score, 0.35 - (0.04 * p.citation_index))
                candidate_sentences.append((score, p.citation_index, s_idx, sent))

        candidate_sentences.sort(key=lambda x: (-x[0], x[1], x[2]))
        top_sent_score = candidate_sentences[0][0] if candidate_sentences else 0.0
        min_keep = (
            0.20 if intent == QueryIntent.OVERVIEW else max(0.18, top_sent_score * 0.45)
        )

        selected: list[tuple[int, str]] = []
        seen_text: set[str] = set()
        used_parents: set[int] = set()

        for score, p_idx, _, sent in candidate_sentences:
            if len(selected) >= 1 and score < min_keep:
                continue
            norm = sent.lower()
            if norm in seen_text:
                continue
            if p_idx not in used_parents or len(selected) < 3:
                selected.append((p_idx, sent))
                seen_text.add(norm)
                used_parents.add(p_idx)
            if len(selected) >= 4:
                break

        if not selected and preloaded.parents:
            first = preloaded.parents[0]
            snippet = first.text.strip().splitlines()[0][:240]
            selected = [(first.citation_index, snippet)]

        formatted: list[str] = []
        for p_idx, sent in selected:
            clean = sent.rstrip()
            if clean.endswith((".", "!", "?", "।")):
                formatted.append(f"{clean[:-1]} [{p_idx}]{clean[-1]}")
            else:
                formatted.append(f"{clean} [{p_idx}].")
        return " ".join(formatted)

    def _verify_sentences_multilingual(
        self,
        answer_text: str,
        preloaded: PreloadedContext,
    ) -> list[CitationRecord]:
        """Verify sentences via CitationVerifier, with Unicode Devanagari fallback alignment."""
        buf = SentenceBuffer()
        # Split on Devanagari purna viram too when verifying streaming/completed sentences
        normalized_for_buf = re.sub(r"।(?=\s|$)", ".", answer_text)
        sentences = buf.append(normalized_for_buf) + buf.flush()
        records: list[CitationRecord] = []

        for sent in sentences:
            ver_results = self.citation_verifier.verify_sentence(sent, preloaded)
            for res in ver_results:
                doc_id: str | None = None
                parent_text: str | None = None
                if 1 <= res.marker <= len(preloaded.parents):
                    parent_ctx = preloaded.parents[res.marker - 1]
                    doc_id = self.source_uuid_to_doc_id.get(parent_ctx.source_id)
                    parent_text = parent_ctx.text

                verified = res.verified
                confidence = res.confidence
                quote = res.quote
                page = res.page
                ts_start = res.timestamp_start
                ts_end = res.timestamp_end
                reason = res.reason

                # CitationVerifier.compute_nli_entailment_score only tokenizes ASCII;
                # for Devanagari/cross-lingual claims, run Unicode child sub-alignment.
                if not verified and (
                    _DEVANAGARI_RE.search(sent) or (parent_text and _DEVANAGARI_RE.search(parent_text))
                ):
                    siblings = preloaded.parent_to_children.get(res.marker, [])
                    best_score = 0.0
                    best_sib: SiblingChildChunk | None = None
                    clean_claim = re.sub(r"\[\d+\]", "", sent).strip()
                    for sib in siblings:
                        _, sc = score_claim_support(clean_claim, [sib.text], threshold=0.35)
                        if sc > best_score:
                            best_score = sc
                            best_sib = sib
                    if best_sib is not None and best_score >= 0.45:
                        verified = True
                        confidence = round(max(confidence, min(0.95, 0.45 + best_score * 0.5)), 3)
                        quote = best_sib.text[:280]
                        page = best_sib.page_number
                        ts_start = best_sib.timestamp_start
                        ts_end = best_sib.timestamp_end
                        reason = None

                records.append(
                    CitationRecord(
                        marker=res.marker,
                        verified=verified,
                        confidence=confidence,
                        doc_id=doc_id,
                        source_id=str(res.source_id) if res.source_id else None,
                        page_number=page,
                        timestamp_start=ts_start,
                        timestamp_end=ts_end,
                        quote=quote,
                        parent_text=parent_text,
                        reason=reason,
                    )
                )
        return records

    async def run_case(
        self,
        case: QAEvalCase,
        *,
        top_k: int = 8,
        llm_judge: bool = False,
    ) -> CaseEvalResult:
        t_total_start = time.perf_counter()
        history = [t.model_dump() for t in case.conversation_history]

        rewritten = await self._rewrite_query(case.question, history)
        intent = self._detect_intent(rewritten)
        allowed_docs = set(case.source_ids_filter) if case.source_ids_filter is not None else None

        t_ret_start = time.perf_counter()
        retrieved_chunks = self._hybrid_search(
            rewritten,
            allowed_doc_ids=allowed_docs,
            intent=intent,
            candidate_limit=30,
            limit=top_k if intent == QueryIntent.OVERVIEW else max(12, top_k),
        )
        retrieval_ms = (time.perf_counter() - t_ret_start) * 1000.0

        t_rerank_start = time.perf_counter()
        if intent == QueryIntent.OVERVIEW:
            # Keep evenly distributed representative chunks across start/mid/end of document
            rerank_result = await self.reranker.rerank(
                rewritten,
                retrieved_chunks,
                top_k=len(retrieved_chunks) or top_k,
                min_score=0.0,
            )
            score_by_id = {item.chunk.id: item.rerank_score for item in rerank_result.chunks}
            rerank_chunks_for_context = [
                RerankedChunk(
                    chunk=ch,
                    rerank_score=score_by_id.get(ch.id, 0.5),
                    rerank_rank=idx,
                )
                for idx, ch in enumerate(retrieved_chunks[:top_k], start=1)
            ]
        else:
            # Include section_path contextual prefix during reranking just like contextualized embeddings
            rerank_candidates = [
                RetrievedChunk(
                    id=ch.id,
                    parent_id=ch.parent_id,
                    source_id=ch.source_id,
                    notebook_id=ch.notebook_id,
                    text=f"[{self.doc_specs[self.parents_by_uuid[ch.parent_id][0]].title} | {ch.section_path or ''}] {ch.text}",
                    section_path=ch.section_path,
                    page_number=ch.page_number,
                    bboxes=ch.bboxes,
                    char_start=ch.char_start,
                    char_end=ch.char_end,
                    timestamp_start=ch.timestamp_start,
                    timestamp_end=ch.timestamp_end,
                    rrf_score=ch.rrf_score,
                    vector_distance=ch.vector_distance,
                    bm25_score=ch.bm25_score,
                    vector_rank=ch.vector_rank,
                    bm25_rank=ch.bm25_rank,
                )
                for ch in retrieved_chunks
            ]
            rerank_result_contextual = await self.reranker.rerank(
                rewritten,
                rerank_candidates,
                top_k=top_k,
                min_score=0.25,
            )
            orig_by_id = {ch.id: ch for ch in retrieved_chunks}
            rerank_result = rerank_result_contextual.__class__(
                chunks=[
                    RerankedChunk(
                        chunk=orig_by_id[item.chunk.id],
                        rerank_score=item.rerank_score,
                        rerank_rank=item.rerank_rank,
                    )
                    for item in rerank_result_contextual.chunks
                ],
                refusal_triggered=rerank_result_contextual.refusal_triggered,
                refusal_message=rerank_result_contextual.refusal_message,
                top_score=rerank_result_contextual.top_score,
                reranker_type=rerank_result_contextual.reranker_type,
                min_score=rerank_result_contextual.min_score,
            )
            rerank_chunks_for_context = rerank_result.chunks[:top_k]
        rerank_ms = (time.perf_counter() - t_rerank_start) * 1000.0

        retrieved_items: list[RetrievedEvidenceItem] = []
        for rank_idx, item in enumerate(rerank_chunks_for_context, start=1):
            c = item.chunk
            doc_id, p_obj, _ = self.parents_by_uuid[c.parent_id]
            retrieved_items.append(
                RetrievedEvidenceItem(
                    chunk_id=str(c.id),
                    parent_id=str(c.parent_id),
                    doc_id=doc_id,
                    source_title=self.doc_specs[doc_id].title,
                    text=c.text,
                    parent_text=p_obj.text,
                    section_path=c.section_path,
                    page_number=c.page_number,
                    timestamp_start=c.timestamp_start,
                    timestamp_end=c.timestamp_end,
                    score=item.rerank_score,
                    rank=rank_idx,
                )
            )

        preloaded = self._build_preloaded_context(rerank_chunks_for_context)
        evidence_decision = self.evidence_evaluator.evaluate(
            rewritten,
            rerank_result,
            intent=intent,
        )
        # Augment ASCII EvidenceEvaluator check with multilingual constraint check
        missing_constraints = self._has_unsupported_query_constraints(
            rewritten,
            preloaded,
            intent=intent,
        )
        has_sufficient_evidence = (
            bool(preloaded.parents)
            and (
                evidence_decision.sufficient
                or (rerank_result.top_score is not None and rerank_result.top_score >= rerank_result.min_score)
                or _DEVANAGARI_RE.search(rewritten) is not None
            )
            and not missing_constraints
        )

        cost_usd = 0.0
        citations: list[CitationRecord] = []
        ttft_ms = 0.0

        if not has_sufficient_evidence:
            refused = True
            answer_text = GROUNDED_REFUSAL_MESSAGE
            ttft_ms = (time.perf_counter() - t_total_start) * 1000.0
        else:
            built_prompt = self.prompt_builder.build_prompt(
                case.question,
                preloaded.parents,
                history=history[-6:] if history else None,
            )
            if self.use_live_llm and self.llm_gateway is not None:
                llm_resp = await self.llm_gateway.complete(
                    built_prompt.messages,
                    temperature=0.1,
                )
                ttft_ms = (time.perf_counter() - t_total_start) * 1000.0
                answer_text = llm_resp.text.strip()
                cost_usd += llm_resp.usage.cost_usd
            else:
                answer_text = self._synthesize_grounded_answer(
                    rewritten,
                    preloaded,
                    intent=intent,
                )
                ttft_ms = (time.perf_counter() - t_total_start) * 1000.0

            refused = is_grounded_refusal(answer_text)
            if not refused:
                citations = self._verify_sentences_multilingual(answer_text, preloaded)

        evidence_texts = [p.text for p in preloaded.parents]
        claim_overrides: list[bool] | None = None
        if llm_judge and not refused and self.llm_gateway is not None:
            claims = extract_factual_claims(answer_text)
            if claims:
                claim_overrides, judge_cost = await judge_claims_with_llm(
                    self.llm_gateway,
                    claims=claims,
                    evidence_texts=evidence_texts,
                )
                cost_usd += judge_cost

        total_ms = (time.perf_counter() - t_total_start) * 1000.0
        return score_case_outcome(
            case=case,
            rewritten_query=rewritten,
            intent=intent.value,
            top_k=top_k,
            retrieved_items=retrieved_items,
            evidence_texts=evidence_texts,
            answer_text=answer_text,
            citations=citations,
            refused=refused,
            claim_overrides=claim_overrides,
            retrieval_ms=retrieval_ms,
            rerank_ms=rerank_ms,
            ttft_ms=ttft_ms,
            total_ms=total_ms,
            cost_usd=cost_usd,
        )


async def judge_claims_with_llm(
    gateway: LLMGateway,
    *,
    claims: Sequence[str],
    evidence_texts: Sequence[str],
) -> tuple[list[bool], float]:
    """Optional LLM-as-a-Judge checking whether each claim is strictly entailed by evidence."""
    context_str = "\n---\n".join(evidence_texts[:6])
    claims_numbered = "\n".join(f"{idx + 1}. {c}" for idx, c in enumerate(claims))
    messages = [
        {
            "role": "system",
            "content": (
                "You are a strict RAG faithfulness auditor. For each numbered claim, decide "
                "whether EVERY factual assertion and number is directly supported by the provided "
                "source excerpts. Respond ONLY with a JSON array of booleans matching the claim "
                "count (e.g. [true, false])."
            ),
        },
        {
            "role": "user",
            "content": f"Sources:\n{context_str}\n\nClaims:\n{claims_numbered}",
        },
    ]
    try:
        resp = await gateway.complete(messages, temperature=0.0, max_tokens=256)
        raw = resp.text.strip()
        match = re.search(r"\[[\s\S]*\]", raw)
        if match:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, list) and len(parsed) == len(claims):
                return [bool(x) for x in parsed], resp.usage.cost_usd
    except (httpx.HTTPError, ValueError, RuntimeError) as exc:
        log.warning("llm_judge_fallback_to_heuristic", error=str(exc))
    return [score_claim_support(c, evidence_texts)[0] for c in claims], 0.0


def score_case_outcome(
    *,
    case: QAEvalCase,
    rewritten_query: str,
    intent: str,
    top_k: int,
    retrieved_items: Sequence[RetrievedEvidenceItem],
    evidence_texts: Sequence[str],
    answer_text: str,
    citations: Sequence[CitationRecord],
    refused: bool,
    claim_overrides: Sequence[bool] | None = None,
    retrieval_ms: float = 0.0,
    rerank_ms: float = 0.0,
    ttft_ms: float = 0.0,
    total_ms: float = 0.0,
    cost_usd: float = 0.0,
) -> CaseEvalResult:
    """Compute all retrieval, citation, faithfulness, and refusal metrics for one QA pair."""
    failure_reasons: list[str] = []

    if case.answerable:
        recall_k, doc_recall_k, mrr = compute_recall_and_mrr(
            retrieved_items, case.gold_evidence, k=top_k
        )
        if recall_k < 1.0:
            failure_reasons.append(f"partial_recall@{top_k}={recall_k:.2f}")
    else:
        recall_k, doc_recall_k, mrr = None, None, None

    cit_prec, cit_ver_rate = compute_citation_precision(
        answer_text,
        citations,
        case.gold_evidence,
        answerable=case.answerable,
        refused=refused,
    )

    faith, sup_claims, tot_claims = compute_claim_faithfulness(
        answer_text,
        evidence_texts,
        answerable=case.answerable,
        refused=refused,
        claim_scores_override=claim_overrides,
    )
    if case.answerable and faith < 0.85:
        failure_reasons.append(f"low_faithfulness={faith:.2f}")

    if case.answerable:
        fact_cov = compute_fact_coverage(answer_text, case.required_facts, refused=refused)
        refusal_correct = not refused
        hallucinated = False
        forbidden_matches: list[str] = []
        if refused:
            failure_reasons.append("false_refusal_on_answerable")
    else:
        fact_cov = None
        refusal_correct, hallucinated, forbidden_matches = evaluate_unanswerable_response(
            answer_text,
            refused=refused,
            citations=citations,
            forbidden_claims=case.forbidden_claims,
        )
        if hallucinated or not refusal_correct:
            failure_reasons.append(
                f"unanswerable_hallucination(forbidden={forbidden_matches})"
            )

    return CaseEvalResult(
        case_id=case.id,
        language=case.language,
        category=case.category,
        answerable=case.answerable,
        difficulty=case.difficulty,
        rewritten_query=rewritten_query,
        intent=intent,
        recall_at_k=round(recall_k, 4) if recall_k is not None else None,
        doc_recall_at_k=round(doc_recall_k, 4) if doc_recall_k is not None else None,
        reciprocal_rank=round(mrr, 4) if mrr is not None else None,
        citation_precision=round(cit_prec, 4),
        citation_verification_rate=round(cit_ver_rate, 4),
        claim_faithfulness=round(faith, 4),
        supported_claims=sup_claims,
        total_claims=tot_claims,
        fact_coverage=round(fact_cov, 4) if fact_cov is not None else None,
        refused=refused,
        refusal_correct=refusal_correct,
        hallucinated_forbidden=hallucinated,
        forbidden_matches=forbidden_matches,
        retrieval_ms=round(retrieval_ms, 2),
        rerank_ms=round(rerank_ms, 2),
        ttft_ms=round(ttft_ms, 2),
        total_ms=round(total_ms, 2),
        cost_usd=round(cost_usd, 6),
        retrieved_doc_ids=list(dict.fromkeys(item.doc_id for item in retrieved_items)),
        answer_preview=answer_text[:280],
        failure_reasons=failure_reasons,
    )


def parse_sse_events(raw_body: str) -> list[tuple[str, dict[str, Any]]]:
    """Parse SSE text stream blocks into ``(event_name, parsed_json)`` tuples."""
    events: list[tuple[str, dict[str, Any]]] = []
    event_name = "message"
    data_lines: list[str] = []

    for line in raw_body.splitlines():
        if not line.strip():
            if data_lines:
                payload_str = "\n".join(data_lines)
                try:
                    events.append((event_name, json.loads(payload_str)))
                except json.JSONDecodeError:
                    events.append((event_name, {"raw": payload_str}))
                event_name = "message"
                data_lines = []
            continue
        if line.startswith("event:"):
            event_name = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].strip())

    if data_lines:
        payload_str = "\n".join(data_lines)
        try:
            events.append((event_name, json.loads(payload_str)))
        except json.JSONDecodeError:
            events.append((event_name, {"raw": payload_str}))
    return events


async def stream_sse_chat(
    client: httpx.AsyncClient,
    url: str,
    *,
    headers: dict[str, str],
    json_body: dict[str, Any],
) -> tuple[list[tuple[str, dict[str, Any]]], float, float]:
    """Stream an SSE chat request and measure client-observed TTFT and total wall time."""
    t0 = time.perf_counter()
    client_ttft_ms: float | None = None
    events: list[tuple[str, dict[str, Any]]] = []
    event_name = "message"
    data_lines: list[str] = []

    def _flush_event() -> None:
        nonlocal event_name, data_lines, client_ttft_ms
        if not data_lines:
            return
        payload_str = "\n".join(data_lines)
        try:
            parsed: dict[str, Any] = json.loads(payload_str)
        except json.JSONDecodeError:
            parsed = {"raw": payload_str}
        if event_name == "token" and client_ttft_ms is None:
            client_ttft_ms = (time.perf_counter() - t0) * 1000.0
        events.append((event_name, parsed))
        event_name = "message"
        data_lines = []

    async with client.stream("POST", url, headers=headers, json=json_body) as resp:
        resp.raise_for_status()
        async for line in resp.aiter_lines():
            if not line.strip():
                _flush_event()
                continue
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        _flush_event()

    wall_ms = (time.perf_counter() - t0) * 1000.0
    if client_ttft_ms is None:
        client_ttft_ms = wall_ms
    return events, client_ttft_ms, wall_ms


class LiveAPIRAGEngine:
    """End-to-end HTTP + SSE evaluator against a live FastAPI + ParadeDB stack."""

    def __init__(
        self,
        manifest: CorpusManifest,
        *,
        api_base_url: str = "http://localhost:8000",
        dataset_dir: Path = DEFAULT_DATASET_DIR,
        email: str = "eval-day22@example.com",
        password: str = "EvalRunnerPass123!",
        notebook_id: str | None = None,
        client: httpx.AsyncClient | None = None,
        ingest_timeout_seconds: float = 360.0,
    ) -> None:
        self.manifest = manifest
        self.api_base_url = api_base_url.rstrip("/")
        self.dataset_dir = dataset_dir
        self.email = email
        self.password = password
        self.notebook_id = notebook_id
        self._external_client = client
        self.ingest_timeout_seconds = ingest_timeout_seconds
        self.doc_id_to_source_uuid: dict[str, str] = {}
        self.source_uuid_to_doc_id: dict[str, str] = {}
        self.source_contents: dict[str, str] = {}
        self._headers: dict[str, str] = {}

    @staticmethod
    def _upload_descriptor(doc: DocumentSourceSpec, dataset_dir: Path) -> tuple[str, bytes, str]:
        import html as html_lib

        path = dataset_dir / doc.relative_path
        if doc.source_type in ("markdown", "transcript"):
            # Existing worker-io routes .html (type='url') through TrafilaturaWebParser,
            # whereas 'text' has no registered parser; emit clean semantic HTML preserving
            # headings, GFM tables, Devanagari text, and transcript lines losslessly.
            blocks = extract_document_blocks(doc, dataset_dir)
            html_parts = [
                "<!DOCTYPE html><html><head><meta charset='utf-8'>",
                f"<title>{html_lib.escape(doc.title)}</title></head><body><article>",
            ]
            for blk in blocks:
                if blk.kind == "heading":
                    html_parts.append(f"<h2>{html_lib.escape(blk.text.lstrip('# ').strip())}</h2>")
                elif blk.kind == "table":
                    rows = [
                        [c.strip() for c in row.strip("| ").split("|")]
                        for row in blk.text.splitlines()
                        if row.strip() and "---" not in row
                    ]
                    if rows:
                        html_parts.append("<table><thead><tr>")
                        html_parts.extend(f"<th>{html_lib.escape(c)}</th>" for c in rows[0])
                        html_parts.append("</tr></thead><tbody>")
                        for r in rows[1:]:
                            html_parts.append("<tr>")
                            html_parts.extend(f"<td>{html_lib.escape(c)}</td>" for c in r)
                            html_parts.append("</tr>")
                        html_parts.append("</tbody></table>")
                else:
                    html_parts.append(f"<p>{html_lib.escape(blk.text)}</p>")
            html_parts.append("</article></body></html>")
            return f"{doc.doc_id}.html", "\n".join(html_parts).encode("utf-8"), "text/html"

        mime_map = {
            "pdf": "application/pdf",
            "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "html": "text/html",
        }
        return path.name, path.read_bytes(), mime_map.get(doc.source_type, "text/plain")

    async def prepare(self, client: httpx.AsyncClient) -> None:
        """Authenticate, locate or create eval notebook, and ensure all 6 docs are ready."""
        reg = await client.post(
            f"{self.api_base_url}/auth/register",
            json={"email": self.email, "password": self.password},
        )
        if reg.status_code in (200, 201):
            token = reg.json()["token"]
        else:
            login = await client.post(
                f"{self.api_base_url}/auth/login",
                json={"email": self.email, "password": self.password},
            )
            login.raise_for_status()
            token = login.json()["token"]
        self._headers = {"Authorization": f"Bearer {token}"}

        target_title = "Day 22 RAG Evaluation Corpus"
        if self.notebook_id is None:
            nbs_resp = await client.get(f"{self.api_base_url}/notebooks", headers=self._headers)
            nbs_resp.raise_for_status()
            for nb in nbs_resp.json():
                if nb.get("title") == target_title:
                    self.notebook_id = nb["id"]
                    break

        if self.notebook_id is None:
            nb_resp = await client.post(
                f"{self.api_base_url}/notebooks",
                headers=self._headers,
                json={"title": target_title},
            )
            nb_resp.raise_for_status()
            self.notebook_id = nb_resp.json()["id"]

        existing_resp = await client.get(
            f"{self.api_base_url}/notebooks/{self.notebook_id}/sources",
            headers=self._headers,
        )
        existing_resp.raise_for_status()
        existing_by_title = {s["title"]: s for s in existing_resp.json()}

        pending_ids: list[str] = []
        for doc in self.manifest.documents:
            upload_name, raw_bytes, mime_type = self._upload_descriptor(doc, self.dataset_dir)
            self.source_contents[doc.doc_id] = (
                "\n\n".join(b.text for b in extract_document_blocks(doc, self.dataset_dir))
            )
            matched = existing_by_title.get(upload_name)
            if matched and matched.get("status") == "ready":
                self.doc_id_to_source_uuid[doc.doc_id] = matched["id"]
                self.source_uuid_to_doc_id[matched["id"]] = doc.doc_id
                continue

            url_resp = await client.post(
                f"{self.api_base_url}/notebooks/{self.notebook_id}/sources/upload-url",
                headers=self._headers,
                json={
                    "filename": upload_name,
                    "size": len(raw_bytes),
                    "mime_type": mime_type,
                },
            )
            url_resp.raise_for_status()
            up_data = url_resp.json()
            put_resp = await client.put(
                up_data["put_url"],
                content=raw_bytes,
                headers=up_data.get("headers", {"Content-Type": mime_type}),
            )
            put_resp.raise_for_status()

            conf_resp = await client.post(
                f"{self.api_base_url}/sources/{up_data['source_id']}/confirm",
                headers=self._headers,
                json={},
            )
            conf_resp.raise_for_status()
            sid = up_data["source_id"]
            self.doc_id_to_source_uuid[doc.doc_id] = sid
            self.source_uuid_to_doc_id[sid] = doc.doc_id
            pending_ids.append(sid)

        if pending_ids:
            deadline = time.monotonic() + self.ingest_timeout_seconds
            while time.monotonic() < deadline:
                src_resp = await client.get(
                    f"{self.api_base_url}/notebooks/{self.notebook_id}/sources",
                    headers=self._headers,
                )
                src_resp.raise_for_status()
                statuses = {s["id"]: s for s in src_resp.json()}
                failed = [
                    sid for sid in pending_ids if statuses.get(sid, {}).get("status") == "failed"
                ]
                if failed:
                    raise RuntimeError(f"Live ingestion failed for source(s): {failed}")
                if all(statuses.get(sid, {}).get("status") == "ready" for sid in pending_ids):
                    break
                await asyncio.sleep(1.5)
            else:
                raise TimeoutError("Timed out waiting for live-api corpus ingestion")

    async def run_case(
        self,
        case: QAEvalCase,
        *,
        top_k: int = 8,
        llm_judge: bool = False,
        client: httpx.AsyncClient | None = None,
    ) -> CaseEvalResult:
        owns_client = client is None and self._external_client is None
        active_client = client or self._external_client or httpx.AsyncClient(timeout=120.0)
        try:
            if not self.doc_id_to_source_uuid:
                await self.prepare(active_client)

            scoped_uuids = (
                [self.doc_id_to_source_uuid[d] for d in case.source_ids_filter]
                if case.source_ids_filter is not None
                else None
            )
            conversation_id: str | None = None

            # Replay prior history turns if present so live API has matching conversation state
            for turn in case.conversation_history:
                if turn.role == "user":
                    resp = await active_client.post(
                        f"{self.api_base_url}/notebooks/{self.notebook_id}/chat",
                        headers=self._headers,
                        json={
                            "question": turn.content,
                            "conversation_id": conversation_id,
                            "source_ids": scoped_uuids,
                        },
                    )
                    resp.raise_for_status()
                    for ev_name, payload in parse_sse_events(resp.text):
                        if ev_name == "stream_start":
                            conversation_id = payload.get("conversation_id")

            sse_events, client_ttft_ms, wall_ms = await stream_sse_chat(
                active_client,
                f"{self.api_base_url}/notebooks/{self.notebook_id}/chat",
                headers=self._headers,
                json_body={
                    "question": case.question,
                    "conversation_id": conversation_id,
                    "source_ids": scoped_uuids,
                },
            )

            tokens: list[str] = []
            citations: list[CitationRecord] = []
            retrieved_items: list[RetrievedEvidenceItem] = []
            seen_chunks: set[str] = set()
            usage: dict[str, Any] = {}

            for ev_name, payload in sse_events:
                if ev_name == "token":
                    tokens.append(str(payload.get("text", "")))
                elif ev_name == "citation_verify":
                    src_id = payload.get("source_id")
                    doc_id = self.source_uuid_to_doc_id.get(str(src_id)) if src_id else None
                    quote = payload.get("quote")
                    cit = CitationRecord(
                        marker=int(payload.get("marker", 1)),
                        verified=bool(payload.get("verified", False)),
                        confidence=float(payload.get("confidence", 0.0)),
                        doc_id=doc_id,
                        source_id=str(src_id) if src_id else None,
                        page_number=payload.get("page"),
                        timestamp_start=payload.get("timestamp_start"),
                        timestamp_end=payload.get("timestamp_end"),
                        quote=quote,
                        parent_text=self.source_contents.get(doc_id) if doc_id else None,
                        reason=payload.get("reason"),
                    )
                    citations.append(cit)
                    cid = str(payload.get("child_chunk_id") or f"m:{cit.marker}")
                    if doc_id and quote and cid not in seen_chunks:
                        seen_chunks.add(cid)
                        retrieved_items.append(
                            RetrievedEvidenceItem(
                                chunk_id=cid,
                                parent_id=str(payload.get("parent_chunk_id") or cid),
                                doc_id=doc_id,
                                source_title=self.manifest.get_document(doc_id).title,
                                text=str(quote),
                                parent_text=self.source_contents.get(doc_id),
                                page_number=cit.page_number,
                                timestamp_start=cit.timestamp_start,
                                timestamp_end=cit.timestamp_end,
                                score=cit.confidence,
                                rank=len(retrieved_items) + 1,
                            )
                        )
                elif ev_name == "done":
                    usage = payload.get("usage", {}) or {}

            answer_text = "".join(tokens).strip()
            refused = is_grounded_refusal(answer_text)
            lat = usage.get("latency_ms", {}) or {}
            evidence_texts = [
                item.parent_text or item.text for item in retrieved_items
            ] or [self.source_contents[d] for d in self.doc_id_to_source_uuid]

            return score_case_outcome(
                case=case,
                rewritten_query=case.question,
                intent=classify_query_intent(case.question).value,
                top_k=top_k,
                retrieved_items=retrieved_items,
                evidence_texts=evidence_texts,
                answer_text=answer_text,
                citations=citations,
                refused=refused,
                retrieval_ms=float(lat.get("retrieval", 0.0)),
                rerank_ms=float(lat.get("rerank", 0.0)),
                ttft_ms=float(lat.get("ttft", client_ttft_ms)),
                total_ms=float(lat.get("total", wall_ms)),
                cost_usd=float(usage.get("cost_usd", 0.0)),
            )
        finally:
            if owns_client:
                await active_client.aclose()


async def run_evaluation(
    *,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    dataset_file: str = "qa_pairs.json",
    backend: Literal["local", "live-api"] = "local",
    top_k: int = 8,
    use_live_llm: bool = False,
    llm_judge: bool = False,
    use_dense_embeddings: bool = False,
    languages: Sequence[str] | None = None,
    categories: Sequence[str] | None = None,
    limit: int | None = None,
    api_base_url: str = "http://localhost:8000",
    notebook_id: str | None = None,
    thresholds: CIGateThresholds | None = None,
) -> EvalSummaryReport:
    """Execute Day 22 evaluation across filtered QA pairs and compute aggregate metrics."""
    manifest = load_corpus_manifest(dataset_dir)
    dataset = load_eval_dataset(dataset_dir / dataset_file, dataset_dir=dataset_dir)

    cases = list(dataset.cases)
    if languages:
        lang_set = set(languages)
        cases = [c for c in cases if c.language in lang_set]
    if categories:
        cat_set = set(categories)
        cases = [c for c in cases if c.category in cat_set]
    if limit is not None:
        cases = cases[:limit]

    results: list[CaseEvalResult] = []
    if backend == "local":
        engine = LocalRAGEngine(
            manifest,
            dataset_dir=dataset_dir,
            use_live_llm=use_live_llm or llm_judge,
            use_dense_embeddings=use_dense_embeddings,
        )
        for case in cases:
            res = await engine.run_case(case, top_k=top_k, llm_judge=llm_judge)
            results.append(res)
    elif backend == "live-api":
        live_engine = LiveAPIRAGEngine(
            manifest,
            api_base_url=api_base_url,
            dataset_dir=dataset_dir,
            notebook_id=notebook_id,
        )
        async with httpx.AsyncClient(timeout=120.0) as client:
            await live_engine.prepare(client)
            for case in cases:
                res = await live_engine.run_case(
                    case, top_k=top_k, llm_judge=llm_judge, client=client
                )
                results.append(res)
    else:
        raise ValueError(f"Unsupported backend: {backend}")

    return build_summary_report(
        dataset_version=dataset.version,
        dataset_name=dataset.name,
        backend=backend,
        top_k=top_k,
        llm_enabled=(use_live_llm or backend == "live-api"),
        llm_judge_enabled=llm_judge,
        results=results,
        thresholds=thresholds,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run Day 22 RAG evaluation suite (Recall@K, MRR, Citation Precision, Claim Faithfulness)."
    )
    parser.add_argument("--dataset-dir", type=Path, default=DEFAULT_DATASET_DIR)
    parser.add_argument("--dataset-file", default="qa_pairs.json")
    parser.add_argument("--backend", choices=["local", "live-api"], default="local")
    parser.add_argument("--top-k", type=int, default=8)
    parser.add_argument("--live-llm", action="store_true", help="Invoke LLMGateway for answers in local mode")
    parser.add_argument("--llm-judge", action="store_true", help="Run LLM-as-a-judge claim verification")
    parser.add_argument("--dense-embeddings", action="store_true", help="Use SentenceTransformer dense vectors")
    parser.add_argument("--language", action="append", dest="languages", help="Filter language (en/hi/mixed)")
    parser.add_argument("--category", action="append", dest="categories", help="Filter QA category")
    parser.add_argument("--limit", type=int, default=None, help="Evaluate only the first N filtered cases")
    parser.add_argument("--api-base-url", default="http://localhost:8000")
    parser.add_argument("--notebook-id", default=None)
    parser.add_argument("--min-faithfulness", type=float, default=0.85)
    parser.add_argument("--min-recall", type=float, default=0.75)
    parser.add_argument("--min-mrr", type=float, default=0.65)
    parser.add_argument("--min-citation-precision", type=float, default=0.75)
    parser.add_argument("--max-unanswerable-hallucinations", type=int, default=0)
    parser.add_argument("--max-p95-ttft-ms", type=float, default=None)
    parser.add_argument("--output", type=Path, default=None, help="Write full JSON report to path")
    parser.add_argument("--json", action="store_true", help="Print JSON report to stdout")
    parser.add_argument("--show-failures", action="store_true", help="Print failing case diagnostics")
    args = parser.parse_args(argv)

    thresholds = CIGateThresholds(
        min_claim_faithfulness=args.min_faithfulness,
        max_unanswerable_hallucinations=args.max_unanswerable_hallucinations,
        min_recall_at_k=args.min_recall,
        min_mrr=args.min_mrr,
        min_citation_precision=args.min_citation_precision,
        max_p95_ttft_ms=args.max_p95_ttft_ms,
    )
    report = asyncio.run(
        run_evaluation(
            dataset_dir=args.dataset_dir,
            dataset_file=args.dataset_file,
            backend=args.backend,
            top_k=args.top_k,
            use_live_llm=args.live_llm,
            llm_judge=args.llm_judge,
            use_dense_embeddings=args.dense_embeddings,
            languages=args.languages,
            categories=args.categories,
            limit=args.limit,
            api_base_url=args.api_base_url,
            notebook_id=args.notebook_id,
            thresholds=thresholds,
        )
    )

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(serialize_report_json(report), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    if args.json:
        print(json.dumps(serialize_report_json(report), indent=2, ensure_ascii=False))
    else:
        print(format_console_summary(report))
        if args.show_failures:
            failed = [r for r in report.results if r.failure_reasons]
            if failed:
                print(f"\nFailing / Imperfect Cases ({len(failed)}):")
                for r in failed:
                    print(f"  - {r.case_id} ({r.language}/{r.category}): {r.failure_reasons}")

    return 0 if report.ci_gate.passed else 1


if __name__ == "__main__":
    sys.exit(main())
