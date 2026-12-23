"""Multi-provider OpenAI-compatible chat routing with safe fallback and cooldowns."""
from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from app.config import settings

log = logging.getLogger(__name__)
DEFAULT_ORDER = "google,xai,groq,nara,openrouter,together,huggingface,oxion,openai,cerebras,deepseek,fireworks,mistral,perplexity,sambanova,nvidia,siliconflow,nebius,deepinfra,novita,qwen,legacy"


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    name: str
    keys: tuple[str, ...]
    base_field: str
    model_field: str
    base: str
    simple: str
    complex: str


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    key: str
    base: str
    model: str
    simple: str
    complex: str


SPECS = (
    ProviderSpec("google", "Google AI Studio", ("google_ai_api_key", "gemini_api_key"), "google_ai_base_url", "google_ai_model", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash", "gemini-2.5-pro"),
    ProviderSpec("xai", "xAI / Grok", ("xai_api_key",), "xai_base_url", "xai_model", "https://api.x.ai/v1", "grok-4-1-fast", "grok-4-1"),
    ProviderSpec("groq", "Groq", ("groq_api_key",), "groq_base_url", "groq_model", "https://api.groq.com/openai/v1", "openai/gpt-oss-20b", "openai/gpt-oss-120b"),
    ProviderSpec("nara", "NaraRouter", ("nara_router_api_key", "nararouter_api_key"), "nara_router_base_url", "nara_router_model", "https://router.bynara.id/v1", "auto/bynara", "auto/bynara"),
    ProviderSpec("openrouter", "OpenRouter", ("openrouter_api_key",), "openrouter_base_url", "openrouter_model", "https://openrouter.ai/api/v1", "openrouter/auto", "openrouter/auto"),
    ProviderSpec("together", "Together AI", ("together_api_key",), "together_base_url", "together_model", "https://api.together.ai/v1", "meta-llama/Llama-3.3-70B-Instruct-Turbo", "meta-llama/Llama-3.3-70B-Instruct-Turbo"),
    ProviderSpec("huggingface", "Hugging Face", ("hf_token", "huggingface_api_key"), "huggingface_base_url", "huggingface_model", "https://router.huggingface.co/v1", "deepseek-ai/DeepSeek-V3.2", "deepseek-ai/DeepSeek-V3.2"),
    ProviderSpec("oxion", "Oxion AI", ("oxion_api_key", "oxion_ai_api_key"), "oxion_base_url", "oxion_model", "https://www.oxionai.com/v1", "claude-sonnet-4.5", "claude-opus-4.8"),
    ProviderSpec("openai", "OpenAI", ("openai_api_key",), "openai_base_url", "openai_model", "https://api.openai.com/v1", "gpt-4.1-mini", "gpt-4.1"),
    ProviderSpec("cerebras", "Cerebras", ("cerebras_api_key",), "cerebras_base_url", "cerebras_model", "https://api.cerebras.ai/v1", "llama-3.3-70b", "llama-3.3-70b"),
    ProviderSpec("deepseek", "DeepSeek", ("deepseek_api_key",), "deepseek_base_url", "deepseek_model", "https://api.deepseek.com", "deepseek-chat", "deepseek-reasoner"),
    ProviderSpec("fireworks", "Fireworks AI", ("fireworks_api_key",), "fireworks_base_url", "fireworks_model", "https://api.fireworks.ai/inference/v1", "accounts/fireworks/models/llama-v3p1-8b-instruct", "accounts/fireworks/models/deepseek-v3p1"),
    ProviderSpec("mistral", "Mistral", ("mistral_api_key",), "mistral_base_url", "mistral_model", "https://api.mistral.ai/openai/v1", "mistral-small-latest", "mistral-large-latest"),
    ProviderSpec("perplexity", "Perplexity", ("perplexity_api_key",), "perplexity_base_url", "perplexity_model", "https://api.perplexity.ai/orchestrator/v1", "sonar", "sonar-pro"),
    ProviderSpec("sambanova", "SambaNova", ("sambanova_api_key",), "sambanova_base_url", "sambanova_model", "https://api.sambanova.ai/v1", "Meta-Llama-3.3-70B-Instruct", "DeepSeek-R1"),
    ProviderSpec("nvidia", "NVIDIA NIM", ("nvidia_api_key",), "nvidia_base_url", "nvidia_model", "https://integrate.api.nvidia.com/v1", "meta/llama-3.3-70b-instruct", "deepseek-ai/deepseek-r1"),
    ProviderSpec("siliconflow", "SiliconFlow", ("siliconflow_api_key",), "siliconflow_base_url", "siliconflow_model", "https://api.siliconflow.com/v1", "deepseek-ai/DeepSeek-V3", "deepseek-ai/DeepSeek-R1"),
    ProviderSpec("nebius", "Nebius AI Studio", ("nebius_api_key",), "nebius_base_url", "nebius_model", "https://api.studio.nebius.com/v1", "meta-llama/Meta-Llama-3.1-8B-Instruct", "deepseek-ai/DeepSeek-R1"),
    ProviderSpec("deepinfra", "DeepInfra", ("deepinfra_api_key",), "deepinfra_base_url", "deepinfra_model", "https://api.deepinfra.com/v1/openai", "meta-llama/Meta-Llama-3.1-8B-Instruct", "deepseek-ai/DeepSeek-R1"),
    ProviderSpec("novita", "Novita AI", ("novita_api_key",), "novita_base_url", "novita_model", "https://api.novita.ai/openai", "meta-llama/llama-3.1-8b-instruct", "deepseek/deepseek-r1"),
    ProviderSpec("qwen", "Alibaba Model Studio / Qwen", ("qwen_api_key", "dashscope_api_key"), "qwen_base_url", "qwen_model", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "qwen-plus", "qwen-max"),
)

_MODEL_CACHE: dict[tuple[str, str], tuple[float, list[str]]] = {}
_FAILURES: dict[str, int] = {}
_COOLDOWNS: dict[str, float] = {}


def _setting(name: str, default=""):
    return getattr(settings, name, default)


def _safe_base(value: str) -> str | None:
    value = (value or "").strip().rstrip("/")
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if not parsed.netloc or parsed.username or parsed.password:
        return None
    if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}):
        return None
    return value


def _custom_providers() -> list[Provider]:
    try:
        data = json.loads(str(_setting("ai_custom_providers_json", "") or ""))
    except (TypeError, ValueError):
        log.warning("AI_CUSTOM_PROVIDERS_JSON is invalid; custom providers skipped.")
        return []
    if not isinstance(data, list):
        return []
    result = []
    for item in data[:20]:
        if not isinstance(item, dict):
            continue
        pid = re.sub(r"[^a-z0-9_-]", "", str(item.get("id") or "").lower())[:40]
        env_name = str(item.get("api_key_env") or "").strip()
        if not pid or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", env_name):
            continue
        key = os.getenv(env_name, "") or str(_setting(env_name.lower(), "") or "")
        base = _safe_base(str(item.get("base_url") or ""))
        if key and base:
            model = str(item.get("model") or "auto").strip()
            result.append(Provider("custom-" + pid, str(item.get("name") or pid)[:80], key, base, model, str(item.get("simple_model") or model or "gpt-4o-mini"), str(item.get("complex_model") or model or "gpt-4o")))
    return result


def get_configured_providers() -> list[Provider]:
    providers: dict[str, Provider] = {}
    for spec in SPECS:
        key = next((str(_setting(k, "") or "").strip() for k in spec.keys if str(_setting(k, "") or "").strip()), "")
        if not key:
            continue
        base = _safe_base(str(_setting(spec.base_field, "") or spec.base))
        if not base:
            log.warning("AI provider %s has an invalid base URL and was skipped.", spec.id)
            continue
        model = str(_setting(spec.model_field, "auto") or "auto").strip()
        providers[spec.id] = Provider(spec.id, spec.name, key, base, model, spec.simple, spec.complex)

    legacy_key = str(_setting("ai_api_key", "") or "").strip()
    if legacy_key:
        base = _safe_base(str(_setting("ai_base_url", "https://api.openai.com/v1")))
        if base:
            providers["legacy"] = Provider("legacy", "Legacy OpenAI-compatible provider", legacy_key, base, str(_setting("ai_model", "auto") or "auto"), str(_setting("ai_fallback_model", "gpt-4o-mini")), str(_setting("ai_fallback_model", "gpt-4o")))

    for provider in _custom_providers():
        providers[provider.id] = provider

    order = [x.strip().lower() for x in str(_setting("ai_provider_order", DEFAULT_ORDER) or DEFAULT_ORDER).split(",") if x.strip()]
    ordered = [providers[x] for x in order if x in providers]
    seen = {p.id for p in ordered}
    ordered.extend(p for p in providers.values() if p.id not in seen)
    return ordered


def has_configured_chat_providers() -> bool:
    return bool(get_configured_providers())


def get_provider_overview() -> list[dict]:
    configured = {p.id: p for p in get_configured_providers()}
    now = time.monotonic()
    rows = []
    for spec in SPECS:
        p = configured.get(spec.id)
        until = _COOLDOWNS.get(spec.id, 0)
        rows.append({"id": spec.id, "name": spec.name, "configured": p is not None, "base_url_host": urlsplit(p.base if p else spec.base).hostname, "model_override": bool(p and p.model.lower() not in {"", "auto", "automatic"}), "cooldown_seconds": max(0, int(until - now))})
    for p in configured.values():
        if p.id.startswith("custom-") or p.id == "legacy":
            rows.append({"id": p.id, "name": p.name, "configured": True, "base_url_host": urlsplit(p.base).hostname, "model_override": bool(p.model.lower() not in {"", "auto", "automatic"}), "cooldown_seconds": max(0, int(_COOLDOWNS.get(p.id, 0) - now))})
    return rows


def _is_complex(text: str) -> bool:
    words = re.findall(r"\w+", text or "", flags=re.UNICODE)
    markers = ("explain", "analyze", "analyse", "compare", "debug", "code", "write", "story", "plan", "research", "why", "how", "step by step", "detail", "detailed", "implement", "architecture", "samjhao", "kyun", "tafseel")
    return len(words) > 45 or len(text or "") > 320 or any(x in (text or "").casefold() for x in markers)


async def _discover_models(client: httpx.AsyncClient, provider: Provider) -> list[str]:
    cache_key = (provider.id, provider.base)
    now = time.monotonic()
    cached = _MODEL_CACHE.get(cache_key)
    if cached and cached[0] > now:
        return cached[1]
    try:
        timeout = max(1.0, min(5.0, float(_setting("ai_model_discovery_timeout_seconds", 3))))
        response = await client.get(provider.base + "/models", headers={"Authorization": "Bearer " + provider.key}, timeout=httpx.Timeout(timeout, connect=min(2.0, timeout)))
        if not getattr(response, "is_success", 200 <= int(getattr(response, "status_code", 500)) < 300):
            _MODEL_CACHE[cache_key] = (now + 60, [])
            return []
        payload = response.json()
        data = payload.get("data", []) if isinstance(payload, dict) else []
        ids = [str(item.get("id")) for item in data if isinstance(item, dict) and item.get("id")]
        ttl = max(60, min(86400, int(_setting("ai_model_cache_seconds", 900)))) if ids else 60
        _MODEL_CACHE[cache_key] = (now + ttl, ids[:2000])
        return ids
    except (httpx.HTTPError, TypeError, ValueError):
        _MODEL_CACHE[cache_key] = (now + 60, [])
        return []


def _choose_model(provider: Provider, ids: list[str], complex_request: bool) -> str:
    if provider.model and provider.model.lower() not in {"", "auto", "automatic"}:
        return provider.model
    if provider.id in {"nara", "openrouter"}:
        return "auto/bynara" if provider.id == "nara" else "openrouter/auto"
    if provider.id == "legacy" and not complex_request and provider.simple.casefold() in {item.casefold() for item in ids}:
        return provider.simple
    ignored = ("embedding", "moderation", "transcrib", "whisper", "tts", "speech", "realtime", "image", "audio")
    usable = [m for m in ids if m and not any(x in m.lower() for x in ignored)]
    if not usable:
        return provider.complex if complex_request else provider.simple
    positive = ("pro", "reason", "thinking", "opus", "sonnet", "120b", "70b", "large", "grok-4", "deepseek-r1") if complex_request else ("flash", "fast", "instant", "mini", "nano", "8b", "small", "turbo", "lite")
    negative = ("mini", "nano", "flash", "fast", "instant", "8b") if complex_request else ("opus", "reason", "thinking", "120b", "405b", "large", "pro")
    def score(model: str):
        value = model.casefold()
        return sum(1 for x in positive if x in value) - 2 * sum(1 for x in negative if x in value), -len(value), value
    return sorted(usable, key=score, reverse=True)[0]


async def select_provider_model(client: httpx.AsyncClient, provider: Provider, text: str) -> str:
    if provider.model.lower() not in {"", "auto", "automatic"}:
        return provider.model
    ids = await _discover_models(client, provider)
    return _choose_model(provider, ids, _is_complex(text))


def _payload(model: str, messages: list[dict], max_tokens: int, temperature: float | None) -> dict:
    body = {"model": model, "messages": messages}
    if model.casefold().startswith(("gpt-6", "o1", "o3", "o4")):
        body.update({"reasoning_effort": "none", "max_completion_tokens": max(1, int(max_tokens))})
    else:
        body["max_tokens"] = max(1, int(max_tokens))
        if temperature is not None:
            body["temperature"] = temperature
    return body


def _extract_text(payload: dict) -> str | None:
    choices = payload.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return None
    content = (choices[0].get("message") or {}).get("content")
    if isinstance(content, str):
        return content.strip() or None
    if isinstance(content, list):
        parts = [str(x.get("text")) for x in content if isinstance(x, dict) and x.get("text")]
        return "".join(parts).strip() or None
    return None


def _cooldown(provider: Provider, status: int | None = None, retry_after: str | None = None):
    count = _FAILURES.get(provider.id, 0) + 1
    _FAILURES[provider.id] = count
    base = max(5, min(600, int(_setting("ai_provider_cooldown_seconds", 45))))
    delay = min(900, base * (2 ** min(count - 1, 4)))
    if status in {401, 402, 403, 404}:
        delay = max(delay, 300)
    if status == 429 and retry_after:
        try:
            delay = max(delay, min(900, int(float(retry_after))))
        except (TypeError, ValueError):
            pass
    _COOLDOWNS[provider.id] = time.monotonic() + delay


def _success(provider: Provider):
    _FAILURES.pop(provider.id, None)
    _COOLDOWNS.pop(provider.id, None)


async def chat_completion_with_fallback(client: httpx.AsyncClient, messages: list[dict], text: str, max_tokens: int, temperature: float | None = 0.9, max_attempts: int | None = None) -> dict | None:
    """Try providers in configured order, switching after timeouts, quota errors or outages."""
    providers = get_configured_providers()
    limit = max(1, min(20, int(max_attempts or _setting("ai_provider_max_attempts", 8))))
    timeout = max(2.0, min(60.0, float(_setting("ai_provider_timeout_seconds", 8))))
    attempts = 0
    for provider in providers:
        if attempts >= limit:
            break
        if _COOLDOWNS.get(provider.id, 0) > time.monotonic():
            continue
        attempts += 1
        try:
            model = await select_provider_model(client, provider, text)
            response = await client.post(provider.base + "/chat/completions", headers={"Authorization": "Bearer " + provider.key, "Content-Type": "application/json", "Accept": "application/json"}, json=_payload(model, messages, max_tokens, temperature), timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)))
            status_code = getattr(response, "status_code", None)
            is_success = getattr(response, "is_success", None)
            if is_success is None:
                if status_code is None:
                    response.raise_for_status()
                    is_success = True
                    status_code = 200
                else:
                    is_success = 200 <= int(status_code) < 300
            if not is_success:
                headers = getattr(response, "headers", {})
                _cooldown(provider, status_code, headers.get("retry-after") if hasattr(headers, "get") else None)
                log.warning("AI provider %s returned HTTP %s; trying the next provider.", provider.id, status_code)
                continue
            payload = response.json()
            content = _extract_text(payload) if isinstance(payload, dict) else None
            if not content:
                _cooldown(provider)
                log.warning("AI provider %s returned no text; trying the next provider.", provider.id)
                continue
            _success(provider)
            headers = getattr(response, "headers", {})
            return {"content": content, "provider": provider.id, "provider_name": provider.name, "provider_host": urlsplit(provider.base).hostname, "model": model, "http_status": status_code or 200, "request_id": headers.get("x-request-id", "") if hasattr(headers, "get") else ""}
        except httpx.TimeoutException:
            _cooldown(provider)
            log.warning("AI provider %s timed out; trying the next provider.", provider.id)
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
            _cooldown(provider)
            log.warning("AI provider %s failed (%s); trying the next provider.", provider.id, exc.__class__.__name__)
    return None


def reset_router_state_for_tests():
    _MODEL_CACHE.clear()
    _FAILURES.clear()
    _COOLDOWNS.clear()
