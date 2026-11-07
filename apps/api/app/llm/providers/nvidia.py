"""NVIDIA NIM OpenAI-compatible Chat Completions adapter."""
from __future__ import annotations

from typing import Any

import httpx

from app.llm.providers.base import ProviderReply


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
