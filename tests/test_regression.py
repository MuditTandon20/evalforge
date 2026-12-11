import pytest

from evalforge.services.regression import CaseOutcome, compare_runs, mcnemar_exact_p, percentile


def outs(spec: dict[str, bool]) -> list[CaseOutcome]:
    return [CaseOutcome(k, k, v, 1.0 if v else 0.0, 100.0) for k, v in spec.items()]


def test_mcnemar_known_values():
    assert mcnemar_exact_p(0, 0) == 1.0
    # 6 regressions, 0 fixes: p = 2 * 0.5^6 = 0.03125
    assert mcnemar_exact_p(6, 0) == pytest.approx(0.03125)
    assert mcnemar_exact_p(0, 6) == pytest.approx(0.03125)  # symmetric
    assert mcnemar_exact_p(3, 3) == 1.0


def test_detects_regression_and_lists_cases():
    base = outs({"a": True, "b": True, "c": False, "d": True})
    cand = outs({"a": True, "b": False, "c": True, "d": False})
    r = compare_runs("B", base, "C", cand)
    assert r.verdict == "regressed"
    assert r.newly_failing == ["b", "d"]
    assert r.newly_passing == ["c"]
    assert r.pass_rate_delta == pytest.approx(-0.25)
    assert not r.significant  # 2 vs 1 discordant pairs is noise, and we say so


def test_drop_within_budget_is_not_a_regression():
    base = outs({str(i): True for i in range(20)})
    cand = outs({**{str(i): True for i in range(19)}, "19": False})
    assert compare_runs("B", base, "C", cand, max_pass_rate_drop=0.05).verdict == "unchanged"
    assert compare_runs("B", base, "C", cand, max_pass_rate_drop=0.0).verdict == "regressed"


def test_improvement_and_set_differences():
    r = compare_runs("B", outs({"a": False, "old": True}), "C", outs({"a": True, "new": True}))
    assert r.verdict == "improved"
    assert r.only_in_baseline == ["old"] and r.only_in_candidate == ["new"]
    assert r.compared_cases == 1


def test_empty_runs_do_not_divide_by_zero():
    r = compare_runs("B", [], "C", [])
    assert r.compared_cases == 0 and r.verdict == "unchanged"


def test_percentile_nearest_rank():
    data = list(range(1, 101))
    assert percentile(data, 50) == 50
    assert percentile(data, 95) == 95
    assert percentile([7.0], 95) == 7.0
    assert percentile([], 50) is None
