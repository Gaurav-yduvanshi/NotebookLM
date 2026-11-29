"""
worker/ingestion/ocr/markdown_blocks.py
=======================================
Convert VLM-transcribed Markdown page output into structured ingestion Blocks.
"""
from __future__ import annotations

import re

from worker.ingestion.models import Block, BlockKind

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_HR_RE = re.compile(r"^\s*(?:[-*_]\s*){3,}$")
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+.+")
_TABLE_SEP_RE = re.compile(r"^\s*\|(?:\s*:?-{2,}:?\s*\|)+\s*$")
_BLANK_MARKERS = {"[blank_page]", "[blank]", "blank page", "no readable text"}


def _strip_outer_markdown_fence(text: str) -> str:
    stripped = text.strip()
    match = re.match(
        r"^```(?:markdown|md)?\s*\n(.*?)\n```\s*$",
        stripped,
        flags=re.DOTALL | re.IGNORECASE,
    )
    return match.group(1).strip() if match else stripped


def _collapse_repetition_loops(text: str, *, max_period: int = 6, min_repeats: int = 3) -> str:
    """Truncate degenerate VLM repetition loops where 1..max_period non-empty lines repeat consecutively."""
    raw_lines = text.splitlines()
    non_empty_indices = [idx for idx, line in enumerate(raw_lines) if line.strip()]
    if len(non_empty_indices) < min_repeats:
        return text

    norm_lines = [raw_lines[idx].strip() for idx in non_empty_indices]
    n = len(norm_lines)
    for start in range(n):
        for period in range(1, max_period + 1):
            if start + period * min_repeats > n:
                break
            pattern = norm_lines[start : start + period]
            repeats = 1
            pos = start + period
            while pos + period <= n and norm_lines[pos : pos + period] == pattern:
                repeats += 1
                pos += period
            if repeats >= min_repeats:
                cutoff_raw_idx = non_empty_indices[start + period - 1]
                return "\n".join(raw_lines[: cutoff_raw_idx + 1]).strip()
    return text


def _is_table_start(lines: list[str], idx: int) -> bool:
    if idx + 1 >= len(lines):
        return False
    cur = lines[idx].strip()
    nxt = lines[idx + 1].strip()
    return cur.startswith("|") and "|" in cur[1:] and bool(_TABLE_SEP_RE.match(nxt))


def _update_heading_stack(
    stack: list[tuple[int, str]],
    level: int,
    title: str,
) -> list[str]:
    clean_title = " ".join(title.split())
    while stack and stack[-1][0] >= level:
        stack.pop()
    stack.append((level, clean_title))
    return [item[1] for item in stack]


def _assign_proportional_bboxes(blocks: list[Block]) -> None:
    """Assign strictly monotonic vertical [0.04, 0.96] bands preserving reading order."""
    if not blocks:
        return
    y_min = 0.04
    y_max = 0.96
    span = y_max - y_min
    weights = [max(20, len(b.text)) for b in blocks]
    total_weight = sum(weights)

    cursor = y_min
    for idx, (block, weight) in enumerate(zip(blocks, weights)):
        if idx == len(blocks) - 1:
            y1 = y_max
        else:
            frac = weight / total_weight
            y1 = min(y_max, cursor + max(0.015, span * frac))
        block.bbox = (0.04, round(cursor, 4), 0.96, round(max(cursor + 0.005, y1), 4))
        cursor = y1


def markdown_to_blocks(
    markdown_text: str,
    page: int,
    initial_heading_stack: list[tuple[int, str]] | None = None,
) -> list[Block]:
    """
    Parse VLM-transcribed page Markdown into structured Block objects.

    Preserves heading hierarchy, GFM tables, lists, fenced/math blocks, and paragraphs.
    """
    cleaned = _collapse_repetition_loops(_strip_outer_markdown_fence(markdown_text))
    if not cleaned or cleaned.strip().lower() in _BLANK_MARKERS:
        return []

    lines = cleaned.splitlines()
    stack: list[tuple[int, str]] = list(initial_heading_stack or [])
    blocks: list[Block] = []

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()
        if not stripped or _HR_RE.match(stripped):
            i += 1
            continue

        # 1. Markdown headings (# .. ######)
        h_match = _HEADING_RE.match(stripped)
        if h_match:
            level = len(h_match.group(1))
            title = h_match.group(2).strip()
            heading_path = _update_heading_stack(stack, level, title)
            blocks.append(
                Block(
                    text=title,
                    kind="heading",
                    heading_path=heading_path,
                    page=page,
                )
            )
            i += 1
            continue

        current_path = [item[1] for item in stack]

        # 2. GFM Markdown table
        if _is_table_start(lines, i):
            table_lines = [lines[i].strip(), lines[i + 1].strip()]
            i += 2
            while i < n and lines[i].strip().startswith("|"):
                table_lines.append(lines[i].strip())
                i += 1
            blocks.append(
                Block(
                    text="\n".join(table_lines),
                    kind="table",
                    heading_path=list(current_path),
                    page=page,
                )
            )
            continue

        # 3. Fenced code block (``` ... ```) or display math block ($$ ... $$)
        if stripped.startswith("```") or stripped == "$$":
            fence = "$$" if stripped == "$$" else "```"
            fence_lines = [line.rstrip()]
            i += 1
            while i < n:
                fence_lines.append(lines[i].rstrip())
                if lines[i].strip().startswith(fence):
                    i += 1
                    break
                i += 1
            blocks.append(
                Block(
                    text="\n".join(fence_lines).strip(),
                    kind="paragraph",
                    heading_path=list(current_path),
                    page=page,
                )
            )
            continue

        # 4. Contiguous list block
        if _LIST_ITEM_RE.match(line):
            list_lines = [line.rstrip()]
            i += 1
            while i < n:
                nxt = lines[i]
                nxt_stripped = nxt.strip()
                if not nxt_stripped:
                    break
                if (
                    _HEADING_RE.match(nxt_stripped)
                    or _HR_RE.match(nxt_stripped)
                    or _is_table_start(lines, i)
                    or nxt_stripped.startswith("```")
                ):
                    break
                if _LIST_ITEM_RE.match(nxt) or nxt.startswith(("  ", "\t")):
                    list_lines.append(nxt.rstrip())
                    i += 1
                else:
                    break
            blocks.append(
                Block(
                    text="\n".join(list_lines).strip(),
                    kind="list",
                    heading_path=list(current_path),
                    page=page,
                )
            )
            continue

        # 5. Paragraph block until blank line or next structural element
        para_lines = [stripped]
        i += 1
        while i < n:
            nxt = lines[i]
            nxt_stripped = nxt.strip()
            if (
                not nxt_stripped
                or _HEADING_RE.match(nxt_stripped)
                or _HR_RE.match(nxt_stripped)
                or _is_table_start(lines, i)
                or _LIST_ITEM_RE.match(nxt)
                or nxt_stripped.startswith("```")
                or nxt_stripped == "$$"
            ):
                break
            para_lines.append(nxt_stripped)
            i += 1

        kind: BlockKind = "paragraph"
        blocks.append(
            Block(
                text="\n".join(para_lines),
                kind=kind,
                heading_path=list(current_path),
                page=page,
            )
        )

    _assign_proportional_bboxes(blocks)
    return blocks
