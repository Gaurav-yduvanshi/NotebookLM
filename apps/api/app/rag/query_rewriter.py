"""Query rewriter with pronoun/anaphora heuristic check and LLM fallback.

Evaluates user queries against conversation history. Standalone queries or
first-turn questions bypass LLM rewriting completely to save latency and token
cost. Ambiguous or pronoun-heavy follow-up questions are rewritten into
self-contained retrieval queries via LLMGateway.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from app.core.prompt_security import sanitize_untrusted_text
from app.llm.gateway import LLMGateway

logger = logging.getLogger(__name__)

# Heuristic pattern detecting pronouns, demonstratives, and follow-up markers
_ANAPHORA_PATTERN = re.compile(
    r"\b("
    r"it|its|they|them|their|theirs|this|that|these|those|"
    r"he|him|his|she|her|hers|"
    r"former|latter|previous|above|same|earlier|"
    r"what about|how about|tell me more|why is that|and what|why\?|"
    r"more details|explain further|elaborate|what else"
    r")\b",
    re.IGNORECASE,
)

_SYSTEM_REWRITE_PROMPT = (
    "You are a search query optimizer. Given conversation history and a follow-up "
    "user question, rewrite the question into a single, standalone search query that "
    "preserves all context, names, and entities needed for retrieval.\n"
    "Never answer the question. Output ONLY the rewritten search query with no quotes, "
    "preamble, or explanation."
)


class QueryRewriter:
    """Anaphora-aware query rewriter with heuristic bypass."""

    def __init__(self, gateway: LLMGateway | None = None) -> None:
        self._gateway = gateway

    @property
    def gateway(self) -> LLMGateway:
        """Lazily construct the default LLMGateway only when LLM rewriting runs."""
        if self._gateway is None:
            self._gateway = LLMGateway()
        return self._gateway

    @staticmethod
    def has_anaphora(query: str) -> bool:
        """Check if query contains pronouns, demonstratives, or follow-up lead-ins."""
        return bool(_ANAPHORA_PATTERN.search(query.strip()))

    def should_rewrite(self, query: str, history: list[dict[str, Any]] | None = None) -> bool:
        """Determine whether query needs LLM contextualization.

        Bypasses LLM rewriting if there is no conversation history or if the query
        is already fully standalone with no pronouns/anaphora.
        """
        if not history:
            return False
        return self.has_anaphora(query)

    async def rewrite(
        self,
        query: str,
        history: list[dict[str, Any]] | None = None,
    ) -> str:
        """Return a standalone query, rewriting via LLM only when necessary."""
        cleaned_query = query.strip()
        if not cleaned_query:
            return ""

        if not self.should_rewrite(cleaned_query, history):
            return cleaned_query

        history_lines: list[str] = []
        for msg in (history or []):
            raw_role = str(msg.get("role", "user")).strip().lower()
            role = "assistant" if raw_role == "assistant" else "user"
            content = sanitize_untrusted_text(str(msg.get("content", "")))
            if content:
                history_lines.append(f"{role.capitalize()}: {content}")

        conversation_context = "\n".join(history_lines)
        safe_followup = sanitize_untrusted_text(cleaned_query)
        user_message = (
            f"Conversation History:\n{conversation_context}\n\n"
            f"Follow-up Question: {safe_followup}\n\n"
            "Standalone Search Query:"
        )

        messages = [
            {"role": "system", "content": _SYSTEM_REWRITE_PROMPT},
            {"role": "user", "content": user_message},
        ]

        try:
            response = await self.gateway.complete(
                messages,
                temperature=0.0,
                max_tokens=128,
            )
            rewritten = response.text.strip().strip('"').strip("'")
            if rewritten:
                return rewritten
        except Exception as exc:
            logger.warning(
                "LLM query rewriting failed; falling back to raw query: %s",
                exc,
                exc_info=True,
            )

        return cleaned_query
