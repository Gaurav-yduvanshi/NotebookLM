"""
apps/api/app/studio/reducers.py
===============================
Structured Pydantic reducers for Studio Artifact generation:
- Executive Summary (kind="summary")
- FAQ (kind="faq")
- Study Guide (kind="study_guide")
- Timeline (kind="timeline")

Implements the Reduce phase of the Cached Map-Reduce Studio pipeline (WP 4.2).
Retrieves precomputed `map_summary` JSONB objects from selected sources and
synthesizes unified, cross-document artifacts via LLMGateway with strict JSON schemas
and explicit source references.

Features:
- Strict Pydantic v2 schemas with source references (`source_titles` and `source_attributions`).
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


def _resolve_max_tokens(gateway: Any, default_max_tokens: int) -> int:
    """Keep configured NVIDIA_MAX_TOKENS headroom so thinking models do not truncate JSON."""
    if getattr(gateway, "provider_name", None) == "nvidia":
        config = getattr(gateway, "config", None)
        nvidia_max = getattr(config, "NVIDIA_MAX_TOKENS", default_max_tokens)
        if isinstance(nvidia_max, int):
            return max(default_max_tokens, nvidia_max)
    return default_max_tokens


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
# COMMON ATTRIBUTION SCHEMA
# ─────────────────────────────────────────────────────────────────────────────

class SourceAttribution(BaseModel):
    """Source-level attribution for cross-document synthesis."""
    source_id: str = Field(description="UUID of the referenced source")
    title: str = Field(description="Document or media title")
    contribution: str = Field(description="Summary of key contribution or role in the artifact")


# ─────────────────────────────────────────────────────────────────────────────
# 1. EXECUTIVE SUMMARY PYDANTIC SCHEMAS & REDUCER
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


class ExecutiveSummaryArtifact(BaseModel):
    """Structured Pydantic schema for an Executive Summary Studio artifact."""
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


EXECUTIVE_SUMMARY_SYSTEM_PROMPT = (
    "You are a principal research director and executive knowledge synthesizer. "
    "Your objective is to read precomputed source map summaries and perform a comprehensive "
    "Reduce-phase synthesis, producing an authoritative, unified Executive Summary. "
    "You must return ONLY a strictly valid JSON object matching the requested schema. "
    "Do NOT wrap the output in markdown code fences (```json ... ```) or include conversational commentary."
)


class ExecutiveSummaryReducer:
    """Reduce-phase synthesizer for Executive Summary artifacts."""

    def __init__(self, gateway: Any | None = None) -> None:
        self._gateway = gateway

    def _get_gateway(self) -> Any:
        if self._gateway is None:
            from app.llm.gateway import LLMGateway
            self._gateway = LLMGateway()
        return self._gateway

    def _build_context(self, sources: Sequence[Any]) -> tuple[str, list[dict[str, Any]]]:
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
            '  "executive_overview": "<Comprehensive multi-paragraph synthesis across all sources (~200-350 tokens)>",\n'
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
            "- Return strictly valid JSON with no markdown formatting."
        )

    def _generate_fallback(self, extracted: list[dict[str, Any]]) -> ExecutiveSummaryArtifact:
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

        overview_parts = [f"This executive synthesis analyzes {len(extracted)} source(s): {', '.join(titles)}."]
        for s in extracted:
            if s["thesis"]:
                overview_parts.append(f"Regarding {s['title']}, {s['thesis']}")
            elif s["summary"]:
                overview_parts.append(s["summary"][:200].strip() + "...")
        overview = " ".join(overview_parts)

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

        if not themes:
            themes = [
                ExecutiveSummaryTheme(
                    theme="Core Corpus Findings",
                    summary=f"Synthesized primary evidence and methodology from {', '.join(titles)}.",
                    bullet_points=key_takeaways[:4],
                    source_titles=titles,
                )
            ]

        all_entities: list[str] = []
        for s in extracted:
            for ent in s["entities"]:
                if ent not in all_entities:
                    all_entities.append(ent)
                if len(all_entities) >= 15:
                    break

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
                max_tokens=_resolve_max_tokens(gateway, 3000),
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
# 2. FAQ PYDANTIC SCHEMAS & REDUCER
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
    """Structured Pydantic schema for a Frequently Asked Questions (FAQ) Studio artifact."""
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
    source_attributions: list[SourceAttribution] = Field(
        default_factory=list,
        description="Attribution mapping describing each source's specific contribution",
    )
    token_count: int = Field(
        default=0,
        description="Total estimated token count of the generated FAQ artifact content",
    )


FAQ_SYSTEM_PROMPT = (
    "You are a principal technical educator and knowledge architect. "
    "Your objective is to read precomputed source map summaries and perform a comprehensive "
    "Reduce-phase synthesis, curating a high-value Frequently Asked Questions (FAQ) guide. "
    "Each FAQ pair must address an insightful question that stakeholders, engineers, or researchers would ask. "
    "You must return ONLY a strictly valid JSON object matching the requested schema. "
    "Do NOT wrap the output in markdown code fences (```json ... ```) or include conversational commentary."
)


class FAQReducer:
    """Reduce-phase synthesizer for FAQ artifacts."""

    def __init__(self, gateway: Any | None = None) -> None:
        self._gateway = gateway

    def _get_gateway(self) -> Any:
        if self._gateway is None:
            from app.llm.gateway import LLMGateway
            self._gateway = LLMGateway()
        return self._gateway

    def _build_context(self, sources: Sequence[Any]) -> tuple[str, list[dict[str, Any]]]:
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
            "  ],\n"
            '  "source_attributions": [\n'
            "    {\n"
            '      "source_id": "<UUID of source>",\n'
            '      "title": "<Source Title>",\n'
            '      "contribution": "<Summary of contribution>"\n'
            "    }\n"
            "  ]\n"
            "}\n\n"
            "Constraints:\n"
            "- Generate between 6 and 10 high-value questions covering all provided sources.\n"
            "- Categorize each question logically.\n"
            "- Return strictly valid JSON with no markdown formatting."
        )

    def _generate_fallback(self, extracted: list[dict[str, Any]]) -> FAQArtifact:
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

        attributions = [
            SourceAttribution(
                source_id=s["id"],
                title=s["title"],
                contribution=s["thesis"] or f"Provided {len(s['key_points'])} factual takeaways.",
            )
            for s in extracted
        ]

        raw_dump = f"{title} {overview} " + " ".join(f"{f.question} {f.answer}" for f in faq_items)
        toks = count_tokens(raw_dump)

        return FAQArtifact(
            title=title,
            overview=overview,
            faqs=faq_items,
            total_questions=len(faq_items),
            source_attributions=attributions,
            token_count=toks,
        )

    async def reduce(self, sources: Sequence[Any]) -> FAQArtifact:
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
                max_tokens=_resolve_max_tokens(gateway, 3000),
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


# ─────────────────────────────────────────────────────────────────────────────
# 3. STUDY GUIDE PYDANTIC SCHEMAS & REDUCER
# ─────────────────────────────────────────────────────────────────────────────

class StudyGuideGlossaryTerm(BaseModel):
    """Important domain vocabulary or keyword with definition and source reference."""
    term: str = Field(description="Technical or conceptual term")
    definition: str = Field(description="Clear, authoritative definition grounded in source material")
    source_titles: list[str] = Field(
        default_factory=list,
        description="Source documents where this term appears or is defined",
    )


class StudyGuideConcept(BaseModel):
    """Core concept or curriculum section with detailed explanation and source references."""
    concept: str = Field(description="Name or heading of the core concept")
    explanation: str = Field(description="In-depth conceptual explanation synthesizing source material")
    key_takeaways: list[str] = Field(
        default_factory=list,
        description="Key points or operational takeaways for students/researchers",
    )
    source_titles: list[str] = Field(
        default_factory=list,
        description="Source documents supporting this concept",
    )


class StudyGuideQuizQuestion(BaseModel):
    """Assessment question with options, correct answer, and explanation."""
    question: str = Field(description="Practice or review question assessing comprehension")
    options: list[str] = Field(
        default_factory=list,
        description="Multiple-choice options (e.g. ['A) ...', 'B) ...', 'C) ...', 'D) ...']) or empty for short-answer",
    )
    correct_answer: str = Field(description="The correct answer or solution")
    explanation: str = Field(description="Detailed explanation justifying the correct answer")
    source_titles: list[str] = Field(
        default_factory=list,
        description="Source documents containing evidence for this question",
    )


class StudyGuideEssayPrompt(BaseModel):
    """Thought-provoking discussion or essay prompt for deeper learning."""
    prompt: str = Field(description="Deep synthesis or essay question evaluating cross-source trade-offs")
    guidance: str = Field(description="Guidance notes outlining key concepts and evidence to address")
    source_titles: list[str] = Field(
        default_factory=list,
        description="Relevant source documents for this prompt",
    )


class StudyGuideArtifact(BaseModel):
    """
    Structured Pydantic schema for a Study Guide Studio artifact.
    Includes glossary, core concepts, review quiz questions with explanations,
    essay prompts, and explicit source references.
    """
    title: str = Field(
        default="Comprehensive Study Guide",
        description="Title of the study guide",
    )
    overview: str = Field(
        description="Curriculum overview introducing the subject matter, objectives, and source scope",
    )
    glossary: list[StudyGuideGlossaryTerm] = Field(
        default_factory=list,
        description="Essential glossary terms and definitions with source references (5 to 12 items)",
    )
    core_concepts: list[StudyGuideConcept] = Field(
        default_factory=list,
        description="Comprehensive concept breakdowns with key takeaways and source references (3 to 6 concepts)",
    )
    quiz_questions: list[StudyGuideQuizQuestion] = Field(
        default_factory=list,
        description="Practice quiz questions with answer key and explanations (4 to 8 questions)",
    )
    essay_prompts: list[StudyGuideEssayPrompt] = Field(
        default_factory=list,
        description="Critical thinking and essay discussion prompts with guidance (2 to 4 prompts)",
    )
    source_attributions: list[SourceAttribution] = Field(
        default_factory=list,
        description="Source mapping outlining the educational role of each included source",
    )
    token_count: int = Field(
        default=0,
        description="Total estimated token count of the generated study guide content",
    )


STUDY_GUIDE_SYSTEM_PROMPT = (
    "You are a master academic instructional designer and knowledge architect. "
    "Your objective is to read precomputed source map summaries and perform a comprehensive "
    "Reduce-phase synthesis, producing an authoritative, comprehensive Study Guide. "
    "The study guide must include an overview, glossary, core concepts, practice quiz questions with answer explanations, "
    "and essay discussion prompts. Every section must reference contributing source titles. "
    "You must return ONLY a strictly valid JSON object matching the requested schema. "
    "Do NOT wrap the output in markdown code fences (```json ... ```) or include conversational commentary."
)


class StudyGuideReducer:
    """
    Reduce-phase synthesizer for Study Guide artifacts.
    Produces glossary, core concepts, quizzes, and essay prompts grounded in source map summaries.
    """

    def __init__(self, gateway: Any | None = None) -> None:
        self._gateway = gateway

    def _get_gateway(self) -> Any:
        if self._gateway is None:
            from app.llm.gateway import LLMGateway
            self._gateway = LLMGateway()
        return self._gateway

    def _build_context(self, sources: Sequence[Any]) -> tuple[str, list[dict[str, Any]]]:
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
            f"Sources included in this Study Guide ({len(source_titles)}):\n"
            f"{titles_str}\n\n"
            f"Precomputed Source Summaries:\n"
            f"========================================\n"
            f"{context_str}\n"
            f"========================================\n\n"
            "Please synthesize across all provided sources and generate a Study Guide JSON object matching this schema:\n"
            "{\n"
            '  "title": "<Document Title e.g. Study Guide: Distributed Systems & Consensus>",\n'
            '  "overview": "<Curriculum overview introducing core topics and student learning goals (~100-200 words)>",\n'
            '  "glossary": [\n'
            "    {\n"
            '      "term": "<Vocabulary or technical term>",\n'
            '      "definition": "<Clear, accurate definition>",\n'
            '      "source_titles": ["<Source Title>"]\n'
            "    }\n"
            "  ],\n"
            '  "core_concepts": [\n'
            "    {\n"
            '      "concept": "<Concept Title>",\n'
            '      "explanation": "<Thorough explanation synthesizing evidence across sources>",\n'
            '      "key_takeaways": ["<Takeaway 1>", "<Takeaway 2>"],\n'
            '      "source_titles": ["<Source Title>"]\n'
            "    }\n"
            "  ],\n"
            '  "quiz_questions": [\n'
            "    {\n"
            '      "question": "<Multiple-choice or conceptual question>",\n'
            '      "options": ["A) ...", "B) ...", "C) ...", "D) ..."],\n'
            '      "correct_answer": "A) ...",\n'
            '      "explanation": "<Detailed reason why this answer is correct based on the text>",\n'
            '      "source_titles": ["<Source Title>"]\n'
            "    }\n"
            "  ],\n"
            '  "essay_prompts": [\n'
            "    {\n"
            '      "prompt": "<Thought-provoking essay / discussion question>",\n'
            '      "guidance": "<What concepts and trade-offs the student should highlight>",\n'
            '      "source_titles": ["<Source Title>"]\n'
            "    }\n"
            "  ],\n"
            '  "source_attributions": [\n'
            "    {\n"
            '      "source_id": "<UUID of source>",\n'
            '      "title": "<Source Title>",\n'
            '      "contribution": "<Role in curriculum>"\n'
            "    }\n"
            "  ]\n"
            "}\n\n"
            "Constraints:\n"
            "- Ensure every glossary term, concept, quiz question, and essay prompt cites relevant source_titles.\n"
            "- Include 5-10 glossary terms, 3-5 core concepts, 4-6 quiz questions, and 2-3 essay prompts.\n"
            "- Return strictly valid JSON with no markdown formatting."
        )

    def _generate_fallback(self, extracted: list[dict[str, Any]]) -> StudyGuideArtifact:
        if not extracted:
            return StudyGuideArtifact(
                title="Study Guide",
                overview="No source documents were available for study guide synthesis.",
                glossary=[],
                core_concepts=[],
                quiz_questions=[],
                essay_prompts=[],
                source_attributions=[],
                token_count=10,
            )

        titles = [s["title"] for s in extracted]
        doc_label = f"{titles[0]} and {len(titles)-1} other source(s)" if len(titles) > 1 else titles[0]
        title = f"Study Guide: {doc_label}"
        overview = (
            f"This comprehensive study guide covers foundational theories, technical mechanisms, and operational principles "
            f"documented across {len(extracted)} source(s): {', '.join(titles)}."
        )

        # 1. Glossary: derive from entities and source themes
        glossary: list[StudyGuideGlossaryTerm] = []
        for s in extracted:
            for ent in s["entities"]:
                if len(ent) > 2 and ent not in [g.term for g in glossary]:
                    glossary.append(
                        StudyGuideGlossaryTerm(
                            term=ent,
                            definition=f"Key entity and operational component documented in {s['title']}.",
                            source_titles=[s["title"]],
                        )
                    )
                if len(glossary) >= 8:
                    break
            if len(glossary) >= 8:
                break
        if not glossary:
            glossary = [
                StudyGuideGlossaryTerm(
                    term=titles[0],
                    definition=f"Primary subject domain and reference material for {titles[0]}.",
                    source_titles=[titles[0]],
                )
            ]

        # 2. Core Concepts: derive from themes and key points
        core_concepts: list[StudyGuideConcept] = []
        for s in extracted:
            for th in s["themes"][:2]:
                pts = [kp for kp in s["key_points"][:3]]
                core_concepts.append(
                    StudyGuideConcept(
                        concept=th,
                        explanation=f"Detailed thematic analysis of {th} within {s['title']}. {s['thesis']}",
                        key_takeaways=pts if pts else [f"Foundational insight regarding {th}."],
                        source_titles=[s["title"]],
                    )
                )
                if len(core_concepts) >= 4:
                    break
            if len(core_concepts) >= 4:
                break
        if not core_concepts:
            core_concepts = [
                StudyGuideConcept(
                    concept="Core Subject Overview",
                    explanation=f"Synthesized evidence from {', '.join(titles)}.",
                    key_takeaways=[s["thesis"] for s in extracted],
                    source_titles=titles,
                )
            ]

        # 3. Quiz Questions: derive from key points
        quiz_questions: list[StudyGuideQuizQuestion] = []
        for s in extracted:
            for idx, kp in enumerate(s["key_points"][:3]):
                correct = f"A) {kp}"
                options = [
                    correct,
                    f"B) An unrelated premise contradictory to {s['title']}.",
                    "C) A deprecated approach not supported by modern implementations.",
                    "D) None of the above.",
                ]
                quiz_questions.append(
                    StudyGuideQuizQuestion(
                        question=f"Which of the following statements accurately reflects the findings in {s['title']}?",
                        options=options,
                        correct_answer=correct,
                        explanation=f"Documented directly in {s['title']}: '{kp}'",
                        source_titles=[s["title"]],
                    )
                )
                if len(quiz_questions) >= 5:
                    break
            if len(quiz_questions) >= 5:
                break

        # 4. Essay Prompts: cross-source synthesis
        essay_prompts: list[StudyGuideEssayPrompt] = [
            StudyGuideEssayPrompt(
                prompt=f"Compare and contrast the primary thesis and findings presented across {', '.join(titles)}. What are the main trade-offs identified?",
                guidance=f"Address key evidence from {', '.join(titles)}, evaluating how each author approaches their respective operational challenges.",
                source_titles=titles,
            ),
            StudyGuideEssayPrompt(
                prompt=f"How do the architectural principles described in {titles[0]} influence system reliability and fault tolerance?",
                guidance=f"Reference specific mechanisms, invariants, and key entities from {titles[0]}.",
                source_titles=[titles[0]],
            ),
        ]

        # 5. Attributions
        attributions = [
            SourceAttribution(
                source_id=s["id"],
                title=s["title"],
                contribution=s["thesis"] or f"Contributed {len(s['key_points'])} core takeaways.",
            )
            for s in extracted
        ]

        raw_dump = f"{title} {overview} " + " ".join(g.term for g in glossary)
        toks = count_tokens(raw_dump)

        return StudyGuideArtifact(
            title=title,
            overview=overview,
            glossary=glossary,
            core_concepts=core_concepts,
            quiz_questions=quiz_questions,
            essay_prompts=essay_prompts,
            source_attributions=attributions,
            token_count=toks,
        )

    async def reduce(self, sources: Sequence[Any]) -> StudyGuideArtifact:
        if not sources:
            return self._generate_fallback([])

        context_str, extracted = self._build_context(sources)
        source_titles = [s["title"] for s in extracted]

        user_prompt = self._build_user_prompt(context_str, source_titles)
        messages = [
            {"role": "system", "content": STUDY_GUIDE_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        try:
            gateway = self._get_gateway()
            response = await gateway.complete(
                messages,
                temperature=0.2,
                max_tokens=_resolve_max_tokens(gateway, 3500),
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

            artifact = StudyGuideArtifact.model_validate(parsed_dict)
            if not artifact.token_count:
                artifact.token_count = count_tokens(response.text)

            log.info(
                "study_guide_reducer.complete",
                title=artifact.title,
                source_count=len(sources),
                concepts_count=len(artifact.core_concepts),
                quizzes_count=len(artifact.quiz_questions),
                token_count=artifact.token_count,
            )
            return artifact

        except Exception as exc:
            log.warning(
                "study_guide_reducer.fallback",
                reason=str(exc),
                source_count=len(sources),
            )
            return self._generate_fallback(extracted)


# ─────────────────────────────────────────────────────────────────────────────
# 4. TIMELINE PYDANTIC SCHEMAS & REDUCER
# ─────────────────────────────────────────────────────────────────────────────

class TimelineEra(BaseModel):
    """Thematic era or developmental phase across the timeline."""
    name: str = Field(description="Name of the historical era, phase, or development stage")
    time_range: str = Field(description="Time interval, year range, or phase indicator (e.g. '1970–1990', 'Phase 1')")
    summary: str = Field(description="Overview of the major shifts and accomplishments during this era")


class TimelineEvent(BaseModel):
    """A single chronological milestone or development event with source reference."""
    date: str = Field(description="Date, year, era, or sequential milestone marker (e.g. '1989', '2023', 'Stage 1')")
    title: str = Field(description="Concise, impactful title of the event or milestone")
    description: str = Field(description="Factual description of what occurred and what changed")
    significance: str = Field(description="Why this milestone is important in the broader context")
    era: str = Field(default="Core Progression", description="Name of the era or phase this event belongs to")
    source_titles: list[str] = Field(
        default_factory=list,
        description="Source documents that describe or provide evidence for this event",
    )


class TimelineArtifact(BaseModel):
    """
    Structured Pydantic schema for a Timeline Studio artifact.
    Chronologically structures historical, developmental, or procedural events
    documented across selected sources with explicit source references.
    """
    title: str = Field(
        default="Chronological Timeline",
        description="Title of the timeline document",
    )
    overview: str = Field(
        description="Historical or developmental context summarizing the timeline's narrative arc",
    )
    eras: list[TimelineEra] = Field(
        default_factory=list,
        description="Chronological phases or thematic eras dividing the timeline (2 to 5 eras)",
    )
    events: list[TimelineEvent] = Field(
        default_factory=list,
        description="Chronologically ordered milestone events with significance and source references (5 to 15 events)",
    )
    total_events: int = Field(
        default=0,
        description="Total number of timeline events",
    )
    source_attributions: list[SourceAttribution] = Field(
        default_factory=list,
        description="Source mapping explaining each source's historical or developmental context",
    )
    token_count: int = Field(
        default=0,
        description="Total estimated token count of the generated timeline content",
    )


TIMELINE_SYSTEM_PROMPT = (
    "You are an expert research historian, archivist, and chronological knowledge synthesizer. "
    "Your objective is to read precomputed source map summaries and perform a comprehensive "
    "Reduce-phase synthesis, constructing an authoritative, chronologically ordered Timeline. "
    "Identify key historical dates, developmental phases, architectural milestones, or procedural transitions. "
    "Group events into thematic eras, explain their technical or historical significance, and reference source titles. "
    "You must return ONLY a strictly valid JSON object matching the requested schema. "
    "Do NOT wrap the output in markdown code fences (```json ... ```) or include conversational commentary."
)


class TimelineReducer:
    """
    Reduce-phase synthesizer for Timeline artifacts.
    Produces chronological eras and milestones grounded in source map summaries.
    """

    def __init__(self, gateway: Any | None = None) -> None:
        self._gateway = gateway

    def _get_gateway(self) -> Any:
        if self._gateway is None:
            from app.llm.gateway import LLMGateway
            self._gateway = LLMGateway()
        return self._gateway

    def _build_context(self, sources: Sequence[Any]) -> tuple[str, list[dict[str, Any]]]:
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
            f"Sources included in this Timeline synthesis ({len(source_titles)}):\n"
            f"{titles_str}\n\n"
            f"Precomputed Source Summaries:\n"
            f"========================================\n"
            f"{context_str}\n"
            f"========================================\n\n"
            "Please synthesize across all provided sources and generate a Timeline JSON object matching this schema:\n"
            "{\n"
            '  "title": "<Timeline Title e.g. Chronological Evolution of Distributed Consensus>",\n'
            '  "overview": "<Narrative overview detailing the chronological progression (~100-200 words)>",\n'
            '  "eras": [\n'
            "    {\n"
            '      "name": "<Era or Phase Name e.g. Theoretical Foundations (1980-1998)>",\n'
            '      "time_range": "<Range e.g. 1980s - 1990s>",\n'
            '      "summary": "<Overview of shifts during this period>"\n'
            "    }\n"
            "  ],\n"
            '  "events": [\n'
            "    {\n"
            '      "date": "<Specific year, date, or milestone e.g. 1989 or Milestone 1>",\n'
            '      "title": "<Milestone Title>",\n'
            '      "description": "<Factual description of the event>",\n'
            '      "significance": "<Why this breakthrough or event matters>",\n'
            '      "era": "<Era name matching one of the eras>",\n'
            '      "source_titles": ["<Source Title>"]\n'
            "    }\n"
            "  ],\n"
            '  "source_attributions": [\n'
            "    {\n"
            '      "source_id": "<UUID of source>",\n'
            '      "title": "<Source Title>",\n'
            '      "contribution": "<Contextual role in timeline>"\n'
            "    }\n"
            "  ]\n"
            "}\n\n"
            "Constraints:\n"
            "- If specific historical calendar dates (years) are present in the text, order events chronologically by date.\n"
            "- If the material is procedural or conceptual, order events by logical progression or milestone phases.\n"
            "- Ensure every event references source_titles.\n"
            "- Include 2-4 eras and 6-12 milestone events.\n"
            "- Return strictly valid JSON with no markdown formatting."
        )

    def _generate_fallback(self, extracted: list[dict[str, Any]]) -> TimelineArtifact:
        if not extracted:
            return TimelineArtifact(
                title="Chronological Timeline",
                overview="No source documents were available for timeline synthesis.",
                eras=[],
                events=[],
                total_events=0,
                source_attributions=[],
                token_count=10,
            )

        titles = [s["title"] for s in extracted]
        doc_label = f"{titles[0]} and {len(titles)-1} other source(s)" if len(titles) > 1 else titles[0]
        title = f"Chronological Timeline: {doc_label}"
        overview = (
            f"This timeline maps the chronological progression, architectural evolution, and key milestones "
            f"documented across {len(extracted)} source(s): {', '.join(titles)}."
        )

        # Build default eras
        eras = [
            TimelineEra(
                name="Foundational Phase",
                time_range="Phase 1",
                summary="Initial problem discovery, architectural premises, and core theoretical formulation.",
            ),
            TimelineEra(
                name="Implementation & Scaling",
                time_range="Phase 2",
                summary="Operational deployment, algorithmic refinements, and empirical validation.",
            ),
        ]

        events: list[TimelineEvent] = []

        # Extract events by scanning key points and summaries for year numbers or milestones
        for s in extracted:
            # Check thesis first
            year_match = re.search(r"\b(19\d\d|20\d\d)\b", s["thesis"])
            date_label = year_match.group(0) if year_match else f"Inception: {s['title'][:25]}"
            events.append(
                TimelineEvent(
                    date=date_label,
                    title=f"Core Thesis of {s['title']}",
                    description=s["thesis"],
                    significance=f"Establishes foundational objectives and problem scope for {s['title']}.",
                    era="Foundational Phase",
                    source_titles=[s["title"]],
                )
            )

            # Check key points
            for idx, kp in enumerate(s["key_points"][:3]):
                kp_year = re.search(r"\b(19\d\d|20\d\d)\b", kp)
                kp_date = kp_year.group(0) if kp_year else f"Milestone {idx + 1}"
                era_assigned = "Foundational Phase" if idx == 0 else "Implementation & Scaling"
                events.append(
                    TimelineEvent(
                        date=kp_date,
                        title=f"{s['title'][:20]} — Finding {idx + 1}",
                        description=kp,
                        significance=f"Validates key invariant or performance outcome in {s['title']}.",
                        era=era_assigned,
                        source_titles=[s["title"]],
                    )
                )
                if len(events) >= 10:
                    break
            if len(events) >= 10:
                break

        attributions = [
            SourceAttribution(
                source_id=s["id"],
                title=s["title"],
                contribution=s["thesis"] or f"Contributed {len(s['key_points'])} timeline events.",
            )
            for s in extracted
        ]

        raw_dump = f"{title} {overview} " + " ".join(e.title for e in events)
        toks = count_tokens(raw_dump)

        return TimelineArtifact(
            title=title,
            overview=overview,
            eras=eras,
            events=events,
            total_events=len(events),
            source_attributions=attributions,
            token_count=toks,
        )

    async def reduce(self, sources: Sequence[Any]) -> TimelineArtifact:
        if not sources:
            return self._generate_fallback([])

        context_str, extracted = self._build_context(sources)
        source_titles = [s["title"] for s in extracted]

        user_prompt = self._build_user_prompt(context_str, source_titles)
        messages = [
            {"role": "system", "content": TIMELINE_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        try:
            gateway = self._get_gateway()
            response = await gateway.complete(
                messages,
                temperature=0.2,
                max_tokens=_resolve_max_tokens(gateway, 3500),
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

            artifact = TimelineArtifact.model_validate(parsed_dict)
            artifact.total_events = len(artifact.events)
            if not artifact.token_count:
                artifact.token_count = count_tokens(response.text)

            log.info(
                "timeline_reducer.complete",
                title=artifact.title,
                source_count=len(sources),
                eras_count=len(artifact.eras),
                events_count=len(artifact.events),
                token_count=artifact.token_count,
            )
            return artifact

        except Exception as exc:
            log.warning(
                "timeline_reducer.fallback",
                reason=str(exc),
                source_count=len(sources),
            )
            return self._generate_fallback(extracted)
