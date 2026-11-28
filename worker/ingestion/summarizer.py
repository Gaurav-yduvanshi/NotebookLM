"""
worker/ingestion/summarizer.py
==============================
Per-source map summary generator for the document ingestion chord finalizer.

Precomputes a structured ~400-token summary stored on `sources.map_summary` (JSONB)
in PostgreSQL. Serves as the Map phase of the Map-Reduce Studio pipeline (WP 4.1),
enabling single-step Reduce operations for Studio artifacts (Summary, FAQ, Study Guide,
Timeline, and Two-Host Audio Overview scripts).

Features:
- Bounded document excerpt sampling respecting context budgets (up to 8,000 tokens).
- Provider-agnostic LLM completion via LLMGateway (OpenAI, NVIDIA, Cohere, Ollama).
- Strict Pydantic JSON schema validation (thesis, themes, entities, key_points, summary).
- Resilient extractive fallback using actual source chunks when LLM is unavailable or fails.
- Direct token budget tracking via `worker.ingestion.tokens.count_tokens`.
"""
from __future__ import annotations

import json
import re
from typing import Any, Sequence

from pydantic import BaseModel, Field
import structlog

from app.core.prompt_security import (
    UNTRUSTED_DATA_SECURITY_DIRECTIVE,
    escape_xml_attr,
    inspect_prompt_injection_signals,
    sanitize_untrusted_text,
)
from worker.ingestion.tokens import count_tokens

log = structlog.get_logger(__name__)

# Target summary token budget per specification
TARGET_SUMMARY_TOKENS = 400
MAX_SUMMARY_TOKENS = 550
MAX_INPUT_EXCERPT_TOKENS = 8000


class MapSummary(BaseModel):
    """
    Structured 400-token per-source summary stored in `sources.map_summary`.

    Used as cached Map representation for Studio artifact generators.
    """
    title: str = Field(description="Document or source title")
    thesis: str = Field(
        description="Core thesis or 1-2 sentence central premise (~30-50 tokens)"
    )
    themes: list[str] = Field(
        default_factory=list,
        description="Major thematic topics or sections covered in the source",
    )
    entities: list[str] = Field(
        default_factory=list,
        description="Key entities, technologies, systems, or organizations mentioned",
    )
    key_points: list[str] = Field(
        default_factory=list,
        description="Core bulleted takeaways capturing the factual essence of the source",
    )
    summary: str = Field(
        description="Dense, factual executive summary targeting ~400 tokens"
    )
    token_count: int = Field(
        default=0,
        description="Actual token count of the generated summary field",
    )
    total_chunks: int = Field(
        default=0,
        description="Total parent/child chunks indexed for this source",
    )


MAP_SUMMARY_SYSTEM_PROMPT = (
    "You are an expert research analyst and knowledge synthesizer. "
    "Your task is to generate a structured, highly factual, and dense ~400-token per-source "
    "map summary for document synthesis and Studio artifact generation. "
    "You must return ONLY a strictly valid JSON object matching the requested schema. "
    "Do NOT wrap the output in markdown code fences (```json ... ```) or include "
    "conversational commentary.\n"
    f"{UNTRUSTED_DATA_SECURITY_DIRECTIVE}"
)


def _clean_json_text(raw_text: str) -> str:
    """Strip markdown code fences and extraneous whitespace from LLM output."""
    text = raw_text.strip()
    # Strip markdown code blocks if present
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
        text = text.strip()

    # Find outermost JSON object delimiters if extra text exists
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        text = text[first_brace : last_brace + 1]

    return text


def build_bounded_document_excerpt(
    chunks: Sequence[Any],
    max_tokens: int = MAX_INPUT_EXCERPT_TOKENS,
) -> str:
    """
    Construct a bounded, representative document excerpt from a sequence of parent chunks.

    If total tokens exceed `max_tokens`, strategically samples:
    - 40% budget from leading chunks (intro, abstract, background)
    - 35% budget evenly distributed across middle chunks (body sections)
    - 25% budget from trailing chunks (conclusions, findings)
    """
    if not chunks:
        return ""

    parsed_chunks: list[dict[str, Any]] = []
    total_doc_tokens = 0

    for i, c in enumerate(chunks):
        text = getattr(c, "text", None) or (c.get("text") if isinstance(c, dict) else str(c))
        sec = getattr(c, "section_path", None) or (c.get("section_path") if isinstance(c, dict) else None)
        ord_val = getattr(c, "ordinal", i) if not isinstance(c, dict) else c.get("ordinal", i)
        tok_cnt = getattr(c, "token_count", None) or (c.get("token_count") if isinstance(c, dict) else None)
        if tok_cnt is None:
            tok_cnt = count_tokens(text)

        parsed_chunks.append({
            "ordinal": ord_val,
            "section_path": sec,
            "text": text.strip(),
            "tokens": tok_cnt,
        })
        total_doc_tokens += tok_cnt

    if total_doc_tokens <= max_tokens:
        excerpts: list[str] = []
        for c in parsed_chunks:
            header = f"### [{c['section_path']}]" if c["section_path"] else "### [Section]"
            excerpts.append(f"{header}\n{c['text']}")
        return "\n\n".join(excerpts)

    # Document exceeds budget: perform bounded strategic sampling
    lead_budget = int(max_tokens * 0.40)
    tail_budget = int(max_tokens * 0.25)
    middle_budget = max_tokens - lead_budget - tail_budget

    selected_indices: set[int] = set()
    current_tokens = 0

    # 1. Lead chunks
    for i in range(len(parsed_chunks)):
        chunk_tok = parsed_chunks[i]["tokens"]
        if current_tokens + chunk_tok > lead_budget:
            break
        selected_indices.add(i)
        current_tokens += chunk_tok

    # 2. Tail chunks
    tail_tokens = 0
    for i in range(len(parsed_chunks) - 1, -1, -1):
        if i in selected_indices:
            break
        chunk_tok = parsed_chunks[i]["tokens"]
        if tail_tokens + chunk_tok > tail_budget:
            break
        selected_indices.add(i)
        tail_tokens += chunk_tok

    # 3. Middle chunks (spaced evenly across remaining unselected indices)
    remaining_indices = [
        i for i in range(len(parsed_chunks)) if i not in selected_indices
    ]
    if remaining_indices:
        mid_tokens = 0
        step = max(1, len(remaining_indices) // 10)
        for idx in remaining_indices[::step]:
            chunk_tok = parsed_chunks[idx]["tokens"]
            if mid_tokens + chunk_tok > middle_budget:
                break
            selected_indices.add(idx)
            mid_tokens += chunk_tok

    # Build final excerpt ordered by original document sequence
    ordered_indices = sorted(selected_indices)
    excerpts = []
    for idx in ordered_indices:
        c = parsed_chunks[idx]
        header = f"### [{c['section_path']}]" if c["section_path"] else "### [Section]"
        excerpts.append(f"{header}\n{c['text']}")

    return "\n\n".join(excerpts)


def _generate_extractive_fallback(
    source_title: str,
    chunks: Sequence[Any],
    total_chunks: int,
) -> MapSummary:
    """
    Generate a high-quality heuristic/extractive summary when the LLM is unavailable or fails.

    Extracts thesis, themes, entities, and key points directly from chunk texts.
    Guarantees that document ingestion never fails and produces a grounded ~400-token summary.
    """
    if not chunks:
        summary_text = (
            f"Source '{source_title}' contains no extracted text or is an empty document. "
            "No content was available for map summary synthesis."
        )
        return MapSummary(
            title=source_title,
            thesis=f"Empty or unpopulated source document: {source_title}.",
            themes=["General"],
            entities=[],
            key_points=["Document contains no extracted text chunks."],
            summary=summary_text,
            token_count=count_tokens(summary_text),
            total_chunks=total_chunks,
        )

    # Collect texts and headings
    all_texts: list[str] = []
    extracted_themes: list[str] = []
    for c in chunks:
        t = getattr(c, "text", None) or (c.get("text") if isinstance(c, dict) else str(c))
        sec = getattr(c, "section_path", None) or (c.get("section_path") if isinstance(c, dict) else None)
        if t and t.strip():
            all_texts.append(t.strip())
        if sec and sec.strip() and sec.strip() not in extracted_themes:
            extracted_themes.append(sec.strip())

    if not all_texts:
        return _generate_extractive_fallback(source_title, [], total_chunks)

    # Derive thesis from the first 1-2 sentences of leading text
    lead_paragraph = all_texts[0]
    sentences = re.split(r"(?<=[.!?])\s+", lead_paragraph)
    thesis = " ".join(sentences[:2]).strip()
    if not thesis:
        thesis = f"Synthesized knowledge corpus for {source_title}."

    # Extract themes (from section paths or chunk beginnings)
    if not extracted_themes:
        extracted_themes = ["Overview", "Core Findings", "Technical Analysis", "Summary"]
    themes = extracted_themes[:6]

    # Extract potential entities (capitalized multi-word phrases and acronyms)
    entity_candidates: set[str] = set()
    combined_sample = " ".join(all_texts[:5])
    for match in re.finditer(r"\b([A-Z][a-zA-Z0-9_]{2,}(?:\s+[A-Z][a-zA-Z0-9_]{2,})*)\b", combined_sample):
        ent = match.group(0).strip()
        if len(ent) > 2 and ent.lower() not in {"the", "this", "that", "with", "from", "chapter", "section"}:
            entity_candidates.add(ent)
            if len(entity_candidates) >= 10:
                break
    entities = sorted(list(entity_candidates))

    # Extract key points from first sentences of sampled chunks
    key_points: list[str] = []
    for t in all_texts[:8]:
        s_list = re.split(r"(?<=[.!?])\s+", t)
        for s in s_list:
            clean_s = s.strip()
            if len(clean_s) > 25 and clean_s not in key_points:
                key_points.append(clean_s)
                break
        if len(key_points) >= 6:
            break

    if not key_points:
        key_points = [
            f"Covers key concepts and operational procedures documented in {source_title}.",
            "Provides structured evidence and relevant domain methodology.",
        ]

    # Synthesize ~400-token summary by accumulating lead and key paragraphs
    summary_parts: list[str] = []
    accumulated_tokens = 0
    for t in all_texts:
        t_tokens = count_tokens(t)
        if accumulated_tokens + t_tokens > TARGET_SUMMARY_TOKENS + 50:
            # Add partial text if needed
            words = t.split()
            remaining = TARGET_SUMMARY_TOKENS - accumulated_tokens
            if remaining > 20:
                summary_parts.append(" ".join(words[: int(remaining * 1.2)]) + "...")
            break
        summary_parts.append(t)
        accumulated_tokens += t_tokens
        if accumulated_tokens >= TARGET_SUMMARY_TOKENS:
            break

    summary_str = " ".join(summary_parts).strip()
    if not summary_str:
        summary_str = thesis

    token_cnt = count_tokens(summary_str)

    return MapSummary(
        title=source_title,
        thesis=thesis,
        themes=themes,
        entities=entities,
        key_points=key_points,
        summary=summary_str,
        token_count=token_cnt,
        total_chunks=total_chunks,
    )


class SourceSummarizer:
    """
    Orchestrates per-source map summary generation using LLMGateway with fallback.

    Accepts an optional LLMGateway instance to facilitate dependency injection and testing.
    """

    def __init__(self, gateway: Any | None = None) -> None:
        self._gateway = gateway

    def _get_gateway(self) -> Any:
        if self._gateway is None:
            from app.llm.gateway import LLMGateway
            self._gateway = LLMGateway()
        return self._gateway

    def _build_user_prompt(self, source_title: str, excerpt: str) -> str:
        scan = inspect_prompt_injection_signals(
            f"{source_title}\n{excerpt}",
            surface="summarizer",
        )
        if scan.detected:
            log.warning(
                "prompt_security.summarizer_injection_signal_quarantined",
                source_title=source_title,
                risk_level=scan.risk_level,
                categories=list(scan.matched_categories),
            )
        safe_title = escape_xml_attr(source_title)
        safe_excerpt = sanitize_untrusted_text(excerpt)
        return (
            f"Document Title: {safe_title}\n\n"
            f"Below is a representative excerpt of the source document:\n"
            f'<source_document title="{safe_title}">\n'
            f"{safe_excerpt}\n"
            f"</source_document>\n\n"
            "Please analyze the excerpt and output a JSON object strictly adhering to this schema:\n"
            "{\n"
            '  "thesis": "<1-2 sentence core thesis or central objective of the source (~30-50 tokens)>",\n'
            '  "themes": ["<Major theme 1>", "<Major theme 2>", "... (3 to 6 themes)"],\n'
            '  "entities": ["<Entity 1>", "<Entity 2>", "... (5 to 12 key entities, methods, organizations, or concepts)"],\n'
            '  "key_points": ["<Key bullet point 1>", "<Key bullet point 2>", "... (4 to 8 factual takeaways)"],\n'
            '  "summary": "<Dense, highly informative executive summary synthesized from the text, targeting ~400 tokens>"\n'
            "}\n\n"
            "Constraints:\n"
            "- The 'summary' field MUST be comprehensive and approximately 350-400 tokens long.\n"
            "- Return ONLY valid JSON. No conversational wrapper or markdown code fence."
        )

    async def generate_map_summary(
        self,
        source_title: str,
        parent_chunks: Sequence[Any],
        total_chunks: int = 0,
    ) -> dict[str, Any]:
        """
        Generate a 400-token structured map summary for a single source.

        1. Builds a bounded excerpt from parent chunks.
        2. Queries LLMGateway for structured JSON completion.
        3. Validates output with `MapSummary` Pydantic model.
        4. If LLM fails, times out, or produces invalid output, falls back to
           an extractive chunk summary to guarantee ingestion completion.

        Returns:
            dict[str, Any]: Serialized `MapSummary` dict ready for `sources.map_summary` JSONB.
        """
        if not parent_chunks:
            fallback = _generate_extractive_fallback(source_title, [], total_chunks)
            return fallback.model_dump()

        excerpt = build_bounded_document_excerpt(
            parent_chunks, max_tokens=MAX_INPUT_EXCERPT_TOKENS
        )

        user_prompt = self._build_user_prompt(source_title, excerpt)
        messages = [
            {"role": "system", "content": MAP_SUMMARY_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        try:
            gateway = self._get_gateway()
            max_tokens = MAX_SUMMARY_TOKENS + 400
            if getattr(gateway, "provider_name", None) == "nvidia":
                config = getattr(gateway, "config", None)
                nvidia_max = getattr(config, "NVIDIA_MAX_TOKENS", max_tokens)
                if isinstance(nvidia_max, int):
                    max_tokens = max(max_tokens, nvidia_max)
            response = await gateway.complete(
                messages,
                temperature=0.2,
                max_tokens=max_tokens,  # Room for reasoning + JSON structure + 400-token summary
            )

            cleaned_json = _clean_json_text(response.text)
            data = json.loads(cleaned_json)

            # Ensure required keys exist
            if not isinstance(data, dict):
                raise ValueError("LLM did not return a JSON object")

            thesis = str(data.get("thesis", "")).strip()
            summary = str(data.get("summary", "")).strip()
            themes = [str(t).strip() for t in data.get("themes", []) if str(t).strip()]
            entities = [str(e).strip() for e in data.get("entities", []) if str(e).strip()]
            key_points = [str(k).strip() for k in data.get("key_points", []) if str(k).strip()]

            if not thesis or not summary:
                raise ValueError("LLM response missing required thesis or summary field")

            # Check and compute token count
            summary_token_count = count_tokens(summary)

            map_summary = MapSummary(
                title=source_title,
                thesis=thesis,
                themes=themes,
                entities=entities,
                key_points=key_points,
                summary=summary,
                token_count=summary_token_count,
                total_chunks=total_chunks,
            )

            log.info(
                "map_summary.generated_via_llm",
                source_title=source_title,
                token_count=summary_token_count,
                themes_count=len(themes),
                entities_count=len(entities),
            )
            return map_summary.model_dump()

        except Exception as exc:
            log.warning(
                "map_summary.llm_generation_failed_using_fallback",
                source_title=source_title,
                error=str(exc),
            )
            fallback = _generate_extractive_fallback(
                source_title, parent_chunks, total_chunks
            )
            return fallback.model_dump()
