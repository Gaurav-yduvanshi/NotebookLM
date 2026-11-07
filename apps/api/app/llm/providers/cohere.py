"""Cohere Chat API v2 adapter."""
from __future__ import annotations

from typing import Any

import httpx

from app.llm.providers.base import ProviderReply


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
