"""
worker/ingestion/parsers/__init__.py
====================================
Document parser registry.
"""
from worker.ingestion.parsers.pdf import PyMuPDFParser
from worker.ingestion.parsers.tables import RawTable, TableExtractor

__all__ = ["PyMuPDFParser", "TableExtractor", "RawTable"]

