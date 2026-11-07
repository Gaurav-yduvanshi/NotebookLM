"""Shared types and protocol for chat-completion provider adapters."""
from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol

import httpx


@dataclass(frozen=True, slots=True)
class ProviderReply:
    """Provider-normalized text and optional token counts."""

    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class StreamChunk:
    """Incremental chunk emitted during streaming chat completions."""

    text: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None


class ChatProvider(Protocol):
    """Minimal interface implemented by each LLM HTTP adapter."""

    name: str

    async def complete(
        self,
        client: httpx.AsyncClient,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ) -> ProviderReply: ...

    def stream(
        self,
        client: httpx.AsyncClient,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ) -> AsyncIterator[StreamChunk]: ...

