from __future__ import annotations

import httpx
import pytest

from app.core.config import Settings
from app.llm.gateway import LLMGateway
from app.llm.providers.base import ProviderReply


@pytest.mark.parametrize(
    ("provider", "model", "path", "response_json", "expected_text", "expected_usage"),
    [
        (
            "openai",
            "gpt-4o-mini",
            "/v1/chat/completions",
            {
                "choices": [{"message": {"content": "OpenAI answer"}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 4},
            },
            "OpenAI answer",
            (12, 4),
        ),
        (
            "cohere",
            "command-r",
            "/v2/chat",
            {
                "message": {"content": [{"type": "text", "text": "Cohere answer"}]},
                "usage": {"billed_units": {"input_tokens": 10, "output_tokens": 3}},
            },
            "Cohere answer",
            (10, 3),
        ),
        (
            "ollama",
            "llama3.1",
            "/api/chat",
            {
                "message": {"content": "Local answer"},
                "prompt_eval_count": 8,
                "eval_count": 2,
            },
            "Local answer",
            (8, 2),
        ),
    ],
)
async def test_gateway_normalizes_provider_responses(
    provider: str,
    model: str,
    path: str,
    response_json: dict,
    expected_text: str,
    expected_usage: tuple[int, int],
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == path
        return httpx.Response(200, json=response_json)

    gateway = LLMGateway(
        provider=provider,  # type: ignore[arg-type]
        model=model,
        config=Settings(
            OPENAI_API_KEY="test-openai-key",
            COHERE_API_KEY="test-cohere-key",
            LLM_MAX_RETRIES=0,
        ),
        http_transport=httpx.MockTransport(respond),
    )

    result = await gateway.complete([{"role": "user", "content": "Question"}])

    assert result.text == expected_text
    assert result.provider == provider
    assert result.model == model
    assert (result.usage.input_tokens, result.usage.output_tokens) == expected_usage
    assert result.usage.total_tokens == sum(expected_usage)
    assert result.usage.estimated_tokens is False
    assert gateway.usage_totals.requests == 1
    assert gateway.usage_totals.total_tokens == sum(expected_usage)


def test_cost_tracking_uses_rate_card_and_marks_unknown_models() -> None:
    gateway = LLMGateway(
        provider="openai",
        model="custom-model",
        config=Settings(OPENAI_API_KEY="test-key", LLM_MAX_RETRIES=0),
        pricing_per_million={"custom-model": (2.0, 4.0)},
    )

    usage = gateway._account_usage(
        [{"role": "user", "content": "Question"}],
        ProviderReply(text="Answer", input_tokens=500, output_tokens=100),
    )
    unknown_usage = LLMGateway(
        provider="openai",
        model="unlisted-model",
        config=Settings(OPENAI_API_KEY="test-key", LLM_MAX_RETRIES=0),
    )._account_usage(
        [{"role": "user", "content": "Question"}],
        ProviderReply(text="Answer", input_tokens=500, output_tokens=100),
    )

    assert usage.cost_usd == pytest.approx(0.0014)
    assert usage.pricing_known is True
    assert unknown_usage.cost_usd == 0
    assert unknown_usage.pricing_known is False

    wrong_provider = LLMGateway(
        provider="openai",
        model="command-r",
        config=Settings(OPENAI_API_KEY="test-key", LLM_MAX_RETRIES=0),
    )._account_usage(
        [{"role": "user", "content": "Question"}],
        ProviderReply(text="Answer", input_tokens=500, output_tokens=100),
    )
    assert wrong_provider.pricing_known is False


async def test_missing_provider_token_counts_are_estimated_and_cost_is_accumulated() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "A short answer"}}], "usage": {}},
        )

    gateway = LLMGateway(
        provider="openai",
        model="gpt-4o-mini",
        config=Settings(OPENAI_API_KEY="test-key", LLM_MAX_RETRIES=0),
        http_transport=httpx.MockTransport(respond),
    )

    first = await gateway.complete([{"role": "user", "content": "Question"}])
    second = await gateway.complete([{"role": "user", "content": "Question"}])

    assert first.usage.estimated_tokens is True
    assert first.usage.input_tokens > 0
    assert first.usage.output_tokens > 0
    assert gateway.usage_totals.requests == 2
    assert gateway.usage_totals.total_tokens == first.usage.total_tokens + second.usage.total_tokens
    assert gateway.usage_totals.cost_usd == pytest.approx(
        first.usage.cost_usd + second.usage.cost_usd
    )


async def test_gateway_retries_rate_limit_then_succeeds() -> None:
    attempts = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, json={"error": "rate limited"})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Recovered"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    gateway = LLMGateway(
        provider="openai",
        config=Settings(OPENAI_API_KEY="test-key", LLM_MAX_RETRIES=1),
        http_transport=httpx.MockTransport(respond),
        retry_base_seconds=0,
    )

    result = await gateway.complete([{"role": "user", "content": "Question"}])

    assert result.text == "Recovered"
    assert attempts == 2


async def test_gateway_does_not_retry_non_retryable_client_errors() -> None:
    attempts = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(400, json={"error": "invalid request"})

    gateway = LLMGateway(
        provider="openai",
        config=Settings(OPENAI_API_KEY="test-key", LLM_MAX_RETRIES=3),
        http_transport=httpx.MockTransport(respond),
        retry_base_seconds=0,
    )

    with pytest.raises(httpx.HTTPStatusError):
        await gateway.complete([{"role": "user", "content": "Question"}])

    assert attempts == 1


def test_hosted_provider_requires_api_key_but_ollama_does_not() -> None:
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        LLMGateway(provider="openai", config=Settings(OPENAI_API_KEY=""))

    gateway = LLMGateway(provider="ollama", config=Settings(OPENAI_API_KEY=""))
    assert gateway.provider_name == "ollama"
