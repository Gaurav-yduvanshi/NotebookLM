"""
worker/ingestion/parsers/__init__.py
====================================
Document parser registry and abstractions.
"""
from worker.ingestion.parsers.base import (
    BaseParser,
    ParserRegistry,
    default_registry,
    get_parser_for_filename,
    get_parser_for_mime,
    get_parser_for_source_type,
    register_parser,
)
from worker.ingestion.parsers.audio import AudioParser
from worker.ingestion.parsers.docx import DocxParser
from worker.ingestion.parsers.image import ImageParser
from worker.ingestion.parsers.pdf import PyMuPDFParser
from worker.ingestion.parsers.pptx import PptxParser
from worker.ingestion.parsers.tables import RawTable, TableExtractor
from worker.ingestion.parsers.url import TrafilaturaWebParser
from worker.ingestion.parsers.youtube import YouTubeTranscriptParser

__all__ = [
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
]
