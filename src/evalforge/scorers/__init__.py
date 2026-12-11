"""Scorers: pure functions that judge one LLM output.

Pattern: *Strategy + Registry*. Each scorer is registered under a string name
so suites (YAML/JSON) can reference them declaratively, and adding a new
scorer never touches the runner (Open/Closed principle).
"""

from evalforge.scorers import builtin, judge  # noqa: F401  (side effect: registration)
from evalforge.scorers.base import REGISTRY, ScoreContext, ScoreResult, get_scorer, register

__all__ = ["REGISTRY", "ScoreContext", "ScoreResult", "get_scorer", "register"]
