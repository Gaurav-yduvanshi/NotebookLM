"""
worker/ingestion/__init__.py
============================
Ingestion pipeline modules: normalized block models, parsers, and chunkers.
"""
from worker.ingestion.chunker import (
    ChildChunkData,
    ParentChunkData,
    StructureAwareChunker,
)
from worker.ingestion.embedder import EmbeddingBatcher, EmbeddingModelProvider
from worker.ingestion.models import Block, BlockKind
from worker.ingestion.parsers.pdf import PyMuPDFParser
from worker.ingestion.parsers.tables import RawTable, TableExtractor

__all__ = [
    "Block",
    "BlockKind",
    "PyMuPDFParser",
    "TableExtractor",
    "RawTable",
    "StructureAwareChunker",
    "ParentChunkData",
    "ChildChunkData",
    "EmbeddingBatcher",
    "EmbeddingModelProvider",
]
