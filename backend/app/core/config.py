from functools import lru_cache
from typing import Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    """Application settings loaded from environment variables and the .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    APP_NAME: str = "Research Agent"
    APP_ENV: Literal["local", "staging", "prod"] = "local"
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"
    LOG_FILE: str | None = None
    LOG_TIMEZONE: str = "Asia/Kolkata"
    DATABASE_URL: str = Field(repr=False)
    TEST_DATABASE_URL: str | None = Field(default=None, repr=False)
    PAUSE_TTL_HOURS: int = Field(default=24, gt=0)
    HISTORY_TTL_HOURS: int = Field(default=24, gt=0)
    PROVIDER_TTL_HOURS: int | None = Field(default=None, gt=0)
    CURSOR_SIGNING_KEY: SecretStr | None = Field(default=None, min_length=32, repr=False)
    API_TOKENS: dict[str, SecretStr] = Field(default_factory=dict, repr=False)
    GEMINI_API_KEY: SecretStr | None = Field(default=None, repr=False, min_length=1)
    ADZUNA_APP_ID: SecretStr | None = Field(default=None, repr=False, min_length=1)
    ADZUNA_APP_KEY: SecretStr | None = Field(default=None, repr=False, min_length=1)
    JOBS_MAX_REQUESTS: int = Field(default=1, ge=1, le=26)
    JOBS_PAGE_SIZE: int = Field(default=20, ge=1, le=50)
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_ECHO: bool = False
    DB_HEALTHCHECK_TIMEOUT_SECONDS: float = Field(default=2.0, gt=0)
    CORS_ORIGINS: list[str] = ["http://localhost:3000"]
    CORS_ALLOW_CREDENTIALS: bool = True

    @field_validator("API_TOKENS")
    @classmethod
    def validate_tokens(cls, tokens: dict[str, SecretStr]) -> dict[str, SecretStr]:
        """Ensure API tokens are distinct, printable ASCII strings of at least 16 chars."""
        if any(not owner or "." in owner or "\x00" in owner for owner in tokens):
            raise ValueError("Use nonempty Store owner IDs without periods or NUL bytes")

        values = [token.get_secret_value() for token in tokens.values()]

        if len(set(values)) != len(values) or any(
            not value.isascii() or not value.isprintable() or " " in value or len(value) < 16
            for value in values
        ):
            raise ValueError("Use distinct random ASCII bearer tokens of at least 16 characters")

        return tokens

    @field_validator("LOG_TIMEZONE")
    @classmethod
    def validate_log_timezone(cls, value: str) -> str:
        """Ensure LOG_TIMEZONE is a valid IANA timezone identifier."""
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
            raise ValueError(f"Invalid IANA timezone for LOG_TIMEZONE: {value!r}") from exc

        return value

    @field_validator("DATABASE_URL", "TEST_DATABASE_URL")
    @classmethod
    def validate_database_url(cls, value: str | None) -> str | None:
        """Ensure configured database URLs use the postgresql+asyncpg driver."""
        if value is None:
            return None

        try:
            url = make_url(value)
        except (ArgumentError, ValueError):
            raise ValueError("Database URL must use postgresql+asyncpg://") from None

        if url.drivername != "postgresql+asyncpg":
            raise ValueError("Database URL must use postgresql+asyncpg://")

        return value

    @model_validator(mode="after")
    def validate_cors(self) -> Self:
        """Reject wildcard CORS origins when credentialed requests are enabled."""
        if self.CORS_ALLOW_CREDENTIALS and "*" in self.CORS_ORIGINS:
            raise ValueError("CORS_ORIGINS must list explicit origins when credentials are allowed")

        return self


@lru_cache
def get_settings() -> Settings:
    """Return the cached application Settings instance."""
    # BaseSettings loads required fields from the configured environment sources.
    return Settings.model_validate({})
