"""Provider abstraction (Adapter pattern).

The runner only knows this tiny interface; each vendor SDK/HTTP API is wrapped
in an adapter. Swapping OpenAI -> Claude -> a local Llama is a config change,
which is *the* core value of an eval tool: compare models on the same suite.
"""

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass
class Completion:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    stop_reason: str | None = None


class ProviderError(Exception):
    """``retryable`` drives the retry policy: 429/5xx/timeouts yes, 400/401 no.

    Retrying a 400 (bad request) can never succeed and just burns money.
    """

    def __init__(self, message: str, *, retryable: bool = False, status: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.status = status


class Provider(Protocol):
    name: str

    async def complete(
        self,
        prompt: str,
        *,
        model: str,
        system: str | None = None,
        max_tokens: int = 1024,
        params: dict[str, Any] | None = None,
    ) -> Completion: ...


def is_retryable_status(status: int) -> bool:
    return status == 429 or status == 408 or status >= 500
