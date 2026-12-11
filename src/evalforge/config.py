"""Typed, environment-driven configuration.

WHY: 12-factor apps read config from the environment so the *same* image runs in
dev, CI and prod. pydantic-settings validates types at startup, so a typo like
EVALFORGE_MAX_CONCURRENCY=abc crashes on boot (fail fast) instead of at 3 a.m.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EVALFORGE_", env_file=".env", extra="ignore")

    # --- storage ---------------------------------------------------------
    # SQLite for zero-setup local dev; Postgres (asyncpg) in docker-compose/prod.
    database_url: str = "sqlite+aiosqlite:///./evalforge.db"

    # --- security --------------------------------------------------------
    # Only used to bootstrap organizations. In prod, set a long random value.
    admin_token: str = "dev-admin-token"

    # --- run execution ----------------------------------------------------
    max_concurrency: int = 8          # parallel LLM calls per run (protects provider rate limits)
    case_timeout_s: float = 60.0      # hard ceiling for one test case incl. retries
    provider_max_retries: int = 3     # retries on 429/5xx/network errors
    retry_base_delay_s: float = 0.5   # exponential backoff base (full jitter)

    # --- providers ---------------------------------------------------------
    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"  # also works for Groq/Ollama/vLLM/Together
    anthropic_api_key: str | None = None

    # --- misc --------------------------------------------------------------
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
