"""Unit coverage for streaming chat completions across providers."""
from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.llm.gateway import LLMGateway
from app.llm.providers.base import StreamChunk


@pytest.mark.asyncio
async def test_stream_openai_sse() -> None:
    sse_data = (
        b"data: {\"choices\": [{\"delta\": {\"content\": \"Hello\"}}]}\n\n"
        b"data: {\"choices\": [{\"delta\": {\"content\": \" world!\"}}]}\n\n"
        b"data: {\"choices\": [], \"usage\": {\"prompt_tokens\": 10, \"completion_tokens\": 2}}\n\n"
        b"data: [DONE]\n\n"
    )

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        payload = json.loads(request.content)
        assert payload["stream"] is True
        return httpx.Response(200, content=sse_data, headers={"content-type": "text/event-stream"})

    gateway = LLMGateway(
        provider="openai",
        model="gpt-4o-mini",
        config=Settings(OPENAI_API_KEY="test-openai-key", LLM_MAX_RETRIES=0),
        http_transport=httpx.MockTransport(respond),
    )

    streamer = await gateway.stream([{"role": "user", "content": "Hi"}])
    tokens: list[str] = []
    async for token in streamer:
        tokens.append(token)

    assert tokens == ["Hello", " world!"]
    assert streamer.accumulated_text == "Hello world!"
    assert streamer.usage.input_tokens == 10
    assert streamer.usage.output_tokens == 2
    assert streamer.usage.total_tokens == 12
    assert gateway.usage_totals.requests == 1


@pytest.mark.asyncio
async def test_stream_nvidia_nim_sse() -> None:
    sse_data = (
        b"data: {\"choices\": [{\"delta\": {\"content\": \"Nvidia\"}}]}\n\n"
        b"data: {\"choices\": [{\"delta\": {\"content\": \" reply\"}}]}\n\n"
        b"data: {\"choices\": [], \"usage\": {\"prompt_tokens\": 8, \"completion_tokens\": 2}}\n\n"
        b"data: [DONE]\n\n"
    )

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        payload = json.loads(request.content)
        assert payload["stream"] is True
        assert payload["chat_template_kwargs"]["enable_thinking"] is True
        return httpx.Response(200, content=sse_data, headers={"content-type": "text/event-stream"})

    gateway = LLMGateway(
        provider="nvidia",
        model="nvidia/nemotron-3.5-super-vl-120b-a12b",
        config=Settings(NVIDIA_API_KEY="test-nvidia-key", LLM_MAX_RETRIES=0),
        http_transport=httpx.MockTransport(respond),
    )

    streamer = await gateway.stream([{"role": "user", "content": "Tell me"}])
    tokens: list[str] = []
    async for token in streamer:
        tokens.append(token)

    assert tokens == ["Nvidia", " reply"]
    assert streamer.accumulated_text == "Nvidia reply"
    assert streamer.usage.input_tokens == 8
    assert streamer.usage.output_tokens == 2


@pytest.mark.asyncio
async def test_stream_ollama_ndjson() -> None:
    ndjson_data = (
        b'{"message": {"content": "Ollama"}, "done": false}\n'
        b'{"message": {"content": " answers"}, "done": false}\n'
        b'{"done": true, "prompt_eval_count": 6, "eval_count": 2}\n'
    )

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        return httpx.Response(200, content=ndjson_data)

    gateway = LLMGateway(
        provider="ollama",
        model="llama3.1",
        config=Settings(LLM_MAX_RETRIES=0),
        http_transport=httpx.MockTransport(respond),
    )

    streamer = await gateway.stream([{"role": "user", "content": "Question"}])
    tokens: list[str] = [t async for t in streamer]

    assert tokens == ["Ollama", " answers"]
    assert streamer.accumulated_text == "Ollama answers"
    assert streamer.usage.input_tokens == 6
    assert streamer.usage.output_tokens == 2


@pytest.mark.asyncio
async def test_stream_cohere_events() -> None:
    cohere_sse = (
        b'data: {"type": "content-delta", "delta": {"message": {"content": {"text": "Cohere"}}}}\n\n'
        b'data: {"type": "content-delta", "delta": {"message": {"content": {"text": " stream"}}}}\n\n'
        b'data: {"type": "message-end", "delta": {"usage": {"billed_units": {"input_tokens": 15, "output_tokens": 4}}}}\n\n'
        b"data: [DONE]\n\n"
    )

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v2/chat"
        return httpx.Response(200, content=cohere_sse)

    gateway = LLMGateway(
        provider="cohere",
        model="command-r",
        config=Settings(COHERE_API_KEY="test-cohere-key", LLM_MAX_RETRIES=0),
        http_transport=httpx.MockTransport(respond),
    )

    streamer = await gateway.stream([{"role": "user", "content": "Question"}])
    tokens: list[str] = [t async for t in streamer]

    assert tokens == ["Cohere", " stream"]
    assert streamer.accumulated_text == "Cohere stream"
    assert streamer.usage.input_tokens == 15
    assert streamer.usage.output_tokens == 4


@pytest.mark.asyncio
async def test_stream_tiktoken_estimation_when_usage_omitted() -> None:
    sse_data = (
        b"data: {\"choices\": [{\"delta\": {\"content\": \"Grounded text without usage\"}}]}\n\n"
        b"data: [DONE]\n\n"
    )

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=sse_data)

    gateway = LLMGateway(
        provider="openai",
        model="gpt-4o-mini",
        config=Settings(OPENAI_API_KEY="test-key", LLM_MAX_RETRIES=0),
        http_transport=httpx.MockTransport(respond),
    )

    streamer = await gateway.stream([{"role": "user", "content": "Question"}])
    _ = [t async for t in streamer]

    assert streamer.usage.estimated_tokens is True
    assert streamer.usage.output_tokens > 0
    assert streamer.usage.input_tokens > 0
