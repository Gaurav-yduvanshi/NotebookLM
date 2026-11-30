"""Provider-agnostic async chat gateway with token and cost accounting."""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from opentelemetry import context as otel_context
from opentelemetry.trace import Span, SpanKind, Status, StatusCode

try:
    import tiktoken
except ImportError:
    tiktoken = None  # type: ignore[assignment]

from app.core.config import Settings, settings
from app.core.metrics import record_llm_call
from app.core.tracing import get_tracer, record_span_exception, start_span
from app.llm.providers.base import ChatProvider, ProviderReply, StreamChunk
from app.llm.providers.cohere import CohereProvider
from app.llm.providers.nvidia import NvidiaProvider
from app.llm.providers.ollama import OllamaProvider
from app.llm.providers.openai import OpenAIProvider

logger = logging.getLogger(__name__)
ProviderName = Literal["nvidia", "openai", "cohere", "ollama"]

# USD per million tokens. These are estimates; provider pricing changes over time.
_DEFAULT_PRICING: dict[tuple[str, str], tuple[float, float]] = {
    ("openai", "gpt-4o-mini"): (0.15, 0.60),
    ("openai", "gpt-4o"): (2.50, 10.00),
    ("cohere", "command-r"): (0.50, 1.50),
    ("cohere", "command-r-plus"): (2.50, 10.00),
}


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """Usage and cost for one completion."""

    input_tokens: int
    output_tokens: int
    total_tokens: int
    cost_usd: float
    estimated_tokens: bool
    pricing_known: bool


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """Normalized completion result shared by all provider integrations."""

    text: str
    provider: str
    model: str
    usage: TokenUsage


@dataclass(frozen=True, slots=True)
class UsageTotals:
    """Cumulative accounting totals for this gateway instance."""

    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    requests: int = 0


class LLMStream:
    """Async iterator yielding text tokens and capturing usage upon completion."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        stream_chunks: AsyncIterator[StreamChunk],
        gateway: LLMGateway,
        messages: list[dict[str, Any]],
    ) -> None:
        self._client = client
        self._stream_chunks = stream_chunks
        self._gateway = gateway
        self._messages = messages
        self._chunks: list[str] = []
        self._provider_input_tokens: int | None = None
        self._provider_output_tokens: int | None = None
        self._response: LLMResponse | None = None
        self._start_time = time.perf_counter()
        self._stream_failed = False
        self._first_token_seen = False
        self._span: Span | None = None
        if settings.OTEL_ENABLED:
            self._span = get_tracer("notebook_clone.llm").start_span(
                "llm.stream",
                kind=SpanKind.CLIENT,
                context=otel_context.get_current(),
                attributes={
                    "gen_ai.system": gateway.provider_name,
                    "gen_ai.request.model": gateway.model,
                    "llm.mode": "stream",
                },
            )

    async def __aiter__(self) -> AsyncIterator[str]:
        try:
            async for chunk in self._stream_chunks:
                if chunk.input_tokens is not None:
                    self._provider_input_tokens = chunk.input_tokens
                if chunk.output_tokens is not None:
                    self._provider_output_tokens = chunk.output_tokens
                if chunk.text:
                    if not self._first_token_seen:
                        self._first_token_seen = True
                        if self._span is not None:
                            self._span.add_event("llm.first_token")
                    self._chunks.append(chunk.text)
                    yield chunk.text
        except BaseException as exc:
            self._stream_failed = True
            record_span_exception(self._span, exc)
            raise
        finally:
            await self._finalize()

    async def _finalize(self) -> None:
        if self._response is not None:
            return
        full_text = "".join(self._chunks)
        reply = ProviderReply(
            text=full_text,
            input_tokens=self._provider_input_tokens,
            output_tokens=self._provider_output_tokens,
        )
        usage = self._gateway._account_usage(self._messages, reply)
        self._gateway._record_usage(usage)
        record_llm_call(
            provider=self._gateway.provider_name,
            model=self._gateway.model,
            mode="stream",
            status="error" if self._stream_failed else "ok",
            duration_seconds=time.perf_counter() - self._start_time,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost_usd=usage.cost_usd,
        )
        if self._span is not None:
            self._span.set_attribute("gen_ai.usage.input_tokens", usage.input_tokens)
            self._span.set_attribute("gen_ai.usage.output_tokens", usage.output_tokens)
            self._span.set_attribute("gen_ai.usage.cost_usd", round(usage.cost_usd, 6))
            self._span.set_attribute("llm.estimated_tokens", usage.estimated_tokens)
            if not self._stream_failed:
                self._span.set_status(Status(StatusCode.OK))
            self._span.end()
            self._span = None
        self._response = LLMResponse(
            text=full_text,
            provider=self._gateway.provider_name,
            model=self._gateway.model,
            usage=usage,
        )
        try:
            await self._client.aclose()
        except Exception:
            pass

    @property
    def accumulated_text(self) -> str:
        return "".join(self._chunks)

    @property
    def usage(self) -> TokenUsage:
        if self._response is None:
            raise RuntimeError("Cannot access usage before stream completes")
        return self._response.usage

    @property
    def response(self) -> LLMResponse:
        if self._response is None:
            raise RuntimeError("Cannot access response before stream completes")
        return self._response



class LLMGateway:
    """Routes chat requests to OpenAI, Cohere, or Ollama.

    Provider usage is preferred. If a provider omits token counts, tiktoken
    estimates them locally and the response marks that estimate explicitly.
    Cost rates are estimates from ``pricing_per_million``; unknown hosted model
    rates are reported as zero with ``pricing_known=False`` rather than guessed.
    """

    def __init__(
        self,
        provider: ProviderName | None = None,
        model: str | None = None,
        *,
        config: Settings | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        retry_base_seconds: float = 0.25,
        pricing_per_million: dict[str, tuple[float, float]] | None = None,
        adapter: ChatProvider | None = None,
    ) -> None:
        self.config = config or settings
        self.provider_name = provider or self.config.LLM_PROVIDER
        self.model = model or self.config.LLM_MODEL
        self.timeout_seconds = timeout_seconds or self.config.LLM_TIMEOUT_SECONDS
        self.max_retries = self.config.LLM_MAX_RETRIES if max_retries is None else max_retries
        if self.max_retries < 0:
            raise ValueError("max_retries must be zero or greater")
        self.retry_base_seconds = max(0.0, retry_base_seconds)
        self._http_transport = http_transport
        self._pricing_overrides = pricing_per_million or {}
        self._totals = UsageTotals()
        self._adapter = adapter or self._make_adapter()

    def _make_adapter(self) -> ChatProvider:
        if self.provider_name == "nvidia":
            if not self.config.NVIDIA_API_KEY:
                raise ValueError("NVIDIA_API_KEY is required when LLM_PROVIDER=nvidia")
            return NvidiaProvider(
                self.config.NVIDIA_API_KEY,
                self.config.NVIDIA_BASE_URL,
                top_p=self.config.NVIDIA_TOP_P,
                seed=self.config.NVIDIA_SEED,
                enable_thinking=self.config.NVIDIA_ENABLE_THINKING,
            )
        if self.provider_name == "openai":
            if not self.config.OPENAI_API_KEY:
                raise ValueError("OPENAI_API_KEY is required when LLM_PROVIDER=openai")
            return OpenAIProvider(self.config.OPENAI_API_KEY)
        if self.provider_name == "cohere":
            if not self.config.COHERE_API_KEY:
                raise ValueError("COHERE_API_KEY is required when LLM_PROVIDER=cohere")
            return CohereProvider(self.config.COHERE_API_KEY)
        if self.provider_name == "ollama":
            return OllamaProvider(self.config.OLLAMA_BASE_URL)
        raise ValueError(f"Unsupported LLM provider: {self.provider_name}")

    async def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        """Generate one non-streaming response and record usage/cost."""
        if not messages:
            raise ValueError("messages must contain at least one message")
        if temperature is None:
            temperature = (
                self.config.NVIDIA_TEMPERATURE if self.provider_name == "nvidia" else 0.2
            )
        if max_tokens is None:
            max_tokens = (
                self.config.NVIDIA_MAX_TOKENS if self.provider_name == "nvidia" else 1024
            )
        if max_tokens <= 0:
            raise ValueError("max_tokens must be greater than zero")
        for message in messages:
            if "role" not in message or "content" not in message:
                raise ValueError("each message must contain role and content")

        start = time.perf_counter()
        timeout = httpx.Timeout(self.timeout_seconds)
        with start_span(
            "llm.complete",
            tracer_name="notebook_clone.llm",
            kind=SpanKind.CLIENT,
            attributes={
                "gen_ai.system": self.provider_name,
                "gen_ai.request.model": self.model,
                "llm.mode": "complete",
            },
        ) as span:
            try:
                async with httpx.AsyncClient(
                    timeout=timeout,
                    transport=self._http_transport,
                ) as client:
                    reply = await self._complete_with_retries(
                        client,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                    )
            except Exception:
                record_llm_call(
                    provider=self.provider_name,
                    model=self.model,
                    mode="complete",
                    status="error",
                    duration_seconds=time.perf_counter() - start,
                )
                raise

            usage = self._account_usage(messages, reply)
            self._record_usage(usage)
            if span is not None:
                span.set_attribute("gen_ai.usage.input_tokens", usage.input_tokens)
                span.set_attribute("gen_ai.usage.output_tokens", usage.output_tokens)
                span.set_attribute("gen_ai.usage.cost_usd", round(usage.cost_usd, 6))
                span.set_attribute("llm.estimated_tokens", usage.estimated_tokens)
            record_llm_call(
                provider=self.provider_name,
                model=self.model,
                mode="complete",
                status="ok",
                duration_seconds=time.perf_counter() - start,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cost_usd=usage.cost_usd,
            )
            return LLMResponse(
            text=reply.text,
            provider=self.provider_name,
            model=self.model,
            usage=usage,
        )

    def _record_usage(self, usage: TokenUsage) -> None:
        prior = self._totals
        self._totals = UsageTotals(
            input_tokens=prior.input_tokens + usage.input_tokens,
            output_tokens=prior.output_tokens + usage.output_tokens,
            total_tokens=prior.total_tokens + usage.total_tokens,
            cost_usd=prior.cost_usd + usage.cost_usd,
            requests=prior.requests + 1,
        )

    async def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMStream:
        """Stream completion tokens and record usage/cost upon completion."""
        if not messages:
            raise ValueError("messages must contain at least one message")
        if temperature is None:
            temperature = (
                self.config.NVIDIA_TEMPERATURE if self.provider_name == "nvidia" else 0.2
            )
        if max_tokens is None:
            max_tokens = (
                self.config.NVIDIA_MAX_TOKENS if self.provider_name == "nvidia" else 1024
            )
        if max_tokens <= 0:
            raise ValueError("max_tokens must be greater than zero")
        for message in messages:
            if "role" not in message or "content" not in message:
                raise ValueError("each message must contain role and content")

        timeout = httpx.Timeout(self.timeout_seconds)
        client = httpx.AsyncClient(
            timeout=timeout,
            transport=self._http_transport,
        )
        stream_chunks = self._adapter.stream(
            client,
            model=self.model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        return LLMStream(client, stream_chunks, self, messages)

    async def _complete_with_retries(
        self,
        client: httpx.AsyncClient,
        *,
        messages: list[dict[str, Any]],
        temperature: float,
        max_tokens: int,
    ) -> ProviderReply:
        for attempt in range(self.max_retries + 1):
            try:
                return await self._adapter.complete(
                    client,
                    model=self.model,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
            except httpx.HTTPStatusError as exc:
                retryable = exc.response.status_code == 429 or exc.response.status_code >= 500
                if not retryable or attempt == self.max_retries:
                    raise
                delay = self.retry_base_seconds * (2**attempt)
                retry_after = exc.response.headers.get("Retry-After")
                if retry_after is not None:
                    try:
                        delay = max(delay, float(retry_after))
                    except ValueError:
                        logger.debug("Ignoring invalid Retry-After header %r", retry_after)
                await asyncio.sleep(delay)
            except httpx.TransportError:
                if attempt == self.max_retries:
                    raise
                await asyncio.sleep(self.retry_base_seconds * (2**attempt))
        raise RuntimeError("LLM retry loop exited unexpectedly")

    def _account_usage(self, messages: list[dict[str, Any]], reply: ProviderReply) -> TokenUsage:
        estimated = reply.input_tokens is None or reply.output_tokens is None
        input_tokens = (
            reply.input_tokens if reply.input_tokens is not None else self._count_messages(messages)
        )
        output_tokens = (
            reply.output_tokens if reply.output_tokens is not None else self._count_text(reply.text)
        )
        rates = self._pricing_overrides.get(self.model) or _DEFAULT_PRICING.get(
            (self.provider_name, self.model)
        )
        if self.provider_name == "ollama":
            cost_usd, pricing_known = 0.0, True
        elif rates is None:
            cost_usd, pricing_known = 0.0, False
        else:
            cost_usd = (input_tokens * rates[0] + output_tokens * rates[1]) / 1_000_000
            pricing_known = True
        return TokenUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
            cost_usd=cost_usd,
            estimated_tokens=estimated,
            pricing_known=pricing_known,
        )

    def _count_messages(self, messages: list[dict[str, Any]]) -> int:
        # Multimodal payload tokens cannot be inferred locally; count available text only.
        return sum(
            self._count_text(str(message["role"]))
            + self._count_content(message["content"])
            + 3
            for message in messages
        )

    def count_prompt_tokens(self, messages: list[dict[str, Any]]) -> int:
        """Estimate prompt tokens with the same tokenizer used for usage accounting."""
        return self._count_messages(messages)

    def _count_content(self, content: Any) -> int:
        if isinstance(content, str):
            return self._count_text(content)
        if isinstance(content, list):
            return sum(
                self._count_text(str(part.get("text", "")))
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            )
        return 0

    def _count_text(self, text: str) -> int:
        if tiktoken is not None:
            try:
                try:
                    encoding = tiktoken.encoding_for_model(self.model)
                except KeyError:
                    encoding = tiktoken.get_encoding("cl100k_base")
                return len(encoding.encode(text))
            except Exception:
                pass
        # Fallback character-based heuristic (~4 characters per token)
        return max(1, len(text) // 4)

    @property
    def usage_totals(self) -> UsageTotals:
        """Return a snapshot of cumulative usage recorded by this gateway."""
        return self._totals

    @property
    def supports_vision(self) -> bool:
        """Return True when the configured adapter supports image_url chat inputs."""
        return self.provider_name in {"nvidia", "openai", "ollama"}
