"""All configuration comes from environment variables, validated once at start-up."""

import json
import os
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

DEV_SECRET = "dev-only-secret-change-me-please-32-chars"  # noqa: S105 - refused in production


class ModelPrice(BaseModel):
    """US dollars per one million tokens."""

    input: float = Field(ge=0)
    output: float = Field(ge=0)


class Settings(BaseModel):
    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    database_url: str = "postgresql+psycopg://signoff:signoff@localhost:5432/signoff"
    redis_url: str = "redis://localhost:6379/0"
    app_url: str = "http://localhost:3000"

    jwt_secret: str = DEV_SECRET
    access_token_minutes: int = 15
    refresh_token_days: int = 14
    require_email_verification: bool = False

    # "demo" needs no key: it is extractive and deterministic, and is labelled as such in the UI.
    llm_provider: Literal["demo", "openai"] = "demo"
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    embedding_provider: Literal["local", "openai"] = "local"
    embedding_model: str = "text-embedding-3-small"
    model_pricing: dict[str, ModelPrice] = {}

    # Wikipedia needs no key. Tavily searches the whole web.
    search_provider: Literal["wikipedia", "tavily"] = "wikipedia"
    tavily_api_key: str = ""

    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = False
    email_from: str = "signoff@example.com"

    max_upload_mb: int = 10
    default_monthly_token_limit: int = 2_000_000
    max_parallel_nodes: int = 4
    lease_seconds: int = 60
    approval_timeout_hours: int = 72
    api_rate_limit_per_minute: int = 240

    @field_validator("model_pricing", mode="before")
    @classmethod
    def _parse_pricing(cls, value: object) -> object:
        return json.loads(value or "{}") if isinstance(value, str) else value

    @model_validator(mode="after")
    def _check(self) -> "Settings":
        if self.environment == "production" and (
            self.jwt_secret == DEV_SECRET or len(self.jwt_secret) < 32
        ):
            raise ValueError("JWT_SECRET must be a private value of at least 32 characters")
        if self.llm_provider == "openai" and not self.llm_api_key:
            raise ValueError("LLM_API_KEY is required when LLM_PROVIDER=openai")
        if self.embedding_provider == "openai" and not self.llm_api_key:
            raise ValueError("LLM_API_KEY is required when EMBEDDING_PROVIDER=openai")
        if self.search_provider == "tavily" and not self.tavily_api_key:
            raise ValueError("TAVILY_API_KEY is required when SEARCH_PROVIDER=tavily")
        return self


@lru_cache
def get_settings() -> Settings:
    env = {
        name: os.environ[name.upper()]
        for name in Settings.model_fields
        if os.environ.get(name.upper(), "") != ""
    }
    return Settings.model_validate(env)
