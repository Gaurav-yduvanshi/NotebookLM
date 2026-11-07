"""Retrieval and reranking primitives for hybrid search and grounded generation."""

from app.rag.embeddings import QueryEmbeddingProvider, get_embedding_provider
from app.rag.parent_context import (
    ParentContext,
    PreloadedContext,
    SiblingChildChunk,
    preload_parent_context,
)
from app.rag.prompt_builder import BuiltPrompt, PromptBuilder
from app.rag.query_rewriter import QueryRewriter
from app.rag.reranker import (
    GROUNDED_REFUSAL_MESSAGE,
    CrossEncoderReranker,
    RerankedChunk,
    RerankResult,
)
from app.rag.retrieval import HybridRetriever, RetrievedChunk

__all__ = [
    "BuiltPrompt",
    "CrossEncoderReranker",
    "GROUNDED_REFUSAL_MESSAGE",
    "HybridRetriever",
    "ParentContext",
    "PreloadedContext",
    "PromptBuilder",
    "QueryEmbeddingProvider",
    "QueryRewriter",
    "RerankResult",
    "RerankedChunk",
    "RetrievedChunk",
    "SiblingChildChunk",
    "get_embedding_provider",
    "preload_parent_context",
]
