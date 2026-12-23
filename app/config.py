from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "JUST ENTERTAINMENT AI"
    environment: str = "development"
    secret_key: str = "change-me"
    admin_username: str = "admin"
    admin_password: str = "change-this-password"
    database_url: str = "sqlite:///./data/just_entertainment.db"
    ai_api_key: str = ""
    ai_base_url: str = "https://api.openai.com/v1"
    ai_model: str = "auto"
    ai_image_model: str = "gpt-image-2.6-flare"
    ai_fallback_model: str = "gpt-6-luna"
    ai_transcription_model: str = "gpt-transcribe"

    # Multi-provider text-chat routing. All provider keys remain optional.
    google_ai_api_key: str = ""
    gemini_api_key: str = ""
    google_ai_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    google_ai_model: str = "auto"
    xai_api_key: str = ""
    xai_base_url: str = "https://api.x.ai/v1"
    xai_model: str = "auto"
    groq_api_key: str = ""
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_model: str = "auto"
    nara_router_api_key: str = ""
    nararouter_api_key: str = ""
    nara_router_base_url: str = "https://router.bynara.id/v1"
    nara_router_model: str = "auto"
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = "auto"
    together_api_key: str = ""
    together_base_url: str = "https://api.together.ai/v1"
    together_model: str = "auto"
    hf_token: str = ""
    huggingface_api_key: str = ""
    huggingface_base_url: str = "https://router.huggingface.co/v1"
    huggingface_model: str = "auto"
    oxion_api_key: str = ""
    oxion_ai_api_key: str = ""
    oxion_base_url: str = "https://www.oxionai.com/v1"
    oxion_model: str = "auto"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "auto"
    cerebras_api_key: str = ""
    cerebras_base_url: str = "https://api.cerebras.ai/v1"
    cerebras_model: str = "auto"
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "auto"
    fireworks_api_key: str = ""
    fireworks_base_url: str = "https://api.fireworks.ai/inference/v1"
    fireworks_model: str = "auto"
    mistral_api_key: str = ""
    mistral_base_url: str = "https://api.mistral.ai/openai/v1"
    mistral_model: str = "auto"
    perplexity_api_key: str = ""
    perplexity_base_url: str = "https://api.perplexity.ai/orchestrator/v1"
    perplexity_model: str = "auto"
    sambanova_api_key: str = ""
    sambanova_base_url: str = "https://api.sambanova.ai/v1"
    sambanova_model: str = "auto"
    nvidia_api_key: str = ""
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    nvidia_model: str = "auto"
    siliconflow_api_key: str = ""
    siliconflow_base_url: str = "https://api.siliconflow.com/v1"
    siliconflow_model: str = "auto"
    nebius_api_key: str = ""
    nebius_base_url: str = "https://api.studio.nebius.com/v1"
    nebius_model: str = "auto"
    deepinfra_api_key: str = ""
    deepinfra_base_url: str = "https://api.deepinfra.com/v1/openai"
    deepinfra_model: str = "auto"
    novita_api_key: str = ""
    novita_base_url: str = "https://api.novita.ai/openai"
    novita_model: str = "auto"
    qwen_api_key: str = ""
    dashscope_api_key: str = ""
    qwen_base_url: str = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
    qwen_model: str = "auto"
    ai_provider_order: str = "google,xai,groq,nara,openrouter,together,huggingface,oxion,openai,cerebras,deepseek,fireworks,mistral,perplexity,sambanova,nvidia,siliconflow,nebius,deepinfra,novita,qwen,legacy"
    ai_provider_timeout_seconds: float = 8.0
    ai_provider_cooldown_seconds: int = 45
    ai_provider_max_attempts: int = 8
    ai_model_cache_seconds: int = 900
    ai_model_discovery_timeout_seconds: float = 3.0
    ai_custom_providers_json: str = ""
    meta_verify_token: str = "change-this-token"
    meta_app_id: str = ""
    meta_app_secret: str = ""
    meta_user_access_token: str = ""
    meta_page_id: str = ""
    meta_page_access_token: str = ""
    meta_access_token: str = ""
    instagram_account_id: str = ""
    privacy_contact_email: str = ""
    app_operator_name: str = ""
    meta_graph_version: str = "v27.0"
    meta_api_host: str = "graph.facebook.com"
    media_upload_dir: str = "./data/uploads"
    public_base_url: str = ""
    media_retention_days: int = 30
    safepay_host: str = "https://sandbox.api.getsafepay.com"
    safepay_checkout_host: str = "https://sandbox.api.getsafepay.com"
    safepay_environment: str = "sandbox"
    safepay_secret_key: str = ""
    safepay_webhook_secret: str = ""
    safepay_plan_id: str = ""
    safepay_success_url: str = ""
    safepay_cancel_url: str = ""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


def apply_openai_media_key_fallback(config: Settings) -> None:
    """Reuse the OpenAI chat credential for OpenAI-only media routes when no dedicated key is set."""
    if config.ai_api_key.strip() or not config.openai_api_key.strip():
        return

    config.ai_api_key = config.openai_api_key
    if config.ai_base_url.rstrip("/") == "https://api.openai.com/v1":
        config.ai_base_url = config.openai_base_url


settings = Settings()
apply_openai_media_key_fallback(settings)

if settings.database_url.startswith("sqlite:///"):
    path = settings.database_url.replace("sqlite:///", "", 1)
    if path and path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
