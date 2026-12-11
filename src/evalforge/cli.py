"""`evalforge` CLI — the CI/CD integration point.

    evalforge run examples/support_bot.yaml --min-pass-rate 0.9 --baseline <run_id>

Exit codes are the contract with CI (GitHub Actions/GitLab/Jenkins):
    0 = quality gate passed, 1 = gate failed (blocks the merge), 2 = usage/infra error.

Only stdlib + httpx + PyYAML, so it installs fast in a CI container.
"""

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

import httpx
import yaml


def _client(args) -> httpx.Client:
    key = args.api_key or os.environ.get("EVALFORGE_API_KEY")
    if not key:
        sys.exit("error: set EVALFORGE_API_KEY or pass --api-key")
    return httpx.Client(base_url=args.url, headers={"Authorization": f"Bearer {key}"}, timeout=30)


def _check(r: httpx.Response) -> dict:
    if r.status_code >= 400:
        print(f"error: HTTP {r.status_code}: {r.text}", file=sys.stderr)
        sys.exit(2)
    return r.json()


def load_suite_file(path: str) -> dict:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    for key in ("name", "cases"):
        if key not in data:
            sys.exit(f"error: suite file missing '{key}'")
    return data


def render_report(run: dict, results: list[dict], compare: dict | None) -> str:
    """Markdown — paste-able straight into a PR comment."""
    pr = run["pass_rate"] or 0
    lines = [
        f"## EvalForge run `{run['id'][:8]}` — {run['passed_cases']}/{run['total_cases']} passed ({pr:.1%})",
        "",
        f"model: `{run['target']['provider']}/{run['target']['model']}` · avg score {run['avg_score'] or 0:.3f}"
        f" · p95 latency {run['p95_latency_ms'] or 0:.0f} ms · tokens {run['input_tokens']}+{run['output_tokens']}",
        "",
    ]
    failed = [r for r in results if not r["passed"]]
    if failed:
        lines += ["| failed case | score | why |", "|---|---|---|"]
        for r in failed[:25]:
            why = r["error"] or "; ".join(s["detail"] for s in r["scores"] if not s["passed"])
            lines.append(f"| {r['case_name']} | {r['score']:.2f} | {why[:120]} |")
        lines.append("")
    if compare:
        lines += [
            f"### vs baseline `{compare['baseline_run_id'][:8]}`: **{compare['verdict'].upper()}**",
            f"pass rate {compare['baseline_pass_rate']:.1%} → {compare['candidate_pass_rate']:.1%}"
            f" (Δ {compare['pass_rate_delta']:+.1%}, McNemar p={compare['mcnemar_p_value']:.3f})",
        ]
        if compare["newly_failing"]:
            lines.append(f"- newly failing: {', '.join(compare['newly_failing'])}")
        if compare["newly_passing"]:
            lines.append(f"- newly passing: {', '.join(compare['newly_passing'])}")
    return "\n".join(lines)


def cmd_run(args) -> int:
    spec = load_suite_file(args.suite)
    target = spec.get("target", {})
    if args.provider:
        target["provider"] = args.provider
    if args.model:
        target["model"] = args.model
    if not target.get("provider") or not target.get("model"):
        sys.exit("error: target provider/model required (in YAML or --provider/--model)")

    with _client(args) as c:
        suite = _check(c.put(f"/v1/suites/by-name/{spec['name']}",
                             json={"description": spec.get("description", ""), "cases": spec["cases"]}))
        # Idempotency key: if CI retries this step, we won't pay for a second run.
        idem = args.idempotency_key or str(uuid.uuid4())
        run = _check(c.post(f"/v1/suites/{suite['id']}/runs", json={"target": target, "label": args.label},
                            headers={"Idempotency-Key": idem}))
        print(f"run {run['id']} queued ({run['total_cases']} cases)", file=sys.stderr)

        deadline = time.monotonic() + args.timeout
        while run["status"] in ("queued", "running"):
            if time.monotonic() > deadline:
                print("error: timed out waiting for run", file=sys.stderr)
                return 2
            time.sleep(args.poll_interval)
            run = _check(c.get(f"/v1/runs/{run['id']}"))

        if run["status"] != "completed":
            print(f"run failed: {run['error']}", file=sys.stderr)
            return 2
        results = _check(c.get(f"/v1/runs/{run['id']}/results"))
        compare = None
        if args.baseline:
            compare = _check(c.get(f"/v1/runs/{run['id']}/compare/{args.baseline}",
                                   params={"max_pass_rate_drop": args.max_drop}))

    if args.json:
        print(json.dumps({"run": run, "compare": compare}, indent=2))
    else:
        print(render_report(run, results, compare))

    gate_ok = (run["pass_rate"] or 0) >= args.min_pass_rate
    if compare and compare["verdict"] == "regressed":
        gate_ok = False
    print(f"\nquality gate: {'PASSED' if gate_ok else 'FAILED'}", file=sys.stderr)
    return 0 if gate_ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="evalforge", description="LLM regression testing")
    p.add_argument("--url", default=os.environ.get("EVALFORGE_URL", "http://localhost:8000"))
    p.add_argument("--api-key")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="upsert a suite from YAML, run it, and apply the quality gate")
    r.add_argument("suite")
    r.add_argument("--provider")
    r.add_argument("--model")
    r.add_argument("--label", help="e.g. git sha")
    r.add_argument("--baseline", help="run id to compare against")
    r.add_argument("--min-pass-rate", type=float, default=0.0)
    r.add_argument("--max-drop", type=float, default=0.0, help="allowed pass-rate drop vs baseline")
    r.add_argument("--timeout", type=float, default=900)
    r.add_argument("--poll-interval", type=float, default=2.0)
    r.add_argument("--idempotency-key")
    r.add_argument("--json", action="store_true")
    r.set_defaults(func=cmd_run)
    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    sys.exit(args.func(args))


if __name__ == "__main__":  # pragma: no cover
    main()
