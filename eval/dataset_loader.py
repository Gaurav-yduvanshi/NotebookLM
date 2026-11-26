"""Loaders, real-parser block extraction, and integrity checks for Day 21 eval data."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from eval.schema import (
    CorpusManifest,
    DatasetValidationReport,
    DocumentSourceSpec,
    EvalDataset,
)
from worker.ingestion.chunker import (
    ChildChunkData,
    ParentChunkData,
    StructureAwareChunker,
)
from worker.ingestion.models import Block, BlockKind
from worker.ingestion.parsers.pdf import PyMuPDFParser
from worker.ingestion.parsers.pptx import PptxParser
from worker.ingestion.parsers.url import TrafilaturaWebParser

DEFAULT_DATASET_DIR = Path(__file__).resolve().parent / "dataset"
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z]{2,}")
_HINGLISH_MARKERS_RE = re.compile(
    r"\b(?:mein|hai|hain|kitna|kitni|kitne|ka|ki|ke|aur|par|kya|kyun|kaise|nahi|"
    r"hota|hoti|hote|jata|jati|gaya|gayi|agar|jab|tab|pehle|baad|hisaab|mutabik|"
    r"bheja|lagaye|rakhi|kijiye|kaun|kin|iska|iski|iske|kuch|tak|se|ko|ne)\b",
    re.IGNORECASE,
)


def sha256_file(path: Path) -> str:
    """Compute hex SHA-256 digest for a corpus document file."""
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def normalize_ws(text: str) -> str:
    """Collapse internal whitespace runs to single spaces for cross-chunk matching."""
    return " ".join(text.split())


def load_corpus_manifest(dataset_dir: Path = DEFAULT_DATASET_DIR) -> CorpusManifest:
    """Load and validate ``corpus_manifest.json`` from ``dataset_dir``."""
    manifest_path = dataset_dir / "corpus_manifest.json"
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    return CorpusManifest.model_validate(raw)


def load_eval_dataset(
    dataset_path: Path | None = None,
    *,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
) -> EvalDataset:
    """Load and validate ``qa_pairs.json`` against ``EvalDataset`` schema."""
    target = dataset_path or (dataset_dir / "qa_pairs.json")
    raw = json.loads(target.read_text(encoding="utf-8"))
    return EvalDataset.model_validate(raw)


def parse_markdown_to_blocks(text: str, *, default_title: str = "Document") -> list[Block]:
    """Parse structured Markdown (headings, GFM tables, lists, paragraphs) into Blocks.

    Computes monotonic ``char_span`` offsets against ``"\\n\\n".join(...)`` canonical text.
    """
    raw_sections = [seg.strip() for seg in re.split(r"\n{2,}", text.strip()) if seg.strip()]
    blocks: list[Block] = []
    heading_stack: list[tuple[int, str]] = []
    char_offset = 0

    for seg in raw_sections:
        first_line = seg.splitlines()[0].strip()
        heading_match = re.match(r"^(#{1,6})\s+(.+)$", first_line)
        kind: BlockKind = "paragraph"

        if heading_match and "\n" not in seg:
            level = len(heading_match.group(1))
            title = heading_match.group(2).strip()
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, title))
            heading_path = [h for _, h in heading_stack]
            kind = "heading"
        else:
            heading_path = [h for _, h in heading_stack] if heading_stack else [default_title]
            lines = [line.strip() for line in seg.splitlines() if line.strip()]
            if len(lines) >= 2 and "|" in lines[0] and "---" in lines[1]:
                kind = "table"
            elif all(re.match(r"^([-*]|\d+\.)\s+", ln) for ln in lines):
                kind = "list"

        start = char_offset
        end = start + len(seg)
        blocks.append(
            Block(
                text=seg,
                kind=kind,
                heading_path=heading_path,
                char_span=(start, end),
            )
        )
        char_offset = end + 2

    return blocks


def parse_transcript_json_to_blocks(raw_json: str, *, default_title: str = "Transcript") -> list[Block]:
    """Parse structured timestamped transcript JSON into ``Block(kind="transcript")`` items."""
    payload: dict[str, Any] = json.loads(raw_json)
    title = str(payload.get("title") or default_title)
    segments = payload.get("segments", [])
    blocks: list[Block] = []
    char_offset = 0

    for idx, seg in enumerate(segments, start=1):
        speaker = str(seg.get("speaker") or "Speaker")
        topic = str(seg.get("topic") or "Discussion")
        start_sec = float(seg["start_sec"])
        end_sec = float(seg["end_sec"])
        body = str(seg["text"]).strip()
        formatted = f"[{start_sec:06.1f}s-{end_sec:06.1f}s] {speaker}: {body}"

        start = char_offset
        end = start + len(formatted)
        blocks.append(
            Block(
                text=formatted,
                kind="transcript",
                heading_path=[title, topic],
                page=idx,
                char_span=(start, end),
                time_span=(start_sec, end_sec),
            )
        )
        char_offset = end + 2

    return blocks


def extract_document_blocks(
    doc_spec: DocumentSourceSpec,
    dataset_dir: Path = DEFAULT_DATASET_DIR,
) -> list[Block]:
    """Extract normalized ``Block`` objects using the codebase's real format parsers."""
    file_path = dataset_dir / doc_spec.relative_path
    if not file_path.exists():
        raise FileNotFoundError(f"Missing corpus file for {doc_spec.doc_id}: {file_path}")

    if doc_spec.source_type == "pdf":
        return PyMuPDFParser().parse(str(file_path))
    if doc_spec.source_type == "pptx":
        return PptxParser().parse(str(file_path))
    if doc_spec.source_type == "html":
        return TrafilaturaWebParser().parse(str(file_path))
    if doc_spec.source_type == "markdown":
        return parse_markdown_to_blocks(
            file_path.read_text(encoding="utf-8"),
            default_title=doc_spec.title,
        )
    if doc_spec.source_type == "transcript":
        return parse_transcript_json_to_blocks(
            file_path.read_text(encoding="utf-8"),
            default_title=doc_spec.title,
        )
    raise ValueError(f"Unsupported source_type: {doc_spec.source_type}")


def build_canonical_text(blocks: list[Block]) -> str:
    """Reconstruct canonical text aligned with block ``char_span`` and chunkers."""
    return "\n\n".join(b.text.strip() for b in blocks if b.text.strip())


def quote_matches(quote: str, haystack: str) -> bool:
    """Return True when ``quote`` matches ``haystack`` verbatim or modulo whitespace."""
    if quote in haystack:
        return True
    return normalize_ws(quote) in normalize_ws(haystack)


def validate_dataset_integrity(
    dataset_dir: Path = DEFAULT_DATASET_DIR,
    *,
    dataset_filename: str = "qa_pairs.json",
    verify_chunks: bool = True,
    min_total_cases: int = 100,
) -> DatasetValidationReport:
    """Validate manifest checksums, QA schemas, verbatim quotes, and chunk preservation."""
    errors: list[str] = []
    warnings: list[str] = []

    manifest = load_corpus_manifest(dataset_dir)
    dataset = load_eval_dataset(dataset_dir / dataset_filename, dataset_dir=dataset_dir)
    stats = dataset.compute_statistics()

    if stats.total_cases < min_total_cases:
        errors.append(
            f"Dataset has {stats.total_cases} cases; minimum required is {min_total_cases}"
        )

    # Check required language & answerability coverage
    for required_lang in ("en", "hi", "mixed"):
        if stats.by_language.get(required_lang, 0) < 20:
            errors.append(
                f"Language '{required_lang}' has {stats.by_language.get(required_lang, 0)} "
                "cases; expected >= 20"
            )
    if stats.unanswerable_cases < 20:
        errors.append(
            f"Unanswerable subset has {stats.unanswerable_cases} cases; expected >= 20"
        )

    chunker = StructureAwareChunker() if verify_chunks else None
    doc_texts: dict[str, str] = {}
    doc_blocks: dict[str, list[Block]] = {}
    doc_parents: dict[str, list[ParentChunkData]] = {}
    doc_children: dict[str, list[ChildChunkData]] = {}
    total_parents = 0
    total_children = 0

    for doc in manifest.documents:
        file_path = dataset_dir / doc.relative_path
        if not file_path.exists():
            errors.append(f"Missing corpus file: {doc.relative_path}")
            continue
        actual_sha = sha256_file(file_path)
        if actual_sha != doc.sha256:
            errors.append(
                f"SHA-256 mismatch for {doc.doc_id} ({doc.relative_path}): "
                f"expected {doc.sha256}, got {actual_sha}"
            )

        blocks = extract_document_blocks(doc, dataset_dir)
        if not blocks:
            errors.append(f"Parser returned 0 blocks for {doc.doc_id}")
            continue
        doc_blocks[doc.doc_id] = blocks
        doc_texts[doc.doc_id] = build_canonical_text(blocks)

        if chunker is not None:
            parents, children = chunker.chunk(blocks, source_title=doc.title)
            if not parents or not children:
                errors.append(f"Chunker produced empty chunks for {doc.doc_id}")
            doc_parents[doc.doc_id] = parents
            doc_children[doc.doc_id] = children
            total_parents += len(parents)
            total_children += len(children)

    valid_doc_ids = {doc.doc_id for doc in manifest.documents}

    for case in dataset.cases:
        # Language script checks
        if case.language == "hi" and not _DEVANAGARI_RE.search(case.question):
            errors.append(f"{case.id}: language='hi' question lacks Devanagari script")
        if case.language == "mixed":
            has_dev = bool(_DEVANAGARI_RE.search(case.question))
            has_latin = bool(_LATIN_WORD_RE.search(case.question))
            has_hinglish = bool(_HINGLISH_MARKERS_RE.search(case.question))
            if not (has_latin and (has_dev or has_hinglish)):
                errors.append(f"{case.id}: language='mixed' lacks multilingual/code-switched markers")

        if case.source_ids_filter is not None:
            for sid in case.source_ids_filter:
                if sid not in valid_doc_ids:
                    errors.append(f"{case.id}: unknown source_ids_filter doc_id={sid!r}")

        for d_id in case.distractor_doc_ids:
            if d_id not in valid_doc_ids:
                errors.append(f"{case.id}: unknown distractor_doc_id={d_id!r}")

        for idx, ev in enumerate(case.gold_evidence):
            if ev.doc_id not in valid_doc_ids:
                errors.append(f"{case.id}: gold_evidence[{idx}] unknown doc_id={ev.doc_id!r}")
                continue

            canonical = doc_texts.get(ev.doc_id, "")
            if not quote_matches(ev.exact_quote, canonical):
                errors.append(
                    f"{case.id}: gold_evidence[{idx}] exact_quote not found in {ev.doc_id}: "
                    f"{ev.exact_quote[:80]!r}"
                )
                continue

            if ev.page_number is not None:
                matching_pages = [
                    b for b in doc_blocks.get(ev.doc_id, [])
                    if b.page == ev.page_number and quote_matches(ev.exact_quote, b.text)
                ]
                if not matching_pages:
                    errors.append(
                        f"{case.id}: gold_evidence[{idx}] quote not on page {ev.page_number} "
                        f"of {ev.doc_id}"
                    )

            if ev.timestamp_start is not None and ev.timestamp_end is not None:
                matching_ts = [
                    b for b in doc_blocks.get(ev.doc_id, [])
                    if b.time_span is not None
                    and b.time_span[0] <= ev.timestamp_start + 0.01
                    and b.time_span[1] >= ev.timestamp_end - 0.01
                    and quote_matches(ev.exact_quote, b.text)
                ]
                if not matching_ts:
                    errors.append(
                        f"{case.id}: gold_evidence[{idx}] timestamp span "
                        f"[{ev.timestamp_start}, {ev.timestamp_end}] mismatch in {ev.doc_id}"
                    )

            if verify_chunks:
                parents = doc_parents.get(ev.doc_id, [])
                children = doc_children.get(ev.doc_id, [])
                if not any(quote_matches(ev.exact_quote, p.text) for p in parents):
                    errors.append(
                        f"{case.id}: gold_evidence[{idx}] quote missing from parent chunks "
                        f"of {ev.doc_id}"
                    )
                if not any(quote_matches(ev.exact_quote, c.text) for c in children):
                    errors.append(
                        f"{case.id}: gold_evidence[{idx}] quote missing from child chunks "
                        f"of {ev.doc_id}"
                    )

    return DatasetValidationReport(
        valid=len(errors) == 0,
        dataset_version=dataset.version,
        corpus_version=manifest.version,
        document_count=len(manifest.documents),
        total_parent_chunks=total_parents,
        total_child_chunks=total_children,
        statistics=stats,
        errors=errors,
        warnings=warnings,
    )
