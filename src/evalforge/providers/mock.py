"""Deterministic offline provider.

WHY it exists: tests, demos and CI must not depend on a paid, rate-limited,
non-deterministic network service. A *test double* that can also simulate
failures (latency, flaky 503s) lets us test the retry/timeout code paths that
are otherwise almost impossible to hit on purpose.

params:
  responses:   {prompt: reply}  canned answers (exact prompt match)
  mode:        "echo" (default) | "upper" | "fixed"
  text:        reply for mode=fixed
  latency_ms:  artificial delay
  fail_times:  first N calls per prompt raise a retryable 503
  fatal:       always raise a non-retryable 400
"""

import asyncio
from collections import defaultdict
from typing import Any

from evalforge.providers.base import Completion, ProviderError


class MockProvider:
    name = "mock"

    def __init__(self) -> None:
        self._calls: dict[str, int] = defaultdict(int)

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
        self._calls[prompt] += 1
        if p.get("latency_ms"):
            await asyncio.sleep(float(p["latency_ms"]) / 1000)
        if p.get("fatal"):
            raise ProviderError("mock fatal error", retryable=False, status=400)
        if self._calls[prompt] <= int(p.get("fail_times", 0)):
            raise ProviderError("mock transient 503", retryable=True, status=503)

        responses: dict[str, str] = p.get("responses", {})
        if prompt in responses:
            text = responses[prompt]
        elif p.get("mode") == "fixed":
            text = p.get("text", "")
        elif p.get("mode") == "upper":
            text = prompt.upper()
        else:
            text = prompt
        return Completion(text, len(prompt.split()), len(text.split()), "end_turn")
