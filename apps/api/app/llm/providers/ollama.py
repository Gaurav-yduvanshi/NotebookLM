"""Ollama /api/chat adapter for locally hosted models."""
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.core.image_utils import extract_base64_from_data_uri
from app.llm.providers.base import ProviderReply, StreamChunk


def _normalize_ollama_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Translate OpenAI-style multimodal content arrays into Ollama chat images."""
    normalized: list[dict[str, Any]] = []
    for msg in messages:
        content = msg.get("content")
        if not isinstance(content, list):
            normalized.append(msg)
            continue

        text_parts: list[str] = []
        images: list[str] = []
        for part in content:
            if not isinstance(part, dict):
                continue
            part_type = part.get("type")
            if part_type == "text":
                text_parts.append(str(part.get("text", "")))
            elif part_type == "image_url":
                img_obj = part.get("image_url")
                url = str(img_obj.get("url", "")) if isinstance(img_obj, dict) else ""
                b64 = extract_base64_from_data_uri(url)
                if b64:
                    images.append(b64)

        entry: dict[str, Any] = {
            "role": msg.get("role", "user"),
            "content": "\n".join(p for p in text_parts if p),
        }
        if images:
            entry["images"] = images
        normalized.append(entry)
    return normalized


class OllamaProvider:
    name = "ollama"

    def __init__(self, base_url: str = "http://localhost:11434") -> None:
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
            f"{self.base_url}/api/chat",
            json={
                "model": model,
                "messages": _normalize_ollama_messages(messages),
                "stream": False,
                "options": {"temperature": temperature, "num_predict": max_tokens},
            },
        )
        response.raise_for_status()
        payload = response.json()
        return ProviderReply(
            text=payload.get("message", {}).get("content", ""),
            input_tokens=payload.get("prompt_eval_count"),
            output_tokens=payload.get("eval_count"),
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
            f"{self.base_url}/api/chat",
            json={
                "model": model,
                "messages": _normalize_ollama_messages(messages),
                "stream": True,
                "options": {"temperature": temperature, "num_predict": max_tokens},
            },
        ) as response:
            response.raise_for_status()
            async for raw_line in response.aiter_lines():
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue

                text = payload.get("message", {}).get("content", "")
                in_tok = payload.get("prompt_eval_count")
                out_tok = payload.get("eval_count")

                if text or in_tok is not None:
                    yield StreamChunk(text=text, input_tokens=in_tok, output_tokens=out_tok)

