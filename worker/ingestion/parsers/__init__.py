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
from worker.ingestion.parsers.docx import DocxParser
from worker.ingestion.parsers.pdf import PyMuPDFParser
from worker.ingestion.parsers.tables import RawTable, TableExtractor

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
    "TableExtractor",
    "RawTable",
]
