"""Application settings loaded strictly from environment variables."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    log_level: str = "INFO"

    database_url: str

    token_encryption_key: str
    n8n_webhook_secret: str
    internal_callback_secret: str

    n8n_webhook_url: str
    backend_internal_base_url: str = "http://backend:8000"
    analysis_running_timeout_seconds: int = 300

    google_client_id: str
    google_client_secret: str
    google_oauth_redirect_uri: str = "http://localhost:8000/api/v1/email/oauth/callback"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
