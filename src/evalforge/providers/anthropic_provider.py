"""Adapter for Claude via the official ``anthropic`` Python SDK.

Decisions worth knowing for interviews:
* We use the official SDK (typed errors, auth resolution) rather than raw HTTP.
* SDK-level retries are disabled (``max_retries=0``) because EvalForge owns the
  retry policy centrally (runner.call_with_retries). Two retry layers stacked on
  top of each other multiply attempts and make latency numbers meaningless.
* We deliberately do NOT enable server-side refusal *fallbacks* here: an eval
  must measure exactly the model under test. A refusal is recorded as an
  outcome (stop_reason="refusal") that the suite can assert on.
* Current Claude models reject sampling params like ``temperature``; depth is
  controlled with ``effort`` (low|medium|high|xhigh|max) instead.
"""

from typing import Any

from evalforge.providers.base import Completion, ProviderError, is_retryable_status


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str | None = None):
        try:
            import anthropic
        except ImportError as e:  # optional dependency
            raise ProviderError("install extra: pip install 'evalforge[anthropic]'") from e
        self._sdk = anthropic
        # api_key=None -> SDK resolves ANTHROPIC_API_KEY / `ant auth login` profile.
        self._client = anthropic.AsyncAnthropic(api_key=api_key, max_retries=0)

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
        kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system:
            kwargs["system"] = system
        if p.get("effort"):
            kwargs["output_config"] = {"effort": p["effort"]}
        sdk = self._sdk
        try:
            resp = await self._client.messages.create(**kwargs)
        except sdk.RateLimitError as e:
            raise ProviderError(f"rate limited: {e}", retryable=True, status=429) from e
        except sdk.APIStatusError as e:
            raise ProviderError(
                f"HTTP {e.status_code}: {e}", retryable=is_retryable_status(e.status_code), status=e.status_code
            ) from e
        except sdk.APIConnectionError as e:  # includes timeouts
            raise ProviderError(f"connection error: {e}", retryable=True) from e

        text = "".join(b.text for b in resp.content if b.type == "text")
        return Completion(
            text=text,
            input_tokens=resp.usage.input_tokens,
            output_tokens=resp.usage.output_tokens,
            stop_reason=resp.stop_reason,
        )
