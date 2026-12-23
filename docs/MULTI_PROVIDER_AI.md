# Multi-provider AI chat setup

The text-chat router supports optional API keys for providers that expose an OpenAI-compatible Chat Completions API. Add only providers you own and have enabled; no provider keys are bundled with the app. API base URLs below are the defaults used by this repository.

## Provider keys and API bases

| Provider | Railway key variable | OpenAI-compatible API base |
|---|---|---|
| Google AI Studio / Gemini | `GOOGLE_AI_API_KEY` or `GEMINI_API_KEY` | `https://generativelanguage.googleapis.com/v1beta/openai` |
| xAI / Grok | `XAI_API_KEY` | `https://api.x.ai/v1` |
| Groq | `GROQ_API_KEY` | `https://api.groq.com/openai/v1` |
| NaraRouter | `NARA_ROUTER_API_KEY` or `NARAROUTER_API_KEY` | `https://router.bynara.id/v1` |
| OpenRouter | `OPENROUTER_API_KEY` | `https://openrouter.ai/api/v1` |
| Together AI | `TOGETHER_API_KEY` | `https://api.together.ai/v1` |
| Hugging Face Inference Providers | `HF_TOKEN` or `HUGGINGFACE_API_KEY` | `https://router.huggingface.co/v1` |
| Oxion AI | `OXION_API_KEY` or `OXION_AI_API_KEY` | `https://www.oxionai.com/v1` |
| OpenAI | `OPENAI_API_KEY` | `https://api.openai.com/v1` |
| Cerebras | `CEREBRAS_API_KEY` | `https://api.cerebras.ai/v1` |
| DeepSeek | `DEEPSEEK_API_KEY` | `https://api.deepseek.com` |
| Fireworks AI | `FIREWORKS_API_KEY` | `https://api.fireworks.ai/inference/v1` |
| Mistral | `MISTRAL_API_KEY` | `https://api.mistral.ai/openai/v1` |
| Perplexity Orchestrator (chat) | `PERPLEXITY_API_KEY` | `https://api.perplexity.ai/orchestrator/v1` |
| SambaNova | `SAMBANOVA_API_KEY` | `https://api.sambanova.ai/v1` |
| NVIDIA NIM | `NVIDIA_API_KEY` | `https://integrate.api.nvidia.com/v1` |
| SiliconFlow | `SILICONFLOW_API_KEY` | `https://api.siliconflow.com/v1` |
| Nebius AI Studio | `NEBIUS_API_KEY` | `https://api.studio.nebius.com/v1` |
| DeepInfra | `DEEPINFRA_API_KEY` | `https://api.deepinfra.com/v1/openai` |
| Novita AI | `NOVITA_API_KEY` | `https://api.novita.ai/openai` |
| Alibaba Model Studio / Qwen (Singapore) | `QWEN_API_KEY` or `DASHSCOPE_API_KEY` | `https://dashscope-intl.aliyuncs.com/compatible-mode/v1` |

Important endpoint details:
- Mistral's native `/v1` API is not the OpenAI-compatible route used by this app. The compatible endpoint is `/openai/v1`.
- Perplexity separates its APIs. This app sends OpenAI Chat Completions requests, so it uses the Orchestrator base `/orchestrator/v1`, not the Agent API base `/v1`.
- Novita's OpenAI-compatible base is `https://api.novita.ai/openai`; the older `/v3/openai` path is not the current SDK base.
- Qwen/DashScope URLs are region-specific. The Singapore/international base above must match the region in which the API key was created. Use the matching regional base for keys created elsewhere.

Provider-specific overrides use the matching `<PROVIDER>_BASE_URL` and `<PROVIDER>_MODEL` names from `.env.example`. Keep model variables set to `auto` to let the router inspect the provider's model catalog where supported; only pin an exact model ID when needed.

## Routing behaviour

Default priority is Google AI Studio → xAI/Grok → Groq → NaraRouter → OpenRouter → Together AI → Hugging Face → Oxion AI → the other configured providers. Change the comma-separated `AI_PROVIDER_ORDER` value to alter the order. This is a priority/fallback chain rather than a simultaneous response ensemble, avoiding duplicate provider charges and unnecessary latency.

For `auto` models, the router reads the provider model catalog where available and selects a faster/mini/flash model for everyday short chat and a stronger/reasoning model for complex prompts. NaraRouter and OpenRouter use their respective router auto model IDs. A provider's `*_MODEL` variable can pin an exact model instead.

A timeout, 429/rate limit, quota or billing error, authorization/model error, server error or invalid response moves the request to the next configured provider. The failing provider enters an exponential temporary cooldown; it becomes eligible again later. Provider attempts and request timeouts are bounded.

Optional tuning variables:
- `AI_PROVIDER_TIMEOUT_SECONDS=8`
- `AI_PROVIDER_MAX_ATTEMPTS=8`
- `AI_PROVIDER_COOLDOWN_SECONDS=45`
- `AI_MODEL_CACHE_SECONDS=900`
- `AI_PROVIDER_ORDER=google,xai,groq,nara,openrouter,together,huggingface,oxion,...`

## Custom OpenAI-compatible providers

Set `AI_CUSTOM_PROVIDERS_JSON` to a JSON array. Each entry needs an `id`, `name`, HTTPS `base_url`, `api_key_env` and optional `model`, `simple_model`, `complex_model`. Put the actual key in a separate Railway variable named by `api_key_env`; never include a secret inside the JSON string. At most 20 custom providers are loaded. HTTP is allowed only for localhost development.

```json
[
  {
    "id": "my-router",
    "name": "My compatible router",
    "base_url": "https://api.example.com/v1",
    "api_key_env": "MY_ROUTER_API_KEY",
    "model": "auto"
  }
]
```

## Keep media features working

This router is for OpenAI-compatible text chat completions. `AI_API_KEY` and `AI_BASE_URL` are the compatibility route for image generation, image editing, vision and audio transcription. When `AI_API_KEY` is blank but `OPENAI_API_KEY` is configured, the app reuses `OPENAI_API_KEY` and `OPENAI_BASE_URL` for these OpenAI-only media/creator routes; a dedicated `AI_API_KEY` always takes priority. Other providers' chat keys do not automatically grant access to OpenAI media endpoints. Your provider account must still have access/credits for the selected media models.

## Secure setup

1. Open the Railway service's **Variables** tab.
2. Add one or more provider key variables from the table above. Never send keys through ChatGPT or commit them to GitHub.
3. Keep `AI_PROVIDER_ORDER` as-is initially, or adjust it to your preferred primary/fallback order.
4. Run the admin panel's live AI chat diagnostic. It reports configured provider names and the selected model, never secret values.
5. Leave each provider's `*_MODEL` as `auto` unless you want to pin an exact model ID.

Model availability, permissions, quota, billing and regional support are controlled by each provider account. A configured key does not guarantee credits or access to every model.
