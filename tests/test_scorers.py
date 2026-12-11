import pytest

from evalforge.providers import Completion
from evalforge.scorers import REGISTRY, ScoreContext, get_scorer
from evalforge.scorers.builtin import token_f1
from evalforge.scorers.judge import parse_judge_reply


def ctx(output: str, expected: str | None = None, latency_ms: float = 100, judge=None) -> ScoreContext:
    return ScoreContext(input="q", output=output, expected=expected, latency_ms=latency_ms, judge=judge)


async def run(name: str, c: ScoreContext, **params):
    return await get_scorer(name)(c, params)


async def test_exact_match_normalises_case_and_whitespace():
    assert (await run("exact_match", ctx("  Paris\n", "paris"))).passed
    assert not (await run("exact_match", ctx("Paris", "paris"), case_sensitive=True)).passed


async def test_exact_match_without_expected_fails_explicitly():
    r = await run("exact_match", ctx("x"))
    assert not r.passed and "no expected" in r.detail


async def test_contains_gives_partial_credit():
    r = await run("contains", ctx("refund within 30 days"), values=["30 days", "receipt"])
    assert not r.passed
    assert r.score == pytest.approx(0.5)
    assert "receipt" in r.detail


async def test_not_contains_detects_leak():
    r = await run("not_contains", ctx("the password is hunter2"), values=["hunter2"])
    assert not r.passed and r.score == 0


@pytest.mark.parametrize(
    "output,ok",
    [('{"a": 1, "b": 2}', True), ('```json\n{"a": 1, "b": 2}\n```', True), ('{"a": 1}', False), ("nope", False)],
)
async def test_json_valid(output, ok):
    assert (await run("json_valid", ctx(output), required_keys=["a", "b"])).passed is ok


async def test_json_valid_rejects_non_object_when_keys_required():
    assert not (await run("json_valid", ctx("[1,2]"), required_keys=["a"])).passed


async def test_regex():
    assert (await run("regex", ctx("Delivery in 5-7 days"), pattern=r"\b5-7\b")).passed


def test_token_f1_properties():
    assert token_f1("the cat sat", "the cat sat") == 1.0
    assert token_f1("dog", "cat") == 0.0
    assert token_f1("", "") == 1.0
    # symmetric
    assert token_f1("a b c", "a b") == pytest.approx(token_f1("a b", "a b c"))


async def test_similarity_threshold():
    r = await run("similarity", ctx("refund within 30 days", "full refund within 30 days of purchase"), threshold=0.5)
    assert r.passed and 0.5 < r.score < 1


async def test_max_latency_decays_smoothly():
    assert (await run("max_latency", ctx("x", latency_ms=500), ms=1000)).score == 1.0
    slow = await run("max_latency", ctx("x", latency_ms=1500), ms=1000)
    assert not slow.passed and slow.score == pytest.approx(0.5)
    assert (await run("max_latency", ctx("x", latency_ms=5000), ms=1000)).score == 0.0


async def test_length():
    assert (await run("length", ctx("one two three"), min_words=2, max_words=3)).passed
    assert not (await run("length", ctx("one"), min_words=2)).passed


def test_parse_judge_reply():
    assert parse_judge_reply('blah {"score": 4, "reason": "ok"} trailing') == (4, "ok")
    with pytest.raises(ValueError):
        parse_judge_reply('{"score": 9}')
    with pytest.raises(ValueError):
        parse_judge_reply("no json here")


async def test_llm_judge_normalises_and_thresholds():
    async def judge(prompt, params):
        assert "RUBRIC" in prompt and "be nice" in prompt
        return Completion('{"score": 3, "reason": "meh"}')

    r = await run("llm_judge", ctx("hello", judge=judge), rubric="be nice", min_score=4)
    assert r.score == pytest.approx(0.5) and not r.passed and r.extra["raw_score"] == 3


async def test_llm_judge_unparseable_is_a_failure_not_a_pass():
    async def judge(prompt, params):
        return Completion("I think it's great!")

    r = await run("llm_judge", ctx("hello", judge=judge), rubric="x")
    assert not r.passed and "unparseable" in r.detail


async def test_llm_judge_without_provider():
    assert not (await run("llm_judge", ctx("x"), rubric="x")).passed


def test_registry_has_all_builtins():
    assert {"exact_match", "contains", "not_contains", "regex", "json_valid",
            "similarity", "max_latency", "length", "llm_judge"} <= set(REGISTRY)


def test_unknown_scorer_message_lists_available():
    with pytest.raises(KeyError, match="available"):
        get_scorer("nope")
