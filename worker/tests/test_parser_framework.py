"""
worker/tests/test_parser_framework.py
=====================================
Unit tests for Parser Framework Abstraction and Central Registry.
"""
from __future__ import annotations

import io
import pytest

from worker.ingestion.models import Block
from worker.ingestion.parsers import (
    BaseParser,
    ParserRegistry,
    PyMuPDFParser,
    default_registry,
    get_parser_for_filename,
    get_parser_for_mime,
    get_parser_for_source_type,
    register_parser,
)


class DummyParser(BaseParser):
    name = "dummy"
    supported_types = ("dummy",)
    supported_extensions = (".dum", ".dummy")
    supported_mime_types = ("application/x-dummy",)

    def parse(self, source: str | bytes | io.BytesIO, **kwargs) -> list[Block]:
        raw = self.coerce_to_bytes(source)
        return [Block(text=raw.decode("utf-8"), kind="paragraph")]


def test_base_parser_subclass_enforcement() -> None:
    """Ensure subclasses must implement abstract parse method."""
    class IncompleteParser(BaseParser):
        pass

    with pytest.raises(TypeError):
        IncompleteParser()  # type: ignore[abstract]


def test_coerce_to_bytes_and_stream() -> None:
    """Verify input stream coercion from bytes, BytesIO, and text."""
    data = b"Hello Parser Framework"
    assert BaseParser.coerce_to_bytes(data) == data

    bio = io.BytesIO(data)
    assert BaseParser.coerce_to_bytes(bio) == data

    stream = BaseParser.coerce_to_stream(data)
    assert isinstance(stream, io.BytesIO)
    assert stream.read() == data

    stream2 = BaseParser.coerce_to_stream(bio)
    assert stream2.read() == data


def test_registry_registration_and_lookup() -> None:
    """Test explicit registration and lookup across type, extension, and MIME."""
    registry = ParserRegistry()
    registry.register(DummyParser)

    # By type
    parser = registry.get_parser("dummy")
    assert isinstance(parser, DummyParser)
    assert parser.name == "dummy"

    # Case insensitivity
    assert isinstance(registry.get_parser("DUMMY"), DummyParser)

    # By extension
    assert isinstance(registry.get_parser_for_filename("document.dum"), DummyParser)
    assert isinstance(registry.get_parser_for_filename("report.DUMMY"), DummyParser)

    # By MIME
    assert isinstance(registry.get_parser_for_mime("application/x-dummy"), DummyParser)


def test_registry_unregistered_errors() -> None:
    """Test appropriate ValueErrors when lookup fails."""
    registry = ParserRegistry()

    with pytest.raises(ValueError, match="No parser registered for source type 'unknown'"):
        registry.get_parser("unknown")

    with pytest.raises(ValueError, match="No parser registered for file extension '.xyz'"):
        registry.get_parser_for_filename("file.xyz")

    with pytest.raises(ValueError, match="No parser registered for MIME type 'image/xyz'"):
        registry.get_parser_for_mime("image/xyz")


def test_default_registry_has_pymupdf() -> None:
    """Verify PyMuPDFParser is registered in the default registry for PDF."""
    pdf_parser = get_parser_for_source_type("pdf")
    assert isinstance(pdf_parser, PyMuPDFParser)

    by_fn = get_parser_for_filename("test_doc.PDF")
    assert isinstance(by_fn, PyMuPDFParser)

    by_mime = get_parser_for_mime("application/pdf")
    assert isinstance(by_mime, PyMuPDFParser)


def test_default_registry_has_pptx_and_url() -> None:
    """Verify PptxParser and TrafilaturaWebParser are registered in the default registry."""
    from worker.ingestion.parsers import DocxParser, PptxParser, TrafilaturaWebParser

    # DOCX
    assert isinstance(get_parser_for_source_type("docx"), DocxParser)
    assert isinstance(get_parser_for_filename("report.docx"), DocxParser)

    # PPTX
    assert isinstance(get_parser_for_source_type("pptx"), PptxParser)
    assert isinstance(get_parser_for_filename("slides.pptx"), PptxParser)
    assert isinstance(get_parser_for_filename("presentation.ppt"), PptxParser)
    assert isinstance(
        get_parser_for_mime("application/vnd.openxmlformats-officedocument.presentationml.presentation"),
        PptxParser,
    )

    # URL / HTML
    assert isinstance(get_parser_for_source_type("url"), TrafilaturaWebParser)
    assert isinstance(get_parser_for_filename("article.html"), TrafilaturaWebParser)
    assert isinstance(get_parser_for_filename("page.htm"), TrafilaturaWebParser)
    assert isinstance(get_parser_for_mime("text/html"), TrafilaturaWebParser)


def test_default_registry_has_youtube_and_audio() -> None:
    """Verify YouTubeTranscriptParser and AudioParser are registered in default registry."""
    from worker.ingestion.parsers import AudioParser, YouTubeTranscriptParser

    # YouTube
    assert isinstance(get_parser_for_source_type("youtube"), YouTubeTranscriptParser)
    assert isinstance(get_parser_for_filename("video.youtube"), YouTubeTranscriptParser)

    # Audio
    assert isinstance(get_parser_for_source_type("audio"), AudioParser)
    assert isinstance(get_parser_for_filename("lecture.mp3"), AudioParser)
    assert isinstance(get_parser_for_filename("recording.wav"), AudioParser)
    assert isinstance(get_parser_for_filename("voice.m4a"), AudioParser)
    assert isinstance(get_parser_for_filename("track.flac"), AudioParser)
    assert isinstance(get_parser_for_filename("audio.ogg"), AudioParser)
    assert isinstance(get_parser_for_mime("audio/mpeg"), AudioParser)
    assert isinstance(get_parser_for_mime("audio/wav"), AudioParser)


def test_register_parser_decorator() -> None:
    """Test custom registration decorator."""
    custom_reg = ParserRegistry()

    @register_parser("custom_type", extensions=[".cst"], registry=custom_reg)
    class CustomParser(BaseParser):
        name = "custom"
        def parse(self, source, **kwargs):
            return []

    assert isinstance(custom_reg.get_parser("custom_type"), CustomParser)
    assert isinstance(custom_reg.get_parser_for_filename("data.cst"), CustomParser)
