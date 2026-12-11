from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from evalforge.providers.base import Completion


@dataclass(frozen=True)
class ScoreContext:
    input: str
    output: str
    expected: str | None
    latency_ms: float
    # Injected so LLM-as-judge can call a model without importing the runner.
    judge: Callable[[str, dict[str, Any]], Awaitable[Completion]] | None = None


@dataclass
class ScoreResult:
    scorer: str
    score: float  # always normalised to [0, 1] so different scorers are comparable
    passed: bool
    detail: str = ""
    weight: float = 1.0
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "scorer": self.scorer,
            "score": round(self.score, 4),
            "passed": self.passed,
            "detail": self.detail,
            "weight": self.weight,
            **({"extra": self.extra} if self.extra else {}),
        }


Scorer = Callable[[ScoreContext, dict[str, Any]], Awaitable[ScoreResult]]
REGISTRY: dict[str, Scorer] = {}


def register(name: str) -> Callable[[Scorer], Scorer]:
    def deco(fn: Scorer) -> Scorer:
        if name in REGISTRY:
            raise ValueError(f"duplicate scorer {name}")
        REGISTRY[name] = fn
        return fn

    return deco


def get_scorer(name: str) -> Scorer:
    try:
        return REGISTRY[name]
    except KeyError:
        raise KeyError(f"unknown scorer '{name}'. available: {sorted(REGISTRY)}") from None
