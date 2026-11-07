"""NVIDIA NIM OpenAI-compatible Chat Completions adapter."""
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.llm.providers.base import ProviderReply, StreamChunk


class NvidiaProvider:
    """Call the NVIDIA-hosted Nemotron model through the NIM REST API.

    NVIDIA NIM exposes an OpenAI-compatible ``/v1/chat/completions`` endpoint.
    The model-specific chat-template option is passed with ``extra_body``
    semantics (the underlying HTTP JSON object contains ``chat_template_kwargs``).
    """

    name = "nvidia"

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://integrate.api.nvidia.com/v1",
        *,
        top_p: float = 0.95,
        seed: int = 42,
        enable_thinking: bool = True,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.top_p = top_p
        self.seed = seed
        self.enable_thinking = enable_thinking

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
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "top_p": self.top_p,
                "max_tokens": max_tokens,
                "seed": self.seed,
                "parallel_tool_calls": True,
                "stream": False,
                "chat_template_kwargs": {"enable_thinking": self.enable_thinking},
            },
        )
        response.raise_for_status()
        payload = response.json()
        usage = payload.get("usage") or {}
        choices = payload.get("choices") or []
        if not choices:
            raise ValueError("NVIDIA NIM response did not contain a completion choice")
        message = choices[0].get("message") or {}
        content = message.get("content") or ""
        if isinstance(content, list):
            text = "".join(
                str(part.get("text", ""))
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            )
        else:
            text = str(content)
        return ProviderReply(
            text=text,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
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
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "top_p": self.top_p,
                "max_tokens": max_tokens,
                "seed": self.seed,
                "parallel_tool_calls": True,
                "stream": True,
                "chat_template_kwargs": {"enable_thinking": self.enable_thinking},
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

                choices = payload.get("choices") or []
                text = ""
                if choices and "delta" in choices[0]:
                    delta = choices[0]["delta"]
                    content = delta.get("content") or ""
                    if isinstance(content, list):
                        text = "".join(
                            str(part.get("text", ""))
                            for part in content
                            if isinstance(part, dict) and part.get("type") == "text"
                        )
                    else:
                        text = str(content)

                usage = payload.get("usage")
                in_tok = usage.get("prompt_tokens") if usage else None
                out_tok = usage.get("completion_tokens") if usage else None

                if text or in_tok is not None:
                    yield StreamChunk(text=text, input_tokens=in_tok, output_tokens=out_tok)

