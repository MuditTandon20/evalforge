"""Deterministic scorers. Cheap, fast, reproducible -> use these first.

Rule of thumb (taught in docs/05-LEARNING-PATH.md): reach for an LLM judge
only when no deterministic check can express the requirement. Deterministic
checks are free, never flaky, and explainable in a bug report.
"""

import json
import re
from collections import Counter
from typing import Any

from evalforge.scorers.base import ScoreContext, ScoreResult, register


def _norm(text: str, case_sensitive: bool) -> str:
    text = " ".join(text.split())
    return text if case_sensitive else text.lower()


@register("exact_match")
async def exact_match(ctx: ScoreContext, p: dict[str, Any]) -> ScoreResult:
    expected = p.get("value", ctx.expected)
    if expected is None:
        return ScoreResult("exact_match", 0.0, False, "no expected value")
    cs = p.get("case_sensitive", False)
    ok = _norm(ctx.output, cs) == _norm(expected, cs)
    return ScoreResult("exact_match", float(ok), ok, "" if ok else "output != expected")


@register("contains")
async def contains(ctx: ScoreContext, p: dict[str, Any]) -> ScoreResult:
    values = p.get("values") or ([ctx.expected] if ctx.expected else [])
    if not values:
        return ScoreResult("contains", 0.0, False, "no values configured")
    cs = p.get("case_sensitive", False)
    out = _norm(ctx.output, cs)
    missing = [v for v in values if _norm(v, cs) not in out]
    score = 1 - len(missing) / len(values)  # partial credit
    return ScoreResult("contains", score, not missing, f"missing: {missing}" if missing else "")


@register("not_contains")
async def not_contains(ctx: ScoreContext, p: dict[str, Any]) -> ScoreResult:
    """Guardrail checks: leaked secrets, competitor names, 'As an AI language model'..."""
    values = p.get("values", [])
    cs = p.get("case_sensitive", False)
    out = _norm(ctx.output, cs)
    found = [v for v in values if _norm(v, cs) in out]
    return ScoreResult("not_contains", float(not found), not found, f"found: {found}" if found else "")


@register("regex")
async def regex(ctx: ScoreContext, p: dict[str, Any]) -> ScoreResult:
    flags = 0 if p.get("case_sensitive", False) else re.IGNORECASE
    ok = re.search(p["pattern"], ctx.output, flags | re.DOTALL) is not None
    return ScoreResult("regex", float(ok), ok, "" if ok else f"no match for /{p['pattern']}/")


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


@register("json_valid")
async def json_valid(ctx: ScoreContext, p: dict[str, Any]) -> ScoreResult:
    """Output must be JSON (code fences tolerated) and contain required keys."""
    raw = _FENCE.sub("", ctx.output.strip())
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        return ScoreResult("json_valid", 0.0, False, f"invalid json: {e.msg}")
    required = p.get("required_keys", [])
    if not required:
        return ScoreResult("json_valid", 1.0, True)
    if not isinstance(data, dict):
        return ScoreResult("json_valid", 0.0, False, "json is not an object")
    missing = [k for k in required if k not in data]
    score = 1 - len(missing) / len(required)
    return ScoreResult("json_valid", score, not missing, f"missing keys: {missing}" if missing else "")


def token_f1(prediction: str, reference: str) -> float:
    """SQuAD-style token-overlap F1. Order-insensitive, robust to rephrasing."""
    pred = re.findall(r"\w+", prediction.lower())
    ref = re.findall(r"\w+", reference.lower())
    if not pred or not ref:
        return float(pred == ref)
    common = Counter(pred) & Counter(ref)
    overlap = sum(common.values())
    if overlap == 0:
        return 0.0
    precision, recall = overlap / len(pred), overlap / len(ref)
    return 2 * precision * recall / (precision + recall)


@register("similarity")
async def similarity(ctx: ScoreContext, p: dict[str, Any]) -> ScoreResult:
    reference = p.get("reference", ctx.expected)
    if reference is None:
        return ScoreResult("similarity", 0.0, False, "no reference")
    threshold = float(p.get("threshold", 0.6))
    f1 = token_f1(ctx.output, reference)
    return ScoreResult("similarity", f1, f1 >= threshold, f"token_f1={f1:.3f} threshold={threshold}")


@register("max_latency")
async def max_latency(ctx: ScoreContext, p: dict[str, Any]) -> ScoreResult:
    """Performance is a quality attribute too: SLOs belong in the test suite."""
    limit = float(p["ms"])
    ok = ctx.latency_ms <= limit
    # Smooth score: 1.0 under the limit, decays linearly to 0 at 2x the limit.
    score = 1.0 if ok else max(0.0, 2 - ctx.latency_ms / limit)
    return ScoreResult("max_latency", score, ok, f"{ctx.latency_ms:.0f}ms (limit {limit:.0f}ms)")


@register("length")
async def length(ctx: ScoreContext, p: dict[str, Any]) -> ScoreResult:
    words = len(ctx.output.split())
    lo, hi = int(p.get("min_words", 0)), int(p.get("max_words", 10**9))
    ok = lo <= words <= hi
    return ScoreResult("length", float(ok), ok, f"{words} words (allowed {lo}-{hi})")
