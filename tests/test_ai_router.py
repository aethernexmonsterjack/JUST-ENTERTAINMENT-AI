import asyncio

import httpx
import pytest

from app.config import Settings, apply_openai_media_key_fallback, settings
from app.ai_router import (
    chat_completion_with_fallback,
    SPECS,
    get_configured_providers,
    get_provider_overview,
    reset_router_state_for_tests,
    select_provider_model,
)


@pytest.fixture(autouse=True)
def clean_router():
    reset_router_state_for_tests()
    yield
    reset_router_state_for_tests()


def configure(monkeypatch, **values):
    monkeypatch.setattr(settings, "ai_provider_order", "google,xai", raising=False)
    monkeypatch.setattr(settings, "google_ai_api_key", "google-secret-test", raising=False)
    monkeypatch.setattr(settings, "google_ai_base_url", "https://google.test/v1", raising=False)
    monkeypatch.setattr(settings, "google_ai_model", "auto", raising=False)
    monkeypatch.setattr(settings, "xai_api_key", "xai-secret-test", raising=False)
    monkeypatch.setattr(settings, "xai_base_url", "https://xai.test/v1", raising=False)
    monkeypatch.setattr(settings, "xai_model", "auto", raising=False)
    monkeypatch.setattr(settings, "ai_provider_timeout_seconds", 2.0, raising=False)
    monkeypatch.setattr(settings, "ai_provider_max_attempts", 4, raising=False)
    monkeypatch.setattr(settings, "ai_provider_cooldown_seconds", 45, raising=False)
    monkeypatch.setattr(settings, "ai_model_cache_seconds", 900, raising=False)
    for key, value in values.items():
        monkeypatch.setattr(settings, key, value, raising=False)


def success_response():
    return httpx.Response(200, json={"choices": [{"message": {"content": "READY"}}]})


def test_provider_falls_through_after_rate_limit(monkeypatch):
    configure(monkeypatch)

    def handler(request):
        if request.url.host == "google.test" and request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "gemini-2.5-flash"}]})
        if request.url.host == "google.test":
            return httpx.Response(429, headers={"retry-after": "10"}, json={"error": {"message": "quota"}})
        if request.url.host == "xai.test" and request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "grok-4-1-fast"}]})
        return success_response()

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await chat_completion_with_fallback(
                client, [{"role": "user", "content": "hello"}], "hello", 100
            )

    result = asyncio.run(run())
    assert result["provider"] == "xai"
    assert result["content"] == "READY"
    overview = {row["id"]: row for row in get_provider_overview()}
    assert overview["google"]["cooldown_seconds"] > 0


def test_provider_falls_through_after_timeout(monkeypatch):
    configure(monkeypatch)

    def handler(request):
        if request.url.host == "google.test" and request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "gemini-2.5-flash"}]})
        if request.url.host == "google.test":
            raise httpx.ReadTimeout("provider stalled")
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "grok-4-1-fast"}]})
        return success_response()

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await chat_completion_with_fallback(
                client, [{"role": "user", "content": "hello"}], "hello", 100
            )

    assert asyncio.run(run())["provider"] == "xai"


def test_model_auto_selects_fast_for_simple_and_stronger_for_complex(monkeypatch):
    configure(monkeypatch)
    provider = get_configured_providers()[0]

    def handler(_request):
        return httpx.Response(200, json={"data": [
            {"id": "gemini-2.5-flash"},
            {"id": "gemini-2.5-pro"},
        ]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            simple = await select_provider_model(client, provider, "hey")
            complex_model = await select_provider_model(
                client, provider, "Explain and compare these architectures step by step."
            )
            return simple, complex_model

    assert asyncio.run(run()) == ("gemini-2.5-flash", "gemini-2.5-pro")


def test_provider_overview_never_returns_api_key_values(monkeypatch):
    configure(monkeypatch)
    rows = get_provider_overview()
    assert any(row["id"] == "google" and row["configured"] for row in rows)
    serialized = str(rows)
    assert "google-secret-test" not in serialized
    assert "xai-secret-test" not in serialized
    assert all("key" not in field.lower() for row in rows for field in row)


def test_no_provider_key_means_no_configured_chat_provider(monkeypatch):
    configure(monkeypatch, google_ai_api_key="", xai_api_key="")
    assert get_configured_providers() == []


def test_custom_provider_requires_https_and_reads_key_by_env_name(monkeypatch):
    configure(monkeypatch, google_ai_api_key="", xai_api_key="")
    monkeypatch.setenv("MY_ROUTER_SECRET", "custom-secret")
    monkeypatch.setattr(
        settings,
        "ai_custom_providers_json",
        '[{"id":"custom","name":"Custom","base_url":"https://custom.test/v1","api_key_env":"MY_ROUTER_SECRET","model":"demo-model"}]',
        raising=False,
    )
    providers = get_configured_providers()
    assert len(providers) == 1
    assert providers[0].id == "custom-custom"
    assert providers[0].key == "custom-secret"

    monkeypatch.setattr(
        settings,
        "ai_custom_providers_json",
        '[{"id":"unsafe","base_url":"http://public.example/v1","api_key_env":"MY_ROUTER_SECRET"}]',
        raising=False,
    )
    assert get_configured_providers() == []


def test_provider_specs_use_openai_compatible_bases():
    specs = {provider.id: provider for provider in SPECS}
    assert specs["mistral"].base == "https://api.mistral.ai/openai/v1"
    assert specs["perplexity"].base == "https://api.perplexity.ai/orchestrator/v1"
    assert specs["novita"].base == "https://api.novita.ai/openai"


def test_openai_key_falls_back_for_media_routes():
    config = Settings(
        openai_api_key="openai-test-secret",
        openai_base_url="https://openai.example/v1",
    )
    apply_openai_media_key_fallback(config)
    assert config.ai_api_key == "openai-test-secret"
    assert config.ai_base_url == "https://openai.example/v1"


def test_dedicated_ai_key_keeps_priority_over_openai_key():
    config = Settings(
        ai_api_key="dedicated-test-secret",
        ai_base_url="https://media.example/v1",
        openai_api_key="openai-test-secret",
        openai_base_url="https://openai.example/v1",
    )
    apply_openai_media_key_fallback(config)
    assert config.ai_api_key == "dedicated-test-secret"
    assert config.ai_base_url == "https://media.example/v1"
