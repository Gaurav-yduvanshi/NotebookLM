"""
apps/api/app/studio/reducers.py
===============================
Structured Pydantic reducers for Studio Artifact generation (Executive Summary & FAQ).

Implements the Reduce phase of the Cached Map-Reduce Studio pipeline (WP 4.2).
Retrieves precomputed `map_summary` JSONB objects from selected sources and
synthesizes unified, cross-document artifacts via LLMGateway with strict JSON schemas.

Features:
- Strict Pydantic v2 schemas: ExecutiveSummaryArtifact and FAQArtifact.
- Structured prompting instructing the LLM to synthesize across multiple sources.
- Resilient extractive fallback: if the LLM gateway fails, times out, or returns
  invalid JSON, heuristic synthesis grounds the output in existing map_summaries
  so artifact generation NEVER fails.
- Precise token accounting using tiktoken / heuristic word counter.
"""
from __future__ import annotations

import functools
import json
import re
from typing import Any, Sequence

from pydantic import BaseModel, Field
import structlog

log = structlog.get_logger(__name__)


# ── Token Counting Utility ───────────────────────────────────────────────────

try:
    import tiktoken
except ImportError:  # pragma: no cover
    tiktoken = None  # type: ignore[assignment]


@functools.lru_cache(maxsize=4)
def _get_tokenizer(model_or_encoding: str = "cl100k_base") -> Any:
    if tiktoken is None:
        return None
    try:
        return tiktoken.get_encoding("cl100k_base")
    except Exception:
        return None


def count_tokens(text: str) -> int:
    """Count tokens using tiktoken cl100k_base if available; falls back to words * 1.15."""
    if not text:
        return 0
    enc = _get_tokenizer()
    if enc is not None:
        try:
            return len(enc.encode(text, disallowed_special=()))
        except Exception:
            pass
    words = re.findall(r"\w+|[^\w\s]", text, re.UNICODE)
    return max(1, int(len(words) * 1.15))


# ── Clean JSON Helper ─────────────────────────────────────────────────────────

def _clean_json_text(raw_text: str) -> str:
    """Strip markdown code fences and extraneous whitespace from LLM output."""
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
        text = text.strip()

    # Find outermost JSON object delimiters
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        text = text[first_brace : last_brace + 1]

    return text


def _extract_source_info(source: Any) -> dict[str, Any]:
    """Extract standard source metadata and map_summary dict from ORM or dict object."""
    sid = str(getattr(source, "id", None) or (source.get("id") if isinstance(source, dict) else "unknown"))
    title = str(getattr(source, "title", None) or (source.get("title") if isinstance(source, dict) else "Untitled Source"))
    map_sum = getattr(source, "map_summary", None) or (source.get("map_summary") if isinstance(source, dict) else None)

    if not isinstance(map_sum, dict):
        map_sum = {}

    return {
        "id": sid,
        "title": title,
        "thesis": map_sum.get("thesis", f"Synthesized findings from {title}"),
        "themes": map_sum.get("themes", []),
        "entities": map_sum.get("entities", []),
        "key_points": map_sum.get("key_points", []),
        "summary": map_sum.get("summary", ""),
    }


# ─────────────────────────────────────────────────────────────────────────────
# 1. EXECUTIVE SUMMARY PYDANTIC SCHEMAS
# ─────────────────────────────────────────────────────────────────────────────

class ExecutiveSummaryTheme(BaseModel):
    """Deep-dive thematic domain across one or more sources."""
    theme: str = Field(description="Name or title of the thematic domain")
    summary: str = Field(description="Synthetic narrative analysis of this theme across sources")
    bullet_points: list[str] = Field(
        default_factory=list,
        description="Detailed factual findings, metrics, and key arguments under this theme",
    )
    source_titles: list[str] = Field(
        default_factory=list,
        description="Titles of sources that contributed to this theme",
    )


class SourceAttribution(BaseModel):
    """Source-level attribution for cross-document synthesis."""
    source_id: str = Field(description="UUID of the referenced source")
    title: str = Field(description="Document or media title")
    contribution: str = Field(description="Summary of key contribution or role in the artifact")


class ExecutiveSummaryArtifact(BaseModel):
    """
    Structured Pydantic schema for an Executive Summary Studio artifact.
    Synthesizes multiple sources into an authoritative, executive-ready brief.
    """
    title: str = Field(
        default="Executive Summary",
        description="Executive title of the synthesized report",
    )
    executive_overview: str = Field(
        description="High-level narrative synthesis combining the theses and findings across all sources (~150-300 words)",
    )
    key_takeaways: list[str] = Field(
        default_factory=list,
        description="Prioritized high-impact strategic takeaways (4 to 8 bullet points)",
    )
    themes: list[ExecutiveSummaryTheme] = Field(
        default_factory=list,
        description="Detailed thematic breakdowns synthesizing cross-document evidence (3 to 6 themes)",
    )
    entities: list[str] = Field(
        default_factory=list,
        description="Key systems, technologies, institutions, or individuals mentioned across sources",
    )
    source_attributions: list[SourceAttribution] = Field(
        default_factory=list,
        description="Attribution mapping describing each source's specific contribution",
    )
    token_count: int = Field(
        default=0,
        description="Total estimated token count of the generated artifact content",
    )


# ─────────────────────────────────────────────────────────────────────────────
# 2. FAQ PYDANTIC SCHEMAS
# ─────────────────────────────────────────────────────────────────────────────

class FAQItem(BaseModel):
    """A single curated Q&A pair grounded in source material."""
    question: str = Field(description="Clear, inquisitive question addressing a key topic")
    answer: str = Field(description="Authoritative, factual, well-explained answer synthesized from sources")
    category: str = Field(
        default="General",
        description="Thematic category or domain (e.g. Architecture, Security, Operations, Methodology)",
    )
    source_titles: list[str] = Field(
        default_factory=list,
        description="Titles of sources that provide evidence or context for this answer",
    )


class FAQArtifact(BaseModel):
    """
    Structured Pydantic schema for a Frequently Asked Questions (FAQ) Studio artifact.
    Curates high-value Q&As across all selected sources.
    """
    title: str = Field(
        default="Frequently Asked Questions",
        description="Title of the FAQ document",
    )
    overview: str = Field(
        description="Brief introductory overview outlining the scope and themes covered in the FAQ",
    )
    faqs: list[FAQItem] = Field(
        default_factory=list,
        description="Curated collection of frequently asked questions with grounded answers (5 to 10 items)",
    )
    total_questions: int = Field(
        default=0,
        description="Total number of FAQ items generated",
    )
    token_count: int = Field(
        default=0,
        description="Total estimated token count of the generated FAQ artifact content",
    )


# ─────────────────────────────────────────────────────────────────────────────
# 3. EXECUTIVE SUMMARY REDUCER
# ─────────────────────────────────────────────────────────────────────────────

EXECUTIVE_SUMMARY_SYSTEM_PROMPT = (
    "You are a principal research director and executive knowledge synthesizer. "
    "Your objective is to read precomputed source map summaries and perform a comprehensive "
    "Reduce-phase synthesis, producing an authoritative, unified Executive Summary. "
    "You must return ONLY a strictly valid JSON object matching the requested schema. "
    "Do NOT wrap the output in markdown code fences (```json ... ```) or include conversational commentary."
)


class ExecutiveSummaryReducer:
    """
    Reduce-phase synthesizer for Executive Summary artifacts.
    Consumes precomputed `map_summary` objects from multiple sources and produces
    a structured `ExecutiveSummaryArtifact`.
    """

    def __init__(self, gateway: Any | None = None) -> None:
        self._gateway = gateway

    def _get_gateway(self) -> Any:
        if self._gateway is None:
            from app.llm.gateway import LLMGateway
            self._gateway = LLMGateway()
        return self._gateway

    def _build_context(self, sources: Sequence[Any]) -> tuple[str, list[dict[str, Any]]]:
        """Format source map summaries into structured XML-delimited prompt context."""
        extracted: list[dict[str, Any]] = [_extract_source_info(s) for s in sources]
        context_blocks: list[str] = []

        for s in extracted:
            themes_str = ", ".join(s["themes"]) if s["themes"] else "General"
            entities_str = ", ".join(s["entities"]) if s["entities"] else "None listed"
            key_pts_str = "\n".join(f"  - {kp}" for kp in s["key_points"]) if s["key_points"] else "  - No bullet points available"

            block = (
                f'<source id="{s["id"]}" title="{s["title"]}">\n'
                f'  <thesis>{s["thesis"]}</thesis>\n'
                f'  <themes>{themes_str}</themes>\n'
                f'  <entities>{entities_str}</entities>\n'
                f'  <key_points>\n{key_pts_str}\n  </key_points>\n'
                f'  <summary>{s["summary"]}</summary>\n'
                f'</source>'
            )
            context_blocks.append(block)

        return "\n\n".join(context_blocks), extracted

    def _build_user_prompt(self, context_str: str, source_titles: list[str]) -> str:
        titles_str = ", ".join(f'"{t}"' for t in source_titles)
        return (
            f"Sources included in this synthesis ({len(source_titles)}):\n"
            f"{titles_str}\n\n"
            f"Precomputed Source Summaries:\n"
            f"========================================\n"
            f"{context_str}\n"
            f"========================================\n\n"
            "Please synthesize across all provided sources and generate an Executive Summary JSON object matching this schema:\n"
            "{\n"
            '  "title": "<Authoritative document title synthesizing the corpus>",\n'
            '  "executive_overview": "<Comprehensive multi-paragraph synthesis across all sources, highlighting common objectives, tensions, and overarching findings (~200-350 tokens)>",\n'
            '  "key_takeaways": ["<Takeaway 1>", "<Takeaway 2>", "... (4 to 8 high-impact strategic takeaways)"],\n'
            '  "themes": [\n'
            "    {\n"
            '      "theme": "<Thematic Domain Title>",\n'
            '      "summary": "<In-depth cross-source thematic analysis>",\n'
            '      "bullet_points": ["<Factual point 1>", "<Factual point 2>", "..."],\n'
            '      "source_titles": ["<Source Title A>", "..."]\n'
            "    }\n"
            "  ],\n"
            '  "entities": ["<Entity 1>", "<Entity 2>", "... (Key cross-cutting entities/technologies)"],\n'
            '  "source_attributions": [\n'
            "    {\n"
            '      "source_id": "<UUID of source>",\n'
            '      "title": "<Source Title>",\n'
            '      "contribution": "<Summary of how this source contributed to the overall analysis>"\n'
            "    }\n"
            "  ]\n"
            "}\n\n"
            "Constraints:\n"
            "- Connect insights across sources rather than merely summarizing each source in isolation.\n"
            "- Ensure all themes map to the actual topics discussed.\n"
            "- Return strictly valid JSON with no markdown formatting."
        )

    def _generate_fallback(self, extracted: list[dict[str, Any]]) -> ExecutiveSummaryArtifact:
        """
        Extractive heuristic reducer.
        Guarantees high availability by synthesizing directly from precomputed map_summaries
        if the LLM provider fails, times out, or produces invalid output.
        """
        if not extracted:
            return ExecutiveSummaryArtifact(
                title="Executive Summary",
                executive_overview="No source documents were provided for executive synthesis.",
                key_takeaways=["No sources available."],
                themes=[],
                entities=[],
                source_attributions=[],
                token_count=10,
            )

        titles = [s["title"] for s in extracted]
        doc_label = f"{titles[0]} and {len(titles)-1} other source(s)" if len(titles) > 1 else titles[0]
        title = f"Executive Summary: {doc_label}"

        # Combine theses and summaries into overview
        overview_parts = [f"This executive synthesis analyzes {len(extracted)} source(s): {', '.join(titles)}."]
        for s in extracted:
            if s["thesis"]:
                overview_parts.append(f"Regarding {s['title']}, {s['thesis']}")
            elif s["summary"]:
                overview_parts.append(s["summary"][:200].strip() + "...")
        overview = " ".join(overview_parts)

        # Merge key points
        key_takeaways: list[str] = []
        for s in extracted:
            for kp in s["key_points"]:
                if kp not in key_takeaways:
                    key_takeaways.append(kp)
                if len(key_takeaways) >= 8:
                    break
            if len(key_takeaways) >= 8:
                break
        if not key_takeaways:
            key_takeaways = [f"Synthesized comprehensive material from {', '.join(titles)}."]

        # Aggregate themes
        theme_map: dict[str, list[dict[str, Any]]] = {}
        for s in extracted:
            for th in s["themes"]:
                th_clean = th.strip()
                if th_clean not in theme_map:
                    theme_map[th_clean] = []
                theme_map[th_clean].append(s)

        themes: list[ExecutiveSummaryTheme] = []
        for th_name, th_sources in list(theme_map.items())[:5]:
            th_titles = [ts["title"] for ts in th_sources]
            pts: list[str] = []
            for ts in th_sources:
                pts.extend(ts["key_points"][:2])
            themes.append(
                ExecutiveSummaryTheme(
                    theme=th_name,
                    summary=f"Analysis of {th_name} as detailed across {', '.join(th_titles)}.",
                    bullet_points=pts[:4] if pts else [f"Domain observations regarding {th_name}."],
                    source_titles=th_titles,
                )
            )

        # If no specific themes were grouped, build a default theme
        if not themes:
            themes = [
                ExecutiveSummaryTheme(
                    theme="Core Corpus Findings",
                    summary=f"Synthesized primary evidence and methodology from {', '.join(titles)}.",
                    bullet_points=key_takeaways[:4],
                    source_titles=titles,
                )
            ]

        # Aggregate entities
        all_entities: list[str] = []
        for s in extracted:
            for ent in s["entities"]:
                if ent not in all_entities:
                    all_entities.append(ent)
                if len(all_entities) >= 15:
                    break

        # Source attributions
        attributions: list[SourceAttribution] = []
        for s in extracted:
            attributions.append(
                SourceAttribution(
                    source_id=s["id"],
                    title=s["title"],
                    contribution=s["thesis"] or f"Contributed {len(s['key_points'])} key analytical points.",
                )
            )

        raw_dump = f"{title} {overview} {' '.join(key_takeaways)}"
        toks = count_tokens(raw_dump)

        return ExecutiveSummaryArtifact(
            title=title,
            executive_overview=overview,
            key_takeaways=key_takeaways,
            themes=themes,
            entities=all_entities,
            source_attributions=attributions,
            token_count=toks,
        )

    async def reduce(self, sources: Sequence[Any]) -> ExecutiveSummaryArtifact:
        """
        Execute Reduce phase to produce an Executive Summary across selected sources.

        1. Extracts and structures map_summaries from all sources.
        2. Queries LLMGateway for structured JSON synthesis.
        3. Validates against ExecutiveSummaryArtifact Pydantic model.
        4. Seamlessly falls back to heuristic extractive synthesis upon any failure.
        """
        if not sources:
            return self._generate_fallback([])

        context_str, extracted = self._build_context(sources)
        source_titles = [s["title"] for s in extracted]

        user_prompt = self._build_user_prompt(context_str, source_titles)
        messages = [
            {"role": "system", "content": EXECUTIVE_SUMMARY_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        try:
            gateway = self._get_gateway()
            response = await gateway.complete(
                messages,
                temperature=0.2,
                max_tokens=3000,
            )
            cleaned = _clean_json_text(response.text)
            parsed_dict = json.loads(cleaned)

            if "source_attributions" not in parsed_dict or not parsed_dict["source_attributions"]:
                parsed_dict["source_attributions"] = [
                    {
                        "source_id": s["id"],
                        "title": s["title"],
                        "contribution": s["thesis"],
                    }
                    for s in extracted
                ]

            artifact = ExecutiveSummaryArtifact.model_validate(parsed_dict)
            if not artifact.token_count:
                artifact.token_count = count_tokens(response.text)

            log.info(
                "executive_summary_reducer.complete",
                title=artifact.title,
                source_count=len(sources),
                themes_count=len(artifact.themes),
                token_count=artifact.token_count,
            )
            return artifact

        except Exception as exc:
            log.warning(
                "executive_summary_reducer.fallback",
                reason=str(exc),
                source_count=len(sources),
            )
            return self._generate_fallback(extracted)


# ─────────────────────────────────────────────────────────────────────────────
# 4. FAQ REDUCER
# ─────────────────────────────────────────────────────────────────────────────

FAQ_SYSTEM_PROMPT = (
    "You are a principal technical educator and knowledge architect. "
    "Your objective is to read precomputed source map summaries and perform a comprehensive "
    "Reduce-phase synthesis, curating a high-value Frequently Asked Questions (FAQ) guide. "
    "Each FAQ pair must address an insightful question that stakeholders, engineers, or researchers would ask. "
    "You must return ONLY a strictly valid JSON object matching the requested schema. "
    "Do NOT wrap the output in markdown code fences (```json ... ```) or include conversational commentary."
)


class FAQReducer:
    """
    Reduce-phase synthesizer for FAQ artifacts.
    Consumes precomputed `map_summary` objects from multiple sources and produces
    a structured `FAQArtifact`.
    """

    def __init__(self, gateway: Any | None = None) -> None:
        self._gateway = gateway

    def _get_gateway(self) -> Any:
        if self._gateway is None:
            from app.llm.gateway import LLMGateway
            self._gateway = LLMGateway()
        return self._gateway

    def _build_context(self, sources: Sequence[Any]) -> tuple[str, list[dict[str, Any]]]:
        """Format source map summaries into structured XML-delimited prompt context."""
        extracted: list[dict[str, Any]] = [_extract_source_info(s) for s in sources]
        context_blocks: list[str] = []

        for s in extracted:
            themes_str = ", ".join(s["themes"]) if s["themes"] else "General"
            key_pts_str = "\n".join(f"  - {kp}" for kp in s["key_points"]) if s["key_points"] else "  - No bullet points available"

            block = (
                f'<source id="{s["id"]}" title="{s["title"]}">\n'
                f'  <thesis>{s["thesis"]}</thesis>\n'
                f'  <themes>{themes_str}</themes>\n'
                f'  <key_points>\n{key_pts_str}\n  </key_points>\n'
                f'  <summary>{s["summary"]}</summary>\n'
                f'</source>'
            )
            context_blocks.append(block)

        return "\n\n".join(context_blocks), extracted

    def _build_user_prompt(self, context_str: str, source_titles: list[str]) -> str:
        titles_str = ", ".join(f'"{t}"' for t in source_titles)
        return (
            f"Sources included in this FAQ synthesis ({len(source_titles)}):\n"
            f"{titles_str}\n\n"
            f"Precomputed Source Summaries:\n"
            f"========================================\n"
            f"{context_str}\n"
            f"========================================\n\n"
            "Please generate a comprehensive, grounded Frequently Asked Questions (FAQ) guide JSON object matching this schema:\n"
            "{\n"
            '  "title": "<FAQ Title synthesizing the topic or corpus>",\n'
            '  "overview": "<Brief introduction explaining what aspects this FAQ clarifies (~50-100 words)>",\n'
            '  "faqs": [\n'
            "    {\n"
            '      "question": "<Inquisitive, realistic question>",\n'
            '      "answer": "<Thorough, factual, well-explained answer synthesized directly from source evidence>",\n'
            '      "category": "<Category e.g. Architecture, Operations, Core Mechanics, Methodology, Security>",\n'
            '      "source_titles": ["<Source Title 1>", "..."]\n'
            "    }\n"
            "  ]\n"
            "}\n\n"
            "Constraints:\n"
            "- Generate between 6 and 10 high-value questions covering all provided sources.\n"
            "- Avoid superficial or obvious tautological questions; focus on technical mechanisms, principles, trade-offs, and outcomes.\n"
            "- Categorize each question logically.\n"
            "- Return strictly valid JSON with no markdown formatting."
        )

    def _generate_fallback(self, extracted: list[dict[str, Any]]) -> FAQArtifact:
        """
        Extractive heuristic reducer for FAQs.
        Synthesizes high-quality Q&A pairs directly from key points and theses if the LLM fails.
        """
        if not extracted:
            return FAQArtifact(
                title="Frequently Asked Questions",
                overview="No source documents were available for FAQ generation.",
                faqs=[],
                total_questions=0,
                token_count=10,
            )

        titles = [s["title"] for s in extracted]
        doc_label = f"{titles[0]} and {len(titles)-1} other source(s)" if len(titles) > 1 else titles[0]
        title = f"Frequently Asked Questions: {doc_label}"
        overview = (
            f"This FAQ guide addresses core concepts, methodology, and key operational takeaways "
            f"documented across {len(extracted)} source(s): {', '.join(titles)}."
        )

        faq_items: list[FAQItem] = []

        # 1. Generate thesis question per source
        for s in extracted:
            cat = s["themes"][0] if s["themes"] else "Core Objectives"
            faq_items.append(
                FAQItem(
                    question=f"What is the primary thesis or focus of {s['title']}?",
                    answer=f"{s['thesis']} {s['summary'][:250].strip()}" if s['summary'] else s['thesis'],
                    category=cat,
                    source_titles=[s["title"]],
                )
            )

        # 2. Generate questions from key points
        for s in extracted:
            for idx, kp in enumerate(s["key_points"][:3]):
                cat = s["themes"][min(idx + 1, len(s["themes"]) - 1)] if s["themes"] else "Technical Details"
                faq_items.append(
                    FAQItem(
                        question=f"What are the key technical findings regarding {kp[:40].rstrip('.')} in {s['title']}?",
                        answer=kp,
                        category=cat,
                        source_titles=[s["title"]],
                    )
                )
                if len(faq_items) >= 8:
                    break
            if len(faq_items) >= 8:
                break

        raw_dump = f"{title} {overview} " + " ".join(f"{f.question} {f.answer}" for f in faq_items)
        toks = count_tokens(raw_dump)

        return FAQArtifact(
            title=title,
            overview=overview,
            faqs=faq_items,
            total_questions=len(faq_items),
            token_count=toks,
        )

    async def reduce(self, sources: Sequence[Any]) -> FAQArtifact:
        """
        Execute Reduce phase to produce an FAQ document across selected sources.

        1. Extracts and structures map_summaries from all sources.
        2. Queries LLMGateway for structured JSON FAQ generation.
        3. Validates against FAQArtifact Pydantic model.
        4. Seamlessly falls back to heuristic extractive FAQ synthesis upon any failure.
        """
        if not sources:
            return self._generate_fallback([])

        context_str, extracted = self._build_context(sources)
        source_titles = [s["title"] for s in extracted]

        user_prompt = self._build_user_prompt(context_str, source_titles)
        messages = [
            {"role": "system", "content": FAQ_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        try:
            gateway = self._get_gateway()
            response = await gateway.complete(
                messages,
                temperature=0.2,
                max_tokens=3000,
            )
            cleaned = _clean_json_text(response.text)
            parsed_dict = json.loads(cleaned)

            artifact = FAQArtifact.model_validate(parsed_dict)
            artifact.total_questions = len(artifact.faqs)
            if not artifact.token_count:
                artifact.token_count = count_tokens(response.text)

            log.info(
                "faq_reducer.complete",
                title=artifact.title,
                source_count=len(sources),
                faqs_count=len(artifact.faqs),
                token_count=artifact.token_count,
            )
            return artifact

        except Exception as exc:
            log.warning(
                "faq_reducer.fallback",
                reason=str(exc),
                source_count=len(sources),
            )
            return self._generate_fallback(extracted)
