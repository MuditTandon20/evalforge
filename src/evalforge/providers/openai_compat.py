"""Adapter for any OpenAI-compatible /chat/completions endpoint.

One adapter covers OpenAI, Groq, Together, Fireworks, OpenRouter and local
servers (Ollama, vLLM, LM Studio) — just change ``base_url``. That is why we
talk raw HTTP here: a single shared ``httpx.AsyncClient`` (connection pooling,
keep-alive) instead of N vendor SDKs.
"""

from typing import Any

import httpx

from evalforge.providers.base import Completion, ProviderError, is_retryable_status


class OpenAICompatProvider:
    name = "openai"

    def __init__(self, client: httpx.AsyncClient, base_url: str, api_key: str | None):
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key

    async def complete(
        self,
        prompt: str,
        *,
        model: str,
        system: str | None = None,
        max_tokens: int = 1024,
        params: dict[str, Any] | None = None,
    ) -> Completion:
        p = params or {}
        messages = ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": prompt}
        ]
        body: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": max_tokens}
        if "temperature" in p:
            body["temperature"] = p["temperature"]
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        try:
            r = await self._client.post(f"{self._base_url}/chat/completions", json=body, headers=headers)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            raise ProviderError(f"network error: {e!r}", retryable=True) from e
        if r.status_code >= 400:
            raise ProviderError(
                f"HTTP {r.status_code}: {r.text[:300]}",
                retryable=is_retryable_status(r.status_code),
                status=r.status_code,
            )
        data = r.json()
        choice = data["choices"][0]
        usage = data.get("usage") or {}
        return Completion(
            text=choice["message"].get("content") or "",
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            stop_reason=choice.get("finish_reason"),
        )
