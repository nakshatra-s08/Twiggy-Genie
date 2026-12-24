"""Application configuration loaded from environment variables."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent

# Documented city-centre fallback coordinates computed as the arithmetic mean
# of the 20 restaurants per city in twiggy_genie_v1/restaurants.json.
CITY_CENTRES: dict[str, tuple[float, float]] = {
    "bengaluru": (12.9680, 77.5871),
    "chennai": (13.0689, 80.2747),
    "delhi": (28.6225, 77.2146),
    "hyderabad": (17.3892, 78.4804),
    "mumbai": (19.0590, 72.8782),
    "pune": (18.5116, 73.8745),
}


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

    # Commerce engine configuration (Phase 2)
    assumed_delivery_speed_kmh: float = Field(
        default=22.0, alias="ASSUMED_DELIVERY_SPEED_KMH", gt=0
    )
    delivery_fee_inr: Decimal = Field(
        default=Decimal("0.00"), alias="DELIVERY_FEE_INR", ge=0
    )
    confirmation_ttl_seconds: int = Field(
        default=300, alias="CONFIRMATION_TTL_SECONDS", gt=0
    )
    high_value_threshold_inr: Decimal = Field(
        default=Decimal("2000.00"), alias="HIGH_VALUE_THRESHOLD_INR", gt=0
    )
    mcp_enable_dns_rebinding_protection: bool = Field(
        default=False, alias="MCP_ENABLE_DNS_REBINDING_PROTECTION"
    )

    # Genie AI agent configuration (Phase 3/5 — Gemini API key is server-side only)
    gemini_api_key: str | None = Field(default=None, alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-3.5-flash-lite", alias="GEMINI_MODEL")
    gemini_max_retries: int = Field(default=3, alias="GEMINI_MAX_RETRIES", ge=0, le=5)
    gemini_retry_base_seconds: float = Field(
        default=1.0, alias="GEMINI_RETRY_BASE_SECONDS", gt=0, le=10
    )
    gemini_retry_max_seconds: float = Field(
        default=12.0, alias="GEMINI_RETRY_MAX_SECONDS", gt=0, le=60
    )
    gemini_request_timeout_seconds: float = Field(
        default=45.0, alias="GEMINI_REQUEST_TIMEOUT_SECONDS", gt=0, le=120
    )
    agent_max_tool_steps: int = Field(default=6, alias="AGENT_MAX_TOOL_STEPS", ge=1, le=12)
    agent_history_limit: int = Field(default=20, alias="AGENT_HISTORY_LIMIT", ge=2, le=50)
    agent_timeout_seconds: float = Field(default=45.0, alias="AGENT_TIMEOUT_SECONDS", gt=0)

    # Phase 6 Razorpay payment configuration (server-side secrets — never expose to frontend)
    razorpay_key_id: str | None = Field(default=None, alias="RAZORPAY_KEY_ID")
    razorpay_key_secret: str | None = Field(default=None, alias="RAZORPAY_KEY_SECRET")
    razorpay_webhook_secret: str | None = Field(default=None, alias="RAZORPAY_WEBHOOK_SECRET")
    razorpay_api_base_url: str = Field(
        default="https://api.razorpay.com/v1", alias="RAZORPAY_API_BASE_URL"
    )
    razorpay_timeout_seconds: float = Field(
        default=15.0, alias="RAZORPAY_TIMEOUT_SECONDS", gt=0, le=60
    )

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
    def _validate_secret_length(cls, value: str) -> str:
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
