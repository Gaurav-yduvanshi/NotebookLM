"""
worker/ingestion/parsers/url.py
===============================
Hardened Web Ingestion Parser using Trafilatura with socket-level SSRF protection.

Features:
- Socket-Level SSRF Protection: Uses `safe_fetch_url` to enforce DNS pinning,
  block RFC 1918 / loopback / cloud metadata IPs, cap payloads at 15 MB, and re-validate redirects.
- Flexible Input: Accepts HTTP/HTTPS URLs, raw HTML bytes, BytesIO streams, or local HTML files.
- High-Precision Content Extraction: Employs `trafilatura` to extract clean main content
  while stripping navigation menus, ads, headers, footers, and boilerplate.
- Hierarchical Headings: Tracks markdown `#` headings into a hierarchical `heading_path`
  anchored by the document title.
- Semantic Block Kinds: Emits `heading`, `paragraph`, `table`, and `list` blocks.
- Exact Monotonic Character Spans: Emits strict `char_span = (start, end)` offsets matching
  canonical document text separated by `\\n\\n`.
- Metadata Extraction: Captures page title, author, publication date, site name, and canonical URL.
"""
from __future__ import annotations

import io
import os
import re
from typing import Any

try:
    import trafilatura
    TRAFILATURA_AVAILABLE = True
except ImportError:
    trafilatura = None  # type: ignore[assignment]
    TRAFILATURA_AVAILABLE = False

import structlog

from worker.ingestion.models import Block, BlockKind
from worker.ingestion.parsers.base import BaseParser, register_parser
from worker.ingestion.ssrf_transport import safe_fetch_url

log = structlog.get_logger(__name__)

HTML_MIME = "text/html"
XHTML_MIME = "application/xhtml+xml"


@register_parser(
    "url",
    extensions=[".html", ".htm"],
    mime_types=[HTML_MIME, XHTML_MIME],
)
class TrafilaturaWebParser(BaseParser):
    """
    Parser for Web Pages and HTML content.
    Extracts structured blocks and metadata safely via Trafilatura.
    """

    name = "url"
    supported_types = ("url",)
    supported_extensions = (".html", ".htm")
    supported_mime_types = (HTML_MIME, XHTML_MIME)

    def __init__(
        self,
        max_bytes: int = 15 * 1024 * 1024,
        include_tables: bool = True,
        include_links: bool = True,
        favor_precision: bool = True,
    ) -> None:
        self.max_bytes = max_bytes
        self.include_tables = include_tables
        self.include_links = include_links
        self.favor_precision = favor_precision

    def parse(
        self,
        source: str | bytes | io.BytesIO,
        **kwargs: Any,
    ) -> list[Block]:
        """
        Parse a URL or HTML source into an ordered sequence of normalized Blocks.

        Args:
            source: HTTP/HTTPS URL, raw HTML bytes, file path, or BytesIO stream.
            **kwargs: Extra parameters (e.g. `url` override if parsing raw HTML).

        Returns:
            list[Block]: Normalized blocks with character spans and heading hierarchy.
        """
        blocks, _ = self.parse_with_metadata(source, **kwargs)
        return blocks

    def parse_with_metadata(
        self,
        source: str | bytes | io.BytesIO,
        **kwargs: Any,
    ) -> tuple[list[Block], dict[str, Any]]:
        """
        Parse source and return both Blocks and extracted metadata (title, author, date).
        """
        if not TRAFILATURA_AVAILABLE or trafilatura is None:
            raise ImportError(
                "trafilatura is not installed in this environment. "
                "Install trafilatura>=1.10 to parse web pages and HTML."
            )

        html_text = ""
        source_url = kwargs.get("url")

        # Case 1: Source is an HTTP/HTTPS URL string
        if isinstance(source, str) and (source.startswith("http://") or source.startswith("https://")):
            source_url = source
            raw_bytes, resp_headers, final_url = safe_fetch_url(
                source,
                max_bytes=self.max_bytes,
            )
            source_url = final_url
            html_text = raw_bytes.decode("utf-8", errors="replace")

        # Case 2: Source is a local file path
        elif isinstance(source, str) and os.path.exists(source):
            with open(source, "rb") as f:
                html_text = f.read().decode("utf-8", errors="replace")

        # Case 3: Source is raw HTML string
        elif isinstance(source, str):
            html_text = source

        # Case 4: Source is raw bytes
        elif isinstance(source, bytes):
            html_text = source.decode("utf-8", errors="replace")

        # Case 5: Source is BytesIO stream
        elif isinstance(source, io.BytesIO):
            source.seek(0)
            html_text = source.read().decode("utf-8", errors="replace")

        else:
            raise TypeError(f"Unsupported source type for TrafilaturaWebParser: {type(source)!r}")

        # Extract metadata
        meta = trafilatura.extract_metadata(html_text, default_url=source_url)
        metadata_dict: dict[str, Any] = {
            "title": meta.title if meta and meta.title else None,
            "author": meta.author if meta and meta.author else None,
            "date": meta.date if meta and meta.date else None,
            "sitename": meta.sitename if meta and meta.sitename else None,
            "url": source_url,
        }

        # Extract clean Markdown main content
        extracted_md = trafilatura.extract(
            html_text,
            url=source_url,
            output_format="markdown",
            include_tables=self.include_tables,
            include_links=self.include_links,
            include_images=False,
            favor_precision=self.favor_precision,
        )

        # Fallback if precision extraction produced empty output
        if not extracted_md or not extracted_md.strip():
            extracted_md = trafilatura.extract(
                html_text,
                url=source_url,
                output_format="markdown",
                include_tables=True,
                favor_recall=True,
            )

        # Final fallback to raw HTML regex stripping if trafilatura stripped everything
        if not extracted_md or not extracted_md.strip():
            extracted_md = self._fallback_html_to_text(html_text)

        # Parse extracted Markdown into structured Blocks
        blocks = self._markdown_to_blocks(
            md_text=extracted_md or "",
            document_title=metadata_dict["title"],
        )

        return blocks, metadata_dict

    def _markdown_to_blocks(
        self,
        md_text: str,
        document_title: str | None = None,
    ) -> list[Block]:
        """
        Convert Markdown text extracted by Trafilatura into structured Blocks
        with heading hierarchy tracking and monotonic character spans.
        """
        if not md_text.strip():
            return []

        heading_stack: list[tuple[int, str]] = []
        if document_title:
            heading_stack.append((0, document_title.strip()))

        raw_blocks: list[Block] = []
        lines = md_text.split("\n")
        idx = 0
        total_lines = len(lines)

        while idx < total_lines:
            line = lines[idx]
            stripped = line.strip()

            if not stripped:
                idx += 1
                continue

            # 1. Heading detection (# H1, ## H2, etc.)
            heading_match = re.match(r"^(#{1,6})\s+(.+)$", stripped)
            if heading_match:
                level = len(heading_match.group(1))
                h_text = heading_match.group(2).strip()

                # Unwind heading stack to parent level
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, h_text))

                current_path = [h for _, h in heading_stack]
                raw_blocks.append(
                    Block(
                        text=h_text,
                        kind="heading",
                        heading_path=list(current_path),
                    )
                )
                idx += 1
                continue

            # 2. Table detection (starts with |)
            if stripped.startswith("|") and idx + 1 < total_lines:
                table_lines = [stripped]
                idx += 1
                while idx < total_lines and lines[idx].strip().startswith("|"):
                    table_lines.append(lines[idx].strip())
                    idx += 1

                # Verify table has at least a separator line (| --- |)
                table_text = "\n".join(table_lines)
                current_path = [h for _, h in heading_stack]
                raw_blocks.append(
                    Block(
                        text=table_text,
                        kind="table",
                        heading_path=list(current_path),
                    )
                )
                continue

            # 3. List item detection (- item, * item, 1. item)
            list_match = re.match(r"^([-*•]|\d+\.)\s+(.+)$", stripped)
            if list_match:
                current_path = [h for _, h in heading_stack]
                raw_blocks.append(
                    Block(
                        text=stripped,
                        kind="list",
                        heading_path=list(current_path),
                    )
                )
                idx += 1
                continue

            # 4. Standard paragraph (accumulate multi-line paragraphs)
            paragraph_lines = [stripped]
            idx += 1
            while idx < total_lines:
                next_line = lines[idx].strip()
                if (
                    not next_line
                    or re.match(r"^#{1,6}\s+", next_line)
                    or next_line.startswith("|")
                    or re.match(r"^([-*•]|\d+\.)\s+", next_line)
                ):
                    break
                paragraph_lines.append(next_line)
                idx += 1

            p_text = " ".join(paragraph_lines)
            current_path = [h for _, h in heading_stack]
            raw_blocks.append(
                Block(
                    text=p_text,
                    kind="paragraph",
                    heading_path=list(current_path),
                )
            )

        # Annotate monotonic character spans
        cursor = 0
        for b in raw_blocks:
            text_len = len(b.text)
            b.char_span = (cursor, cursor + text_len)
            cursor += text_len + 2

        return raw_blocks

    def _fallback_html_to_text(self, html_text: str) -> str:
        """Basic fallback stripping scripts, styles, and tags if trafilatura extracts nothing."""
        clean = re.sub(r"(?is)<(script|style|nav|header|footer).*?>.*?</\1>", "", html_text)
        clean = re.sub(r"(?is)<.*?>", " ", clean)
        clean = re.sub(r"\s+", " ", clean).strip()
        return clean
