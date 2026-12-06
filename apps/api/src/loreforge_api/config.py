"""Server configuration, read from environment variables prefixed ``LOREFORGE_``.

There are deliberately no defaults for credentials: the server refuses to start
without an explicit database URL rather than falling back to a guessable one.
"""

from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "production"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LOREFORGE_", extra="ignore")

    database_url: SecretStr
    environment: Environment = "development"
    db_connect_timeout_seconds: int = Field(default=3, ge=1, le=30)
    db_statement_timeout_ms: int = Field(default=15_000, ge=100, le=600_000)
