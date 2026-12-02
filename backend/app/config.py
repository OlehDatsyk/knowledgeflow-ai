"""Application settings, loaded from environment variables (and an optional .env file)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_SECRET = "dev-only-insecure-secret-change-me-0123456789"  # noqa: S105 - rejected in production


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "KnowledgeFlow AI"
    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"

    # Database
    database_url: str = "postgresql+psycopg://knowledgeflow:knowledgeflow@127.0.0.1:5442/knowledgeflow"
    db_pool_size: int = 5
    db_max_overflow: int = 5
    run_migrations_on_start: bool = False

    # Auth
    jwt_secret_key: str = DEV_JWT_SECRET
    encryption_key: str | None = None  # separate key for stored provider credentials (recommended)
    access_token_minutes: int = 15
    refresh_token_days: int = 14
    password_reset_minutes: int = 30
    registration_enabled: bool = True
    cookie_secure: bool | None = None  # default: secure in production or when BACKEND_URL is https

    # URLs / CORS
    frontend_url: str = "http://localhost:5173"
    backend_url: str = "http://localhost:8000"
    cors_origins: str = ""  # extra comma-separated origins
    frontend_dist: str | None = None  # serve the built SPA from FastAPI when set
    render_external_url: str | None = None  # set automatically by Render (https://<service>.onrender.com)

    # Storage
    storage_backend: Literal["database", "local", "s3"] = "database"
    local_storage_path: str = "./data/uploads"
    object_storage_endpoint: str | None = None
    object_storage_bucket: str | None = None
    object_storage_access_key: str | None = None
    object_storage_secret_key: str | None = None
    object_storage_region: str = "auto"
    download_url_ttl_seconds: int = 300

    # Upload / parser limits
    max_upload_mb: int = 20
    max_files_per_upload: int = 10
    max_pdf_pages: int = 1500
    max_extracted_chars: int = 3_000_000
    max_spreadsheet_rows: int = 50_000
    max_zip_uncompressed_mb: int = 200
    max_zip_entries: int = 5_000

    # Quotas (per workspace)
    quota_storage_mb: int = 500
    quota_documents: int = 1_000
    quota_chat_requests_per_day: int = 300
    quota_embedding_tokens_per_month: int = 5_000_000
    quota_generation_tokens_per_month: int = 2_000_000
    usage_warning_ratio: float = 0.8

    # Background jobs
    embedded_worker: bool = True
    worker_poll_seconds: float = 2.0
    job_visibility_timeout_seconds: int = 900
    job_max_attempts: int = 3

    # AI providers
    platform_ai_keys_enabled: bool = False  # share the env keys below with every workspace
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    gemini_api_key: str | None = None
    embedding_provider: Literal["local", "openai", "gemini"] = "local"
    embedding_model: str = "local-hash-384"
    embedding_dimensions: int | None = None
    ai_provider: Literal["openai", "anthropic", "gemini"] | None = None
    ai_model: str | None = None
    provider_timeout_seconds: float = 60.0
    embedding_batch_size: int = 64

    # Email (password reset)
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    smtp_starttls: bool = True

    # Rate limiting
    rate_limit_enabled: bool = True

    @field_validator("database_url")
    @classmethod
    def _normalise_db_url(cls, value: str) -> str:
        # Render/Heroku style URLs -> SQLAlchemy psycopg3 driver
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value[len(prefix) :]
        return value

    @field_validator("ai_provider", mode="before")
    @classmethod
    def _empty_provider(cls, value: object) -> object:
        return None if value in ("", "none", None) else value

    @model_validator(mode="after")
    def _render_defaults(self) -> Settings:
        # On Render the SPA and API share one public URL; use it unless the URLs were set explicitly.
        if self.render_external_url:
            url = self.render_external_url.rstrip("/")
            if "frontend_url" not in self.model_fields_set:
                self.frontend_url = url
            if "backend_url" not in self.model_fields_set:
                self.backend_url = url
        return self

    @model_validator(mode="after")
    def _production_checks(self) -> Settings:
        if self.app_env == "production":
            if self.jwt_secret_key == DEV_JWT_SECRET or len(self.jwt_secret_key) < 32:
                raise ValueError("JWT_SECRET_KEY must be set to a random value of at least 32 characters")
            if self.storage_backend == "s3" and not (
                self.object_storage_bucket
                and self.object_storage_access_key
                and self.object_storage_secret_key
            ):
                raise ValueError("STORAGE_BACKEND=s3 requires OBJECT_STORAGE_BUCKET/ACCESS_KEY/SECRET_KEY")
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def secure_cookies(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.is_production or self.backend_url.startswith("https://")

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def allowed_origins(self) -> list[str]:
        origins = {self.frontend_url.rstrip("/")}
        origins.update(o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip())
        return sorted(o for o in origins if o)

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)


@lru_cache
def get_settings() -> Settings:
    return Settings()
