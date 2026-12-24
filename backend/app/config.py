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
    eval_token_enabled: bool = Field(default=False, alias="EVAL_TOKEN_ENABLED")
    eval_api_key: str | None = Field(default=None, alias="EVAL_API_KEY")
    eval_max_accounts: int = Field(default=500, alias="EVAL_MAX_ACCOUNTS", ge=1)
    eval_rate_limit_per_minute: int = Field(
        default=10, alias="EVAL_RATE_LIMIT_PER_MINUTE", ge=1
    )
    eval_account_ttl_minutes: int = Field(
        default=120, alias="EVAL_ACCOUNT_TTL_MINUTES", ge=1
    )
    auth_rate_limit_enabled: bool = Field(default=True, alias="AUTH_RATE_LIMIT_ENABLED")
    signup_rate_limit_per_minute: int = Field(
        default=10, alias="SIGNUP_RATE_LIMIT_PER_MINUTE", ge=1
    )
    login_rate_limit_per_minute: int = Field(
        default=20, alias="LOGIN_RATE_LIMIT_PER_MINUTE", ge=1
    )
    sse_db_poll_seconds: float = Field(
        default=2.0, alias="SSE_DB_POLL_SECONDS", ge=0.0, le=30.0
    )
    gps_freshness_seconds: int = Field(
        default=60, alias="GPS_FRESHNESS_SECONDS", ge=5, le=3600
    )
    trusted_proxy_ips: str = Field(default="", alias="TRUSTED_PROXY_IPS")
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

    @property
    def trusted_proxy_list(self) -> list[str]:
        return [item.strip() for item in self.trusted_proxy_ips.split(",") if item.strip()]

    def validate_runtime_security(self) -> None:
        if self.app_env != "production":
            return

        from urllib.parse import urlparse

        # Reject SQLite in production.
        if self.database_url.strip().lower().startswith("sqlite"):
            raise ValueError("SQLite DATABASE_URL is not allowed in production")

        lower_secret = self.jwt_secret_key.strip().lower()
        weak_markers = (
            "change-me",
            "changeme",
            "placeholder",
            "replace-with",
            "your-secret",
            "dev-secret",
            "test-secret",
            "example",
        )
        if len(self.jwt_secret_key) < 32 or any(marker in lower_secret for marker in weak_markers):
            raise ValueError(
                "JWT_SECRET_KEY must be a strong, non-placeholder secret of at least 32 characters in production"
            )

        origins = self.cors_origin_list
        if not origins or any(origin == "*" for origin in origins):
            raise ValueError(
                "CORS_ORIGINS must specify explicit allowed origins (never '*') in production"
            )
        for origin in origins:
            parsed = urlparse(origin)
            host = (parsed.hostname or "").lower()
            if parsed.scheme != "https":
                raise ValueError(
                    f"CORS_ORIGINS must use https:// in production (got '{origin}')"
                )
            if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
                raise ValueError(
                    f"CORS_ORIGINS must not allow localhost/loopback origins in production (got '{origin}')"
                )

        has_rzp_id = bool((self.razorpay_key_id or "").strip())
        has_rzp_secret = bool((self.razorpay_key_secret or "").strip())
        if has_rzp_id != has_rzp_secret:
            raise ValueError(
                "RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET must both be set together or both omitted"
            )
        if has_rzp_id and not (self.razorpay_webhook_secret or "").strip():
            raise ValueError(
                "RAZORPAY_WEBHOOK_SECRET is required when Razorpay credentials are configured in production"
            )

        if self.eval_token_enabled and len((self.eval_api_key or "").strip()) < 16:
            raise ValueError(
                "EVAL_API_KEY (at least 16 characters) is required when EVAL_TOKEN_ENABLED=true in production"
            )

        import hashlib
        import os

        # SHA-256 digests of retired legacy demo passwords so literals never stay in source.
        banned_hashes = frozenset(
            {
                "b9c97969e5082e4d3ef6a6a8c67e5f6e86fdcfca9cb8272b7556b4d2553a1d73",
                "d24ea05525096c1f2159a29368186df29172cc9bc183ff8b8a7d079f565772e5",
                "d54df140b4ff25e363c9e95a3cb0d0e0a7c76d50d4d3ff36243be276645e2e66",
            }
        )

        for env_name in (
            "DEMO_OPERATOR_R001_PASSWORD",
            "DEMO_OPERATOR_R002_PASSWORD",
            "DEMO_DELIVERY_OPERATOR_PASSWORD",
        ):
            val = os.getenv(env_name, "").strip()
            if val and hashlib.sha256(val.encode("utf-8")).hexdigest() in banned_hashes:
                raise ValueError(
                    f"{env_name} uses a retired default demo password and must be rotated in production"
                )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    settings = Settings()  # type: ignore[call-arg]
    settings.validate_runtime_security()
    return settings
