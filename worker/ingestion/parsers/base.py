"""
worker/ingestion/parsers/base.py
================================
Parser Framework Abstraction and Central Registry.

Defines the contract for all multi-format document parsers (PDF, DOCX, PPTX,
URL, YouTube, audio) and provides thread-safe dynamic dispatch based on
source type, file extension, or MIME type.
"""
from __future__ import annotations

import abc
import io
import os
import threading
from typing import Any, Callable, ClassVar, Sequence, TypeVar

import structlog

from worker.ingestion.models import Block

log = structlog.get_logger(__name__)

TParser = TypeVar("TParser", bound="BaseParser")


class BaseParser(abc.ABC):
    """
    Abstract Base Class for all document parsers.

    Subclasses must implement `parse` to produce an ordered sequence of
    normalized `Block` objects with lossless locator annotations:
    - Bounding boxes (`bbox`) for visually paginated formats (PDF).
    - Character spans (`char_span`) for flowable text formats (DOCX, HTML, Text).
    - Timestamps (`time_span`) for audio/video media.
    """

    name: ClassVar[str] = "base"
    supported_types: ClassVar[tuple[str, ...]] = ()
    supported_extensions: ClassVar[tuple[str, ...]] = ()
    supported_mime_types: ClassVar[tuple[str, ...]] = ()

    @abc.abstractmethod
    def parse(
        self,
        source: str | bytes | io.BytesIO,
        **kwargs: Any,
    ) -> list[Block]:
        """
        Parse raw document content into an ordered sequence of normalized Blocks.

        Args:
            source: Local filesystem path, raw bytes, or BytesIO stream.
            **kwargs: Format-specific parser arguments (e.g. `pages` for PDF).

        Returns:
            list[Block]: Extracted document blocks in natural reading order.
        """
        raise NotImplementedError

    @staticmethod
    def coerce_to_bytes(source: str | bytes | io.BytesIO) -> bytes:
        """Helper to convert any supported source input into raw bytes."""
        if isinstance(source, bytes):
            return source
        if isinstance(source, io.BytesIO):
            return source.getvalue()
        if isinstance(source, str):
            if os.path.exists(source):
                with open(source, "rb") as f:
                    return f.read()
            raise FileNotFoundError(f"Source file not found at path: {source}")
        raise TypeError(f"Unsupported source type: {type(source)!r}")

    @staticmethod
    def coerce_to_stream(source: str | bytes | io.BytesIO) -> io.BytesIO:
        """Helper to convert any supported source input into a readable BytesIO stream."""
        if isinstance(source, io.BytesIO):
            source.seek(0)
            return source
        return io.BytesIO(BaseParser.coerce_to_bytes(source))


class ParserRegistry:
    """
    Thread-safe registry for document parsers.

    Allows mapping source types ('pdf', 'docx', 'pptx', etc.), file extensions
    ('.pdf', '.docx'), and MIME types to parser classes and instantiating them.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._type_map: dict[str, type[BaseParser]] = {}
        self._ext_map: dict[str, type[BaseParser]] = {}
        self._mime_map: dict[str, type[BaseParser]] = {}

    def register(
        self,
        parser_cls: type[BaseParser],
        source_types: Sequence[str] | None = None,
        extensions: Sequence[str] | None = None,
        mime_types: Sequence[str] | None = None,
    ) -> type[BaseParser]:
        """Register a parser class with type, extension, and MIME associations."""
        with self._lock:
            stypes = list(source_types or parser_cls.supported_types)
            exts = [e.lower() if e.startswith(".") else f".{e.lower()}"
                    for e in (extensions or parser_cls.supported_extensions)]
            mimes = [m.lower() for m in (mime_types or parser_cls.supported_mime_types)]

            for st in stypes:
                self._type_map[st.lower()] = parser_cls
            for ext in exts:
                self._ext_map[ext] = parser_cls
            for mime in mimes:
                self._mime_map[mime] = parser_cls

            log.debug(
                "parser_registered",
                name=parser_cls.name,
                source_types=stypes,
                extensions=exts,
                mime_types=mimes,
            )
        return parser_cls

    def get_parser_cls_for_type(self, source_type: str) -> type[BaseParser]:
        """Lookup parser class by source_type (e.g. 'pdf', 'docx')."""
        with self._lock:
            key = source_type.lower().strip()
            if key in self._type_map:
                return self._type_map[key]
        raise ValueError(f"No parser registered for source type '{source_type}'. "
                         f"Registered types: {list(self._type_map.keys())}")

    def get_parser_cls_for_filename(self, filename: str) -> type[BaseParser]:
        """Lookup parser class by filename or extension."""
        with self._lock:
            _, ext = os.path.splitext(filename.lower())
            if ext in self._ext_map:
                return self._ext_map[ext]
        raise ValueError(f"No parser registered for file extension '{ext}' (filename: '{filename}'). "
                         f"Registered extensions: {list(self._ext_map.keys())}")

    def get_parser_cls_for_mime(self, mime_type: str) -> type[BaseParser]:
        """Lookup parser class by MIME type."""
        with self._lock:
            key = mime_type.lower().strip()
            if key in self._mime_map:
                return self._mime_map[key]
        raise ValueError(f"No parser registered for MIME type '{mime_type}'. "
                         f"Registered MIME types: {list(self._mime_map.keys())}")

    def get_parser(self, source_type: str, **kwargs: Any) -> BaseParser:
        """Instantiate a parser for the specified source type."""
        parser_cls = self.get_parser_cls_for_type(source_type)
        return parser_cls(**kwargs)

    def get_parser_for_filename(self, filename: str, **kwargs: Any) -> BaseParser:
        """Instantiate a parser for the specified filename extension."""
        parser_cls = self.get_parser_cls_for_filename(filename)
        return parser_cls(**kwargs)

    def get_parser_for_mime(self, mime_type: str, **kwargs: Any) -> BaseParser:
        """Instantiate a parser for the specified MIME type."""
        parser_cls = self.get_parser_cls_for_mime(mime_type)
        return parser_cls(**kwargs)

    def registered_types(self) -> list[str]:
        with self._lock:
            return sorted(self._type_map.keys())

    def registered_extensions(self) -> list[str]:
        with self._lock:
            return sorted(self._ext_map.keys())


# Global default registry instance
default_registry = ParserRegistry()


def register_parser(
    *source_types: str,
    extensions: Sequence[str] | None = None,
    mime_types: Sequence[str] | None = None,
    registry: ParserRegistry = default_registry,
) -> Callable[[type[TParser]], type[TParser]]:
    """Decorator to register a BaseParser subclass with the global registry."""
    def decorator(cls: type[TParser]) -> type[TParser]:
        registry.register(
            cls,
            source_types=source_types or None,
            extensions=extensions,
            mime_types=mime_types,
        )
        return cls

    return decorator


def get_parser_for_source_type(source_type: str, **kwargs: Any) -> BaseParser:
    """Convenience factory function to obtain an instantiated parser by source type."""
    return default_registry.get_parser(source_type, **kwargs)


def get_parser_for_filename(filename: str, **kwargs: Any) -> BaseParser:
    """Convenience factory function to obtain an instantiated parser by filename."""
    return default_registry.get_parser_for_filename(filename, **kwargs)


def get_parser_for_mime(mime_type: str, **kwargs: Any) -> BaseParser:
    """Convenience factory function to obtain an instantiated parser by MIME type."""
    return default_registry.get_parser_for_mime(mime_type, **kwargs)
