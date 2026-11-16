"""Small deterministic query-intent classifier for document-wide requests."""
from __future__ import annotations

import re
from enum import StrEnum


class QueryIntent(StrEnum):
    """Retrieval intent needed to distinguish summaries from fact lookup."""

    FACTUAL = "factual"
    OVERVIEW = "overview"


_OVERVIEW_PATTERNS = (
    re.compile(
        r"\b(?:summar(?:y|ize|ise|ization|isation|izing|ising)|overview)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:key|main|major)\s+(?:takeaways|points|ideas|concepts|themes)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bwhat\b.*\b(?:contain|contains|include|includes|cover|covers|discuss|discusses)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:what(?:'s|\s+is)\s+in|tell\s+me\s+about)\b.*"
        r"\b(?:document|notebook|source|sources)\b",
        re.IGNORECASE,
    ),
)


def classify_query_intent(query: str) -> QueryIntent:
    """Classify broad document questions without relying on lexical retrieval."""
    if any(pattern.search(query) for pattern in _OVERVIEW_PATTERNS):
        return QueryIntent.OVERVIEW
    return QueryIntent.FACTUAL
