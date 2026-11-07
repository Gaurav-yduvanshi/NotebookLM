"""Cohere Chat API v2 adapter."""
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.llm.providers.base import ProviderReply, StreamChunk


class CohereProvider:
    name = "cohere"

    def __init__(self, api_key: str, base_url: str = "https://api.cohere.com/v2") -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    async def complete(
        self,
        client: httpx.AsyncClient,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ) -> ProviderReply:
        response = await client.post(
            f"{self.base_url}/chat",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            },
        )
        response.raise_for_status()
        payload = response.json()
        usage = payload.get("usage") or {}
        billed = usage.get("billed_units") or {}
        tokens = usage.get("tokens") or {}
        return ProviderReply(
            text="".join(
                part.get("text", "")
                for part in payload["message"]["content"]
                if part.get("type") == "text"
            ),
            input_tokens=billed.get("input_tokens", tokens.get("input_tokens")),
            output_tokens=billed.get("output_tokens", tokens.get("output_tokens")),
        )

    async def stream(
        self,
        client: httpx.AsyncClient,
        *,
        model: str,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ) -> AsyncIterator[StreamChunk]:
        async with client.stream(
            "POST",
            f"{self.base_url}/chat",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "stream": True,
            },
        ) as response:
            response.raise_for_status()
            async for raw_line in response.aiter_lines():
                line = raw_line.strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    payload = json.loads(data_str)
                except json.JSONDecodeError:
                    continue

                evt_type = payload.get("type")
                text = ""
                in_tok = None
                out_tok = None

                if evt_type == "content-delta":
                    delta = payload.get("delta", {})
                    msg = delta.get("message", {})
                    content = msg.get("content", {})
                    if isinstance(content, dict):
                        text = content.get("text", "")
                    elif isinstance(content, str):
                        text = content
                elif evt_type == "message-end":
                    usage = payload.get("delta", {}).get("usage", {})
                    billed = usage.get("billed_units", {})
                    tokens = usage.get("tokens", {})
                    in_tok = billed.get("input_tokens", tokens.get("input_tokens"))
                    out_tok = billed.get("output_tokens", tokens.get("output_tokens"))

                if text or in_tok is not None:
                    yield StreamChunk(text=text, input_tokens=in_tok, output_tokens=out_tok)

