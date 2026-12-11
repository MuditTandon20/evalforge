"""Unit tests for resilience logic: retries, timeouts, scoring aggregation."""

import pytest

from evalforge.config import Settings
from evalforge.providers import ProviderError
from evalforge.providers.mock import MockProvider
from evalforge.scorers import ScoreContext
from evalforge.services.runner import CaseSpec, call_with_retries, evaluate_case, score_output

FAST = Settings(retry_base_delay_s=0.001, provider_max_retries=3, case_timeout_s=0.5)


async def _call(provider, params, retries=3):
    return await call_with_retries(provider, "hi", model="m", system=None, max_tokens=10,
                                   params=params, max_retries=retries, base_delay=0.001)


async def test_retries_transient_errors_then_succeeds():
    completion, attempts = await _call(MockProvider(), {"fail_times": 2})
    assert completion.text == "hi" and attempts == 3


async def test_gives_up_after_max_retries():
    with pytest.raises(ProviderError) as e:
        await _call(MockProvider(), {"fail_times": 10}, retries=2)
    assert e.value.retryable


async def test_does_not_retry_non_retryable_errors():
    provider = MockProvider()
    with pytest.raises(ProviderError):
        await _call(provider, {"fatal": True})
    assert provider._calls["hi"] == 1  # exactly one attempt — no wasted spend


async def test_case_timeout_is_recorded_not_raised():
    case = CaseSpec("1", "slow", "hi", None, [{"type": "contains", "params": {"values": ["hi"]}}])
    target = {"model": "m", "params": {"latency_ms": 2000}}
    r = await evaluate_case(case, MockProvider(), target, None, FAST)
    assert not r["passed"] and "timeout" in r["error"]


async def test_score_output_and_semantics_with_weights():
    ctx = ScoreContext("q", "refund in 30 days", None, 10)
    specs = [
        {"type": "contains", "params": {"values": ["30 days"]}, "weight": 3},
        {"type": "contains", "params": {"values": ["receipt"]}, "weight": 1},
    ]
    results, agg, passed = await score_output(ctx, specs)
    assert not passed  # one failing scorer fails the case
    assert agg == pytest.approx(0.75)  # (1*3 + 0*1) / 4


async def test_buggy_scorer_config_does_not_crash():
    ctx = ScoreContext("q", "x", None, 10)
    results, agg, passed = await score_output(ctx, [{"type": "regex", "params": {}}])  # missing pattern
    assert not passed and "scorer error" in results[0].detail
