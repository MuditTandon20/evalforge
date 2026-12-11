"""Provider factory (Factory pattern): string name in a run config -> adapter."""

import httpx

from evalforge.config import Settings
from evalforge.providers.base import Completion, Provider, ProviderError
from evalforge.providers.mock import MockProvider

SUPPORTED_PROVIDERS = {"mock", "openai", "anthropic"}


def build_provider(name: str, settings: Settings, http: httpx.AsyncClient) -> Provider:
    if name == "mock":
        return MockProvider()
    if name == "openai":
        from evalforge.providers.openai_compat import OpenAICompatProvider

        return OpenAICompatProvider(http, settings.openai_base_url, settings.openai_api_key)
    if name == "anthropic":
        from evalforge.providers.anthropic_provider import AnthropicProvider

        return AnthropicProvider(settings.anthropic_api_key)
    raise ProviderError(f"unknown provider '{name}'. supported: {sorted(SUPPORTED_PROVIDERS)}")


__all__ = ["Completion", "Provider", "ProviderError", "SUPPORTED_PROVIDERS", "build_provider"]
