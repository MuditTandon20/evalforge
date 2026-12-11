from evalforge.cli import build_parser, render_report

RUN = {
    "id": "abcdef1234", "pass_rate": 0.5, "passed_cases": 1, "total_cases": 2, "avg_score": 0.5,
    "p95_latency_ms": 120.0, "input_tokens": 10, "output_tokens": 20,
    "target": {"provider": "mock", "model": "m"},
}
RESULTS = [
    {"case_name": "ok", "passed": True, "score": 1.0, "error": None, "scores": []},
    {"case_name": "bad", "passed": False, "score": 0.0, "error": None,
     "scores": [{"passed": False, "detail": "missing: ['Paris']"}]},
]


def test_report_lists_failures_and_comparison():
    compare = {"baseline_run_id": "base12345", "verdict": "regressed", "baseline_pass_rate": 1.0,
               "candidate_pass_rate": 0.5, "pass_rate_delta": -0.5, "mcnemar_p_value": 1.0,
               "newly_failing": ["bad"], "newly_passing": []}
    md = render_report(RUN, RESULTS, compare)
    assert "1/2 passed (50.0%)" in md
    assert "| bad | 0.00 | missing: ['Paris'] |" in md
    assert "REGRESSED" in md and "newly failing: bad" in md


def test_parser_defaults():
    args = build_parser().parse_args(["run", "suite.yaml"])
    assert args.min_pass_rate == 0.0 and args.max_drop == 0.0
