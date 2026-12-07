"""Server configuration, read from environment variables prefixed ``LOREFORGE_``.

There are deliberately no defaults for credentials: the server refuses to start
without an explicit database URL rather than falling back to a guessable one.
"""

from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "production"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LOREFORGE_", extra="ignore")

    database_url: SecretStr
    environment: Environment = "development"
    db_connect_timeout_seconds: int = Field(default=3, ge=1, le=30)
    db_statement_timeout_ms: int = Field(default=15_000, ge=100, le=600_000)

    # Browser origins allowed to send state-changing requests (CSRF defence).
    # JSON list in the environment, e.g. LOREFORGE_ALLOWED_ORIGINS='["https://lf.example"]'.
    allowed_origins: list[str] = Field(default_factory=list)
    # Secure cookies require HTTPS. Only local plain-HTTP development may disable this.
    cookie_secure: bool = True
    session_absolute_hours: int = Field(default=168, ge=1, le=24 * 90)
    session_idle_minutes: int = Field(default=24 * 60, ge=5, le=24 * 60 * 30)
    invitation_default_hours: int = Field(default=72, ge=1, le=24 * 30)
    invitation_max_hours: int = Field(default=24 * 30, ge=1, le=24 * 30)
    # Private asset storage: outside any served directory, never mounted statically.
    asset_dir: Path = Path("/var/lib/loreforge/assets")
    asset_max_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    asset_max_pixels: int = Field(default=40_000_000, ge=1, le=200_000_000)
    # "test_fast" lowers Argon2 cost for automated tests only.
    password_hash_profile: Literal["standard", "test_fast"] = "standard"  # noqa: S105
    # AI provider (ADR-0009). "none": AI features answer 503 and play is unaffected.
    # "mock": a local, always-abstaining stand-in for development and demos only.
    ai_provider: Literal["none", "mock"] = "none"
    # Requests per account per minute (P0-07). Live refresh polls every 3 s per panel, so
    # this leaves room for several tabs while bounding a runaway or abusive client.
    requests_per_minute: int = Field(default=300, ge=30, le=10_000)

    @model_validator(mode="after")
    def _production_guards(self) -> Self:
        if self.environment == "production":
            if not self.cookie_secure:
                raise ValueError("cookie_secure must be true in production")
            if self.password_hash_profile != "standard":  # noqa: S105
                raise ValueError("password_hash_profile must be 'standard' in production")
            if not self.allowed_origins:
                raise ValueError("allowed_origins must be set in production")
            if not self.asset_dir.is_absolute():
                raise ValueError("asset_dir must be an absolute path in production")
            if self.ai_provider == "mock":
                raise ValueError("ai_provider 'mock' is for development only")
        return self
