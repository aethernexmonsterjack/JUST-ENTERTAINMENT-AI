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


settings = Settings()

if settings.database_url.startswith("sqlite:///"):
    path = settings.database_url.replace("sqlite:///", "", 1)
    if path and path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
