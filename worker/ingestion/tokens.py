"""
worker/ingestion/tokens.py
==========================
Tiktoken-based tokenizer utilities for chunking and token budget enforcement.
"""
from __future__ import annotations

import functools
import re
from typing import Any

try:
    import tiktoken
except ImportError:  # pragma: no cover
    tiktoken = None  # type: ignore[assignment]


@functools.lru_cache(maxsize=4)
def get_tokenizer(model_or_encoding: str = "cl100k_base") -> Any:
    """Return a cached tiktoken encoding instance, or None if unavailable."""
    if tiktoken is None:
        return None
    try:
        if model_or_encoding.startswith("gpt-") or "bge" in model_or_encoding:
            return tiktoken.get_encoding("cl100k_base")
        return tiktoken.get_encoding(model_or_encoding)
    except Exception:
        try:
            return tiktoken.get_encoding("cl100k_base")
        except Exception:
            return None


def count_tokens(text: str, model_or_encoding: str = "cl100k_base") -> int:
    """
    Count tokens for a given string.
    Uses tiktoken cl100k_base if available; falls back to whitespace/punctuation heuristic.
    """
    if not text:
        return 0

    enc = get_tokenizer(model_or_encoding)
    if enc is not None:
        try:
            return len(enc.encode(text, disallowed_special=()))
        except Exception:
            pass

    # Fallback heuristic: roughly 1.3 tokens per whitespace-separated word
    words = re.findall(r"\w+|[^\w\s]", text, re.UNICODE)
    return max(1, int(len(words) * 1.15))

