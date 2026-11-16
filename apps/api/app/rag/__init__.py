"""Retrieval and reranking primitives for hybrid search and grounded generation."""

from app.rag.citation_verifier import (
    CitationVerificationResult,
    CitationVerifier,
    SentenceBuffer,
)
from app.rag.embeddings import (
    EmbeddingModelUnavailable,
    QueryEmbeddingProvider,
    get_embedding_provider,
)
from app.rag.evidence import EvidenceDecision, EvidenceEvaluator
from app.rag.parent_context import (
    ParentContext,
    PreloadedContext,
    SiblingChildChunk,
    preload_parent_context,
)
from app.rag.prompt_builder import BuiltPrompt, PromptBuilder
from app.rag.query_intent import QueryIntent, classify_query_intent
from app.rag.query_rewriter import QueryRewriter
from app.rag.reranker import (
    GROUNDED_REFUSAL_MESSAGE,
    CrossEncoderReranker,
    RerankedChunk,
    RerankResult,
)
from app.rag.retrieval import HybridRetriever, RetrievalDiagnostics, RetrievedChunk

__all__ = [
    "BuiltPrompt",
    "CitationVerificationResult",
    "CitationVerifier",
    "CrossEncoderReranker",
    "EmbeddingModelUnavailable",
    "EvidenceDecision",
    "EvidenceEvaluator",
    "GROUNDED_REFUSAL_MESSAGE",
    "HybridRetriever",
    "ParentContext",
    "PreloadedContext",
    "PromptBuilder",
    "QueryEmbeddingProvider",
    "QueryIntent",
    "QueryRewriter",
    "RerankResult",
    "RerankedChunk",
    "RetrievedChunk",
    "RetrievalDiagnostics",
    "SentenceBuffer",
    "SiblingChildChunk",
    "get_embedding_provider",
    "classify_query_intent",
    "preload_parent_context",
]
