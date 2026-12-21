"""Application configuration loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


def normalize_database_url(url: str) -> str:
    """Normalize PostgreSQL URLs to explicitly use the psycopg (v3) driver."""
    stripped = url.strip()
    if stripped.startswith("postgres://"):
        return "postgresql+psycopg://" + stripped[len("postgres://") :]
    if stripped.startswith("postgresql://"):
        return "postgresql+psycopg://" + stripped[len("postgresql://") :]
    return stripped


class Settings(BaseSettings):
    """Typed runtime settings sourced from environment and backend/.env."""

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    database_url: str = Field(..., alias="DATABASE_URL")
    jwt_secret_key: str = Field(..., alias="JWT_SECRET_KEY", min_length=16)
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    access_token_expire_minutes: int = Field(
        default=60, alias="ACCESS_TOKEN_EXPIRE_MINUTES", gt=0
    )
    eval_token_expire_minutes: int = Field(
        default=120, alias="EVAL_TOKEN_EXPIRE_MINUTES", gt=0
    )
    app_env: str = Field(default="development", alias="APP_ENV")
    cors_origins: str = Field(default="http://localhost:5173", alias="CORS_ORIGINS")
    dataset_dir: Path = Field(default=BACKEND_DIR / "data", alias="DATASET_DIR")

    @field_validator("database_url")
    @classmethod
    def _normalize_db_url(cls, value: str) -> str:
        normalized = normalize_database_url(value)
        if not normalized:
            raise ValueError("DATABASE_URL must not be empty")
        return normalized

    @field_validator("app_env")
    @classmethod
    def _validate_app_env(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"development", "test", "production"}:
            raise ValueError("APP_ENV must be one of: development, test, production")
        return normalized

    @field_validator("jwt_secret_key")
    @classmethod
    def _validate_secret_length(cls, value: str, info) -> str:  # type: ignore[no-untyped-def]
        if not value or not value.strip():
            raise ValueError("JWT_SECRET_KEY must not be empty")
        return value

    @field_validator("dataset_dir", mode="before")
    @classmethod
    def _resolve_dataset_dir(cls, value: str | Path) -> Path:
        path = Path(value)
        if not path.is_absolute():
            return (BACKEND_DIR / path).resolve()
        return path

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def validate_runtime_security(self) -> None:
        if self.app_env == "production" and len(self.jwt_secret_key) < 32:
            raise ValueError("JWT_SECRET_KEY must be at least 32 characters in production")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    settings = Settings()  # type: ignore[call-arg]
    settings.validate_runtime_security()
    return settings
