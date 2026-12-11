"""Regression analysis between two runs — pure functions, no I/O.

"Functional core, imperative shell": all the interesting logic lives here as
pure functions over plain data, so it is trivially unit-testable and reusable
by the API, the CLI and a future GitHub bot.

Statistics: the same cases are run on both versions, so the outcomes are
*paired*. The right significance test for paired binary outcomes is
McNemar's test, which only looks at the *discordant* pairs:
    b = cases that passed before and fail now   (regressions)
    c = cases that failed before and pass now   (fixes)
Under H0 (no real change) b and c are equally likely, i.e. b ~ Binomial(b+c, 0.5).
A naive "compare two pass rates" (two-proportion z-test) ignores pairing and is
both less powerful and statistically wrong here.
"""

from dataclasses import asdict, dataclass, field
from math import ceil, comb


@dataclass(frozen=True)
class CaseOutcome:
    case_id: str
    case_name: str
    passed: bool
    score: float
    latency_ms: float


@dataclass
class RegressionReport:
    baseline_run_id: str
    candidate_run_id: str
    compared_cases: int
    baseline_pass_rate: float
    candidate_pass_rate: float
    pass_rate_delta: float
    avg_score_delta: float
    newly_failing: list[str] = field(default_factory=list)
    newly_passing: list[str] = field(default_factory=list)
    still_failing: list[str] = field(default_factory=list)
    biggest_score_drops: list[dict] = field(default_factory=list)
    only_in_baseline: list[str] = field(default_factory=list)
    only_in_candidate: list[str] = field(default_factory=list)
    mcnemar_p_value: float = 1.0
    significant: bool = False
    verdict: str = "unchanged"  # regressed | improved | unchanged

    def to_dict(self) -> dict:
        return asdict(self)


def mcnemar_exact_p(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value (binomial test on discordant pairs)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(comb(n, i) for i in range(k + 1)) / 2**n
    return min(1.0, 2 * tail)


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def compare_runs(
    baseline_id: str,
    baseline: list[CaseOutcome],
    candidate_id: str,
    candidate: list[CaseOutcome],
    *,
    max_pass_rate_drop: float = 0.0,
    alpha: float = 0.05,
    top_n: int = 10,
) -> RegressionReport:
    base = {o.case_id: o for o in baseline}
    cand = {o.case_id: o for o in candidate}
    common = sorted(base.keys() & cand.keys(), key=lambda cid: base[cid].case_name)

    newly_failing = [base[c].case_name for c in common if base[c].passed and not cand[c].passed]
    newly_passing = [base[c].case_name for c in common if not base[c].passed and cand[c].passed]
    still_failing = [base[c].case_name for c in common if not base[c].passed and not cand[c].passed]

    n = len(common)
    b_rate = sum(base[c].passed for c in common) / n if n else 0.0
    c_rate = sum(cand[c].passed for c in common) / n if n else 0.0
    delta = c_rate - b_rate

    drops = sorted(
        (
            {"case": base[c].case_name, "baseline": base[c].score, "candidate": cand[c].score,
             "delta": round(cand[c].score - base[c].score, 4)}
            for c in common
            if cand[c].score < base[c].score
        ),
        key=lambda d: d["delta"],
    )[:top_n]

    p = mcnemar_exact_p(len(newly_failing), len(newly_passing))

    # Verdict policy (deliberately simple + explainable to a PM):
    #  - any drop larger than the allowed budget = regressed
    #  - otherwise a positive delta = improved
    #  EPS: 0.95 - 1.0 == -0.050000000000000044 in IEEE-754 floats; without a
    #  tolerance a drop of *exactly* the budget would be flagged (a real bug the
    #  test-suite caught — never compare floats with bare < / ==).
    eps = 1e-9
    if delta < -max_pass_rate_drop - eps:
        verdict = "regressed"
    elif delta > eps:
        verdict = "improved"
    else:
        verdict = "unchanged"

    return RegressionReport(
        baseline_run_id=baseline_id,
        candidate_run_id=candidate_id,
        compared_cases=n,
        baseline_pass_rate=round(b_rate, 4),
        candidate_pass_rate=round(c_rate, 4),
        pass_rate_delta=round(delta, 4),
        avg_score_delta=round(_mean([cand[c].score for c in common]) - _mean([base[c].score for c in common]), 4),
        newly_failing=newly_failing,
        newly_passing=newly_passing,
        still_failing=still_failing,
        biggest_score_drops=drops,
        only_in_baseline=sorted(base[c].case_name for c in base.keys() - cand.keys()),
        only_in_candidate=sorted(cand[c].case_name for c in cand.keys() - base.keys()),
        mcnemar_p_value=round(p, 6),
        significant=p < alpha,
        verdict=verdict,
    )


def percentile(values: list[float], pct: float) -> float | None:
    """Nearest-rank percentile. p95 latency matters more than the mean:
    users feel the tail, not the average."""
    if not values:
        return None
    s = sorted(values)
    k = max(0, min(len(s) - 1, ceil(pct / 100 * len(s)) - 1))
    return s[k]
