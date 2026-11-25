"""
apps/api/app/studio/podcast.py
==============================
Two-host AI podcast dialogue script generator (WP 4.3 / Day 19).

Features:
- Generates structured multi-turn conversations between:
  - host_1 ("Alex", Inquisitive Analyst)
  - host_2 ("Maya", Domain Storyteller & Synthesizer)
- Speaking-rate budget calibrated around 140 WPM:
  - Default 3–5 minute briefing (4.0 min): 450–650 words, 10–16 turns.
  - Dynamically scales custom target durations via Redis-calibrated WPM.
- Injects <user_command_rules> and optional <focused_excerpts> so both
  Studio UI options and Chat-to-Audio commands adhere strictly to user rules.
- Strips stray XML/SSML tags from spoken text while keeping structured ProsodyHint.
- Preserves NVIDIA_MAX_TOKENS headroom via `_resolve_max_tokens()` and falls back
  deterministically if LLM synthesis fails.
"""
from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any, Literal

import structlog
from pydantic import BaseModel, Field

from app.core.config import settings
from app.studio.reducers import (
    SourceAttribution,
    _clean_json_text,
    _extract_source_info,
    _resolve_max_tokens,
    count_tokens,
)

log = structlog.get_logger(__name__)

_XML_TAG_RE = re.compile(r"<[^>]+>")
_CITATION_BRACKET_RE = re.compile(r"\s*\[\d+\]")
_WHITESPACE_RE = re.compile(r"\s+")


# ── Pydantic Schemas ──────────────────────────────────────────────────────────

class ProsodyHint(BaseModel):
    """Structured delivery hints translated safely per TTS provider."""

    pace: Literal["slow", "normal", "fast"] = "normal"
    tone: Literal["curious", "enthusiastic", "thoughtful", "analytical", "neutral"] = "neutral"
    pause_after_ms: int = Field(default=0, ge=0, le=1500)


class DialogueTurn(BaseModel):
    """Single spoken turn in the two-host podcast script."""

    index: int = Field(ge=0)
    speaker: Literal["host_1", "host_2"]
    speaker_name: str = Field(min_length=1)
    text: str = Field(min_length=1)
    prosody: ProsodyHint = Field(default_factory=ProsodyHint)
    start_sec: float = Field(default=0.0, ge=0.0)
    end_sec: float = Field(default=0.0, ge=0.0)
    duration_sec: float = Field(default=0.0, ge=0.0)
    source_titles: list[str] = Field(default_factory=list)


class PodcastHostProfile(BaseModel):
    """Host persona metadata stored alongside the script."""

    id: Literal["host_1", "host_2"]
    name: str
    role: str
    voice_id: str


class PodcastArtifact(BaseModel):
    """Structured content persisted in `artifacts.content` for kind='audio'."""

    title: str = Field(default="Audio Overview")
    overview: str = Field(default="")
    hosts: list[PodcastHostProfile] = Field(default_factory=list)
    script: list[DialogueTurn] = Field(default_factory=list)
    word_count: int = Field(default=0, ge=0)
    target_duration_seconds: float = Field(default=240.0, gt=0.0)
    total_duration_seconds: float = Field(default=0.0, ge=0.0)
    target_wpm: float = Field(default=140.0, gt=0.0)
    measured_wpm: float | None = Field(default=None, ge=0.0)
    loudness_lufs: float = Field(default=-16.0)
    tts_provider: str = Field(default="kokoro")
    tts_model: str = Field(default="")
    runtime_device: str = Field(default="cpu")
    applied_rules: list[str] = Field(default_factory=list)
    source_attributions: list[SourceAttribution] = Field(default_factory=list)
    token_count: int = Field(default=0, ge=0)


# ── Helpers ───────────────────────────────────────────────────────────────────

def sanitize_spoken_text(raw: str) -> str:
    """Remove accidental XML/SSML tags or bracketed citations so TTS speaks cleanly."""
    cleaned = _XML_TAG_RE.sub(" ", raw)
    cleaned = _CITATION_BRACKET_RE.sub("", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def compute_word_and_turn_budget(
    target_duration_minutes: float,
    wpm: float,
) -> tuple[int, int, int, int, int]:
    """
    Compute (target_words, min_words, max_words, min_turns, max_turns).

    At the default 4.0 min (3–5 min podcast) and 140 WPM:
    target_words=560, min_words=450, max_words=650, min_turns=10, max_turns=16.
    """
    duration = max(1.0, min(15.0, float(target_duration_minutes)))
    rate = max(90.0, min(220.0, float(wpm)))

    if abs(duration - 4.0) < 0.05 and abs(rate - 140.0) < 1.0:
        return 560, 450, 650, 10, 16

    target_words = max(140, round(duration * rate))
    min_words = max(120, round(0.80 * target_words))
    max_words = max(min_words + 40, round(1.16 * target_words))
    min_turns = max(4, round(duration * 2.5))
    max_turns = max(min_turns + 2, round(duration * 4.0))
    return target_words, min_words, max_words, min_turns, max_turns


def default_host_profiles(
    voice_host_1: str = "am_michael",
    voice_host_2: str = "af_heart",
) -> list[PodcastHostProfile]:
    """Return standard two-host personas."""
    return [
        PodcastHostProfile(
            id="host_1",
            name="Alex",
            role="Inquisitive Analyst",
            voice_id=voice_host_1,
        ),
        PodcastHostProfile(
            id="host_2",
            name="Maya",
            role="Domain Storyteller & Synthesizer",
            voice_id=voice_host_2,
        ),
    ]


def collect_applied_rules(
    *,
    custom_instructions: str | None = None,
    style: str | None = None,
    rules: Sequence[str] | None = None,
) -> list[str]:
    """Deduplicate and normalize user rules/instructions."""
    merged: list[str] = []
    seen: set[str] = set()

    def _add(item: str) -> None:
        clean = _WHITESPACE_RE.sub(" ", item).strip()
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            merged.append(clean)

    if style:
        _add(f"Style/Tone: {style}")
    for r in rules or ():
        _add(r)
    if custom_instructions:
        _add(custom_instructions)
    return merged


# ── System Prompt & Reducer ───────────────────────────────────────────────────

PODCAST_SYSTEM_PROMPT = (
    "You are an executive audio producer writing a realistic, engaging two-host podcast script "
    "grounded strictly in the provided source material.\n"
    "Host 1 is Alex (Inquisitive Analyst): asks sharp clarifying questions, highlights tradeoffs, "
    "and represents an engaged listener.\n"
    "Host 2 is Maya (Domain Storyteller & Synthesizer): explains concepts clearly, connects insights "
    "across sources, and cites concrete facts.\n"
    "CRITICAL RULES:\n"
    "1. Return ONLY a strictly valid JSON object matching the schema — no markdown fences or extra prose.\n"
    "2. Never put XML/SSML tags (<break>, <prosody>, etc.) or citation brackets ([1]) inside `text`.\n"
    "3. Put delivery cues ONLY inside each turn's `prosody` JSON object.\n"
    "4. Respect the exact total word budget and turn count range.\n"
    "5. Follow any rules in <user_command_rules> for style, focus, audience, and structure while keeping "
    "all factual claims strictly grounded in <source> and <focused_excerpts>."
)


class PodcastDialogueReducer:
    """Reduce-phase synthesizer generating calibrated two-host podcast scripts."""

    def __init__(self, gateway: Any | None = None) -> None:
        self._gateway = gateway

    def _get_gateway(self) -> Any:
        if self._gateway is None:
            from app.llm.gateway import LLMGateway

            provider = settings.PODCAST_LLM_PROVIDER or settings.LLM_PROVIDER
            model = settings.PODCAST_LLM_MODEL or settings.LLM_MODEL
            # Podcast dialogue JSON generation with reasoning models can exceed 60s
            timeout = max(float(settings.LLM_TIMEOUT_SECONDS), 240.0)
            self._gateway = LLMGateway(
                provider=provider,  # type: ignore[arg-type]
                model=model,
                timeout_seconds=timeout,
            )
        return self._gateway

    def _build_context(
        self,
        sources: Sequence[Any],
        extra_excerpts: Sequence[str] | None = None,
    ) -> tuple[str, list[dict[str, Any]]]:
        extracted: list[dict[str, Any]] = [_extract_source_info(s) for s in sources]
        blocks: list[str] = []

        for s in extracted:
            themes_str = ", ".join(s["themes"]) if s["themes"] else "General"
            entities_str = ", ".join(s["entities"]) if s["entities"] else "None listed"
            key_pts_str = (
                "\n".join(f"  - {kp}" for kp in s["key_points"])
                if s["key_points"]
                else "  - Key points derived from summary"
            )
            blocks.append(
                f'<source id="{s["id"]}" title="{s["title"]}">\n'
                f'  <thesis>{s["thesis"]}</thesis>\n'
                f'  <themes>{themes_str}</themes>\n'
                f'  <entities>{entities_str}</entities>\n'
                f'  <key_points>\n{key_pts_str}\n  </key_points>\n'
                f'  <summary>{s["summary"]}</summary>\n'
                f"</source>"
            )

        if extra_excerpts:
            excerpt_xml = "\n".join(
                f'  <excerpt index="{i + 1}">{ex.strip()}</excerpt>'
                for i, ex in enumerate(extra_excerpts)
                if ex and ex.strip()
            )
            if excerpt_xml:
                blocks.append(f"<focused_excerpts>\n{excerpt_xml}\n</focused_excerpts>")

        return "\n\n".join(blocks), extracted

    def _build_user_prompt(
        self,
        *,
        context_str: str,
        source_titles: list[str],
        applied_rules: list[str],
        target_duration_minutes: float,
        target_words: int,
        min_words: int,
        max_words: int,
        min_turns: int,
        max_turns: int,
    ) -> str:
        titles_str = ", ".join(f'"{t}"' for t in source_titles)
        rules_block = ""
        if applied_rules:
            formatted_rules = "\n".join(f"- {rule}" for rule in applied_rules)
            rules_block = (
                "\n<user_command_rules>\n"
                f"{formatted_rules}\n"
                "</user_command_rules>\n"
            )

        return (
            f"Sources ({len(source_titles)}): {titles_str}\n"
            f"Target Audio Duration: ~{target_duration_minutes:.1f} minutes\n"
            f"Word Budget: {min_words}–{max_words} total spoken words (target ~{target_words} words)\n"
            f"Turn Count: {min_turns}–{max_turns} alternating turns (~35–55 words per turn)\n"
            f"{rules_block}\n"
            f"Source Material:\n"
            f"========================================\n"
            f"{context_str}\n"
            f"========================================\n\n"
            "Generate a JSON object matching this exact schema:\n"
            "{\n"
            '  "title": "<Compelling podcast episode title>",\n'
            '  "overview": "<2-3 sentence episode description>",\n'
            '  "script": [\n'
            "    {\n"
            '      "index": 0,\n'
            '      "speaker": "host_1",\n'
            '      "speaker_name": "Alex",\n'
            '      "text": "<Natural spoken dialogue without XML tags or [1] brackets>",\n'
            '      "prosody": {"pace": "normal", "tone": "curious", "pause_after_ms": 150},\n'
            '      "source_titles": ["<Source Title>"]\n'
            "    },\n"
            "    {\n"
            '      "index": 1,\n'
            '      "speaker": "host_2",\n'
            '      "speaker_name": "Maya",\n'
            '      "text": "<Engaging grounded response>",\n'
            '      "prosody": {"pace": "normal", "tone": "enthusiastic", "pause_after_ms": 150},\n'
            '      "source_titles": ["<Source Title>"]\n'
            "    }\n"
            "  ],\n"
            '  "source_attributions": [\n'
            "    {\n"
            '      "source_id": "<UUID>",\n'
            '      "title": "<Source Title>",\n'
            '      "contribution": "<Role in episode>"\n'
            "    }\n"
            "  ]\n"
            "}\n\n"
            "Constraints:\n"
            f"- Keep total spoken words strictly between {min_words} and {max_words}.\n"
            f"- Alternate speakers smoothly across {min_turns} to {max_turns} turns.\n"
            "- Open with a crisp hook and conclude with an actionable synthesis.\n"
            "- Return ONLY valid JSON with no markdown fences."
        )

    def _normalize_turns(
        self,
        raw_turns: Sequence[Any],
        source_titles: list[str],
    ) -> list[DialogueTurn]:
        normalized: list[DialogueTurn] = []
        for item in raw_turns:
            if isinstance(item, DialogueTurn):
                data = item.model_dump()
            elif isinstance(item, dict):
                data = dict(item)
            else:
                continue

            text = sanitize_spoken_text(str(data.get("text", "")))
            if not text:
                continue

            raw_speaker = str(data.get("speaker", "")).strip().lower()
            raw_name = str(data.get("speaker_name", "")).strip()
            raw_name_lower = raw_name.lower()

            if raw_name_lower == "alex" or raw_name_lower.startswith("alex "):
                speaker: Literal["host_1", "host_2"] = "host_1"
                default_name = "Alex"
            elif raw_name_lower == "maya" or raw_name_lower.startswith("maya "):
                speaker = "host_2"
                default_name = "Maya"
            elif raw_speaker in ("host_1", "host1", "alex"):
                speaker = "host_1"
                default_name = "Alex"
            elif raw_speaker in ("host_2", "host2", "maya"):
                speaker = "host_2"
                default_name = "Maya"
            else:
                speaker = "host_1" if len(normalized) % 2 == 0 else "host_2"
                default_name = "Alex" if speaker == "host_1" else "Maya"

            speaker_name = (
                default_name if raw_name_lower in ("alex", "maya") else (raw_name or default_name)
            )

            raw_prosody = data.get("prosody") or {}
            if not isinstance(raw_prosody, dict):
                raw_prosody = {}
            pace = raw_prosody.get("pace", "normal")
            if pace not in ("slow", "normal", "fast"):
                pace = "normal"
            tone = raw_prosody.get("tone", "neutral")
            if tone not in ("curious", "enthusiastic", "thoughtful", "analytical", "neutral"):
                tone = "neutral"
            try:
                pause_ms = max(0, min(1500, int(raw_prosody.get("pause_after_ms", 120))))
            except (TypeError, ValueError):
                pause_ms = 120

            turn_sources = data.get("source_titles") or []
            if not isinstance(turn_sources, list) or not turn_sources:
                turn_sources = source_titles[:1]

            normalized.append(
                DialogueTurn(
                    index=len(normalized),
                    speaker=speaker,
                    speaker_name=speaker_name,
                    text=text,
                    prosody=ProsodyHint(pace=pace, tone=tone, pause_after_ms=pause_ms),
                    source_titles=[str(t) for t in turn_sources],
                )
            )
        return normalized

    def _trim_turns_to_budget(
        self,
        turns: list[DialogueTurn],
        max_words: int,
    ) -> list[DialogueTurn]:
        """Trim non-essential middle turns while keeping opening and closing intact."""
        total = sum(len(t.text.split()) for t in turns)
        if total <= max_words or len(turns) <= 4:
            return turns

        kept = list(turns)
        # Drop pairs from the middle-end backwards until within budget
        while len(kept) > 4 and sum(len(t.text.split()) for t in kept) > max_words:
            drop_idx = len(kept) - 2  # keep final closing turn
            kept.pop(drop_idx)

        for idx, t in enumerate(kept):
            t.index = idx
        return kept

    async def _revise_script_length(
        self,
        gateway: Any,
        payload: dict[str, Any],
        *,
        actual_words: int,
        target_words: int,
        min_words: int,
        max_words: int,
        applied_rules: list[str],
    ) -> dict[str, Any] | None:
        action = "condense" if actual_words > max_words else "expand"
        rules_note = (
            f"Preserve these rules: {'; '.join(applied_rules)}."
            if applied_rules
            else "Preserve all factual points."
        )
        revision_prompt = (
            f"The draft podcast script currently has {actual_words} spoken words, "
            f"which is outside the required {min_words}–{max_words} word budget "
            f"(target ~{target_words} words). Please {action} the dialogue turns to land "
            f"squarely inside {min_words}–{max_words} words. {rules_note}\n\n"
            f"Current JSON:\n{json.dumps(payload)}\n\n"
            "Return ONLY the revised valid JSON object."
        )
        try:
            resp = await gateway.complete(
                [
                    {"role": "system", "content": PODCAST_SYSTEM_PROMPT},
                    {"role": "user", "content": revision_prompt},
                ],
                temperature=0.3,
                max_tokens=_resolve_max_tokens(gateway, 4096),
            )
            revised = json.loads(_clean_json_text(resp.text))
            if isinstance(revised, dict) and isinstance(revised.get("script"), list):
                return revised
        except Exception as exc:
            log.warning("podcast_dialogue.revision_failed", reason=f"{type(exc).__name__}: {exc}")
        return None

    def _generate_fallback(
        self,
        extracted: list[dict[str, Any]],
        *,
        applied_rules: list[str],
        target_duration_minutes: float,
        target_wpm: float,
        min_words: int,
        max_words: int,
        voice_host_1: str,
        voice_host_2: str,
    ) -> PodcastArtifact:
        if not extracted:
            turns = [
                DialogueTurn(
                    index=0,
                    speaker="host_1",
                    speaker_name="Alex",
                    text="Welcome to the audio overview. It looks like no ready sources are selected in this notebook yet.",
                    prosody=ProsodyHint(pace="normal", tone="curious", pause_after_ms=150),
                ),
                DialogueTurn(
                    index=1,
                    speaker="host_2",
                    speaker_name="Maya",
                    text="Once you upload and index your documents, we can walk through the core arguments and key takeaways together.",
                    prosody=ProsodyHint(pace="normal", tone="thoughtful", pause_after_ms=0),
                ),
            ]
            return PodcastArtifact(
                title="Audio Overview",
                overview="No ready sources provided for audio synthesis.",
                hosts=default_host_profiles(voice_host_1, voice_host_2),
                script=turns,
                word_count=sum(len(t.text.split()) for t in turns),
                target_duration_seconds=target_duration_minutes * 60.0,
                target_wpm=target_wpm,
                applied_rules=applied_rules,
                token_count=count_tokens(" ".join(t.text for t in turns)),
            )

        titles = [s["title"] for s in extracted]
        doc_label = f"{titles[0]} and {len(titles) - 1} more" if len(titles) > 1 else titles[0]
        title = f"Audio Overview: {doc_label}"
        rule_intro = (
            f" Following your instructions around {applied_rules[0]}, let's unpack the key material."
            if applied_rules
            else ""
        )

        raw_turns: list[dict[str, Any]] = [
            {
                "speaker": "host_1",
                "speaker_name": "Alex",
                "text": (
                    f"Welcome back to our deep dive! Today we are exploring {doc_label}."
                    f"{rule_intro} Maya, what is the big picture takeaway from this material?"
                ),
                "prosody": {"pace": "normal", "tone": "enthusiastic", "pause_after_ms": 150},
                "source_titles": titles[:1],
            },
            {
                "speaker": "host_2",
                "speaker_name": "Maya",
                "text": (
                    f"Thanks Alex. Right at the center of {titles[0]} is a clear thesis: "
                    f"{extracted[0]['thesis']} It really sets the stage for everything else we see across the corpus."
                ),
                "prosody": {"pace": "normal", "tone": "thoughtful", "pause_after_ms": 150},
                "source_titles": [titles[0]],
            },
        ]

        # Interleave points from extracted sources until we hit the word floor cleanly
        for s in extracted:
            themes = ", ".join(s["themes"][:4]) if s["themes"] else "core system design"
            raw_turns.append(
                {
                    "speaker": "host_1",
                    "speaker_name": "Alex",
                    "text": (
                        f"Let's look closer at {s['title']}. It covers {themes}. "
                        "Which specific finding stands out most when you look at the evidence?"
                    ),
                    "prosody": {"pace": "normal", "tone": "curious", "pause_after_ms": 120},
                    "source_titles": [s["title"]],
                }
            )
            points = s["key_points"][:3] or [s["summary"][:280] or s["thesis"]]
            combined_pts = " ".join(p.rstrip(".") + "." for p in points)
            raw_turns.append(
                {
                    "speaker": "host_2",
                    "speaker_name": "Maya",
                    "text": f"Here is what stands out in {s['title']}. {combined_pts}",
                    "prosody": {"pace": "normal", "tone": "analytical", "pause_after_ms": 150},
                    "source_titles": [s["title"]],
                }
            )

        # Pad gently if still under min_words (e.g., single concise source)
        turn_idx_seed = 0
        while sum(len(t["text"].split()) for t in raw_turns) < min_words and turn_idx_seed < 6:
            s = extracted[turn_idx_seed % len(extracted)]
            entities = ", ".join(s["entities"][:5])
            if turn_idx_seed % 2 == 0:
                raw_turns.append(
                    {
                        "speaker": "host_1",
                        "speaker_name": "Alex",
                        "text": (
                            f"And how do components like {entities or 'these core concepts'} fit together "
                            f"in practice according to {s['title']}? Listeners often wonder where the main tradeoffs lie."
                        ),
                        "prosody": {"pace": "normal", "tone": "curious", "pause_after_ms": 120},
                        "source_titles": [s["title"]],
                    }
                )
            else:
                summary_snippet = (s["summary"] or s["thesis"])[:360]
                raw_turns.append(
                    {
                        "speaker": "host_2",
                        "speaker_name": "Maya",
                        "text": (
                            f"That is a great question. Looking at the details in {s['title']}, "
                            f"{summary_snippet} That practical balance is really what drives the outcomes."
                        ),
                        "prosody": {"pace": "normal", "tone": "thoughtful", "pause_after_ms": 150},
                        "source_titles": [s["title"]],
                    }
                )
            turn_idx_seed += 1

        raw_turns.append(
            {
                "speaker": "host_1",
                "speaker_name": "Alex",
                "text": "That ties all the pieces together clearly. Any final takeaway to leave listeners with?",
                "prosody": {"pace": "normal", "tone": "curious", "pause_after_ms": 120},
                "source_titles": titles,
            }
        )
        raw_turns.append(
            {
                "speaker": "host_2",
                "speaker_name": "Maya",
                "text": (
                    f"Just remember that {extracted[0]['thesis']} Keep those core mechanisms in mind "
                    "as you explore the source documents further. Thanks for listening!"
                ),
                "prosody": {"pace": "normal", "tone": "enthusiastic", "pause_after_ms": 0},
                "source_titles": titles,
            }
        )

        turns = self._normalize_turns(raw_turns, titles)
        turns = self._trim_turns_to_budget(turns, max_words)
        word_count = sum(len(t.text.split()) for t in turns)

        attributions = [
            SourceAttribution(
                source_id=s["id"],
                title=s["title"],
                contribution=s["thesis"],
            )
            for s in extracted
        ]
        return PodcastArtifact(
            title=title,
            overview=f"Two-host audio synthesis covering {', '.join(titles)}.",
            hosts=default_host_profiles(voice_host_1, voice_host_2),
            script=turns,
            word_count=word_count,
            target_duration_seconds=target_duration_minutes * 60.0,
            target_wpm=target_wpm,
            applied_rules=applied_rules,
            source_attributions=attributions,
            token_count=count_tokens(" ".join(t.text for t in turns)),
        )

    async def reduce(
        self,
        sources: Sequence[Any],
        *,
        target_duration_minutes: float | None = None,
        wpm: float | None = None,
        custom_instructions: str | None = None,
        style: str | None = None,
        rules: Sequence[str] | None = None,
        extra_excerpts: Sequence[str] | None = None,
        voice_host_1: str = "am_michael",
        voice_host_2: str = "af_heart",
    ) -> PodcastArtifact:
        """Generate a calibrated two-host podcast script from precomputed map summaries."""
        duration_min = target_duration_minutes or settings.PODCAST_DEFAULT_DURATION_MINUTES
        target_wpm = wpm or settings.PODCAST_BASELINE_WPM
        target_words, min_words, max_words, min_turns, max_turns = compute_word_and_turn_budget(
            duration_min,
            target_wpm,
        )
        applied_rules = collect_applied_rules(
            custom_instructions=custom_instructions,
            style=style,
            rules=rules,
        )

        if not sources:
            return self._generate_fallback(
                [],
                applied_rules=applied_rules,
                target_duration_minutes=duration_min,
                target_wpm=target_wpm,
                min_words=min_words,
                max_words=max_words,
                voice_host_1=voice_host_1,
                voice_host_2=voice_host_2,
            )

        context_str, extracted = self._build_context(sources, extra_excerpts=extra_excerpts)
        source_titles = [s["title"] for s in extracted]

        user_prompt = self._build_user_prompt(
            context_str=context_str,
            source_titles=source_titles,
            applied_rules=applied_rules,
            target_duration_minutes=duration_min,
            target_words=target_words,
            min_words=min_words,
            max_words=max_words,
            min_turns=min_turns,
            max_turns=max_turns,
        )
        messages = [
            {"role": "system", "content": PODCAST_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        try:
            gateway = self._get_gateway()
            response = await gateway.complete(
                messages,
                temperature=0.5,
                max_tokens=_resolve_max_tokens(gateway, 4096),
            )
            parsed = json.loads(_clean_json_text(response.text))
            if not isinstance(parsed, dict) or not parsed.get("script"):
                raise ValueError("LLM response missing script array")

            turns = self._normalize_turns(parsed["script"], source_titles)
            if len(turns) < 2:
                raise ValueError("Script must contain at least 2 spoken turns")

            actual_words = sum(len(t.text.split()) for t in turns)
            if actual_words > max_words * 1.15 or actual_words < min_words * 0.70:
                log.info(
                    "podcast_dialogue.word_budget_revision",
                    actual_words=actual_words,
                    min_words=min_words,
                    max_words=max_words,
                )
                revised = await self._revise_script_length(
                    gateway,
                    parsed,
                    actual_words=actual_words,
                    target_words=target_words,
                    min_words=min_words,
                    max_words=max_words,
                    applied_rules=applied_rules,
                )
                if revised:
                    revised_turns = self._normalize_turns(revised["script"], source_titles)
                    if len(revised_turns) >= 2:
                        turns = revised_turns
                        parsed = revised

            # Hard upper guardrail so TTS latency/duration never blows past 1.25x max_words
            turns = self._trim_turns_to_budget(turns, round(max_words * 1.20))
            word_count = sum(len(t.text.split()) for t in turns)

            raw_attributions = parsed.get("source_attributions") or []
            attributions: list[SourceAttribution] = []
            if isinstance(raw_attributions, list) and raw_attributions:
                for item in raw_attributions:
                    try:
                        attributions.append(SourceAttribution.model_validate(item))
                    except Exception:
                        continue
            if not attributions:
                attributions = [
                    SourceAttribution(
                        source_id=s["id"],
                        title=s["title"],
                        contribution=s["thesis"],
                    )
                    for s in extracted
                ]

            artifact = PodcastArtifact(
                title=str(parsed.get("title") or f"Audio Overview: {source_titles[0]}").strip(),
                overview=sanitize_spoken_text(
                    str(parsed.get("overview") or f"Two-host audio synthesis of {', '.join(source_titles)}.")
                ),
                hosts=default_host_profiles(voice_host_1, voice_host_2),
                script=turns,
                word_count=word_count,
                target_duration_seconds=duration_min * 60.0,
                target_wpm=target_wpm,
                applied_rules=applied_rules,
                source_attributions=attributions,
                token_count=count_tokens(" ".join(t.text for t in turns)),
            )
            log.info(
                "podcast_dialogue.complete",
                title=artifact.title,
                turns=len(artifact.script),
                word_count=artifact.word_count,
                target_words=target_words,
                applied_rules_count=len(applied_rules),
            )
            return artifact

        except Exception as exc:
            log.warning(
                "podcast_dialogue.fallback",
                reason=f"{type(exc).__name__}: {exc or repr(exc)}",
                source_count=len(sources),
            )
            return self._generate_fallback(
                extracted,
                applied_rules=applied_rules,
                target_duration_minutes=duration_min,
                target_wpm=target_wpm,
                min_words=min_words,
                max_words=max_words,
                voice_host_1=voice_host_1,
                voice_host_2=voice_host_2,
            )
