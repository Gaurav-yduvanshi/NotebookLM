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
from worker.ingestion.summarizer import (
    MapSummary,
    SourceSummarizer,
    build_bounded_document_excerpt,
)
from worker.ingestion.parsers import (
    AudioParser,
    BaseParser,
    DocxParser,
    ImageParser,
    ParserRegistry,
    PptxParser,
    PyMuPDFParser,
    RawTable,
    TableExtractor,
    TrafilaturaWebParser,
    YouTubeTranscriptParser,
    default_registry,
    get_parser_for_filename,
    get_parser_for_mime,
    get_parser_for_source_type,
    register_parser,
)

__all__ = [
    "Block",
    "BlockKind",
    "BaseParser",
    "ParserRegistry",
    "default_registry",
    "register_parser",
    "get_parser_for_source_type",
    "get_parser_for_filename",
    "get_parser_for_mime",
    "PyMuPDFParser",
    "DocxParser",
    "PptxParser",
    "TrafilaturaWebParser",
    "YouTubeTranscriptParser",
    "AudioParser",
    "ImageParser",
    "TableExtractor",
    "RawTable",
    "StructureAwareChunker",
    "ParentChunkData",
    "ChildChunkData",
    "EmbeddingBatcher",
    "EmbeddingModelProvider",
    "MapSummary",
    "SourceSummarizer",
    "build_bounded_document_excerpt",
]
