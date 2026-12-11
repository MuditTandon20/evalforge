"""Run executor: fan out every case of a suite to the target model, score, persist.

Key backend concepts demonstrated here (see docs/02-LLD.md §4):
* Bounded concurrency  — asyncio.Semaphore caps in-flight LLM calls so we don't
                         trip provider rate limits or exhaust sockets.
* Retries w/ backoff   — exponential backoff + *full jitter* on retryable errors
                         only, so many workers don't retry in lock-step
                         ("thundering herd").
* Timeouts             — every case has a hard deadline; one hung call can't
                         stall the whole run.
* Failure isolation    — a failing case is recorded as an errored result; it
                         never aborts the other 999 cases.
* Snapshotting         — we copy cases into immutable dataclasses before the
                         DB session closes, so the long-running job holds no
                         DB connection while waiting on the network.
"""

import asyncio
import logging
import random
import time
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from evalforge.config import Settings
from evalforge.models import CaseResult, EvalCase, Run, utcnow
from evalforge.providers import Completion, Provider, ProviderError, build_provider
from evalforge.scorers import ScoreContext, ScoreResult, get_scorer
from evalforge.services.regression import percentile

log = logging.getLogger("evalforge.runner")


@dataclass(frozen=True)
class CaseSpec:
    id: str
    name: str
    input: str
    expected: str | None
    scorers: list[dict[str, Any]]


async def call_with_retries(
    provider: Provider,
    prompt: str,
    *,
    model: str,
    system: str | None,
    max_tokens: int,
    params: dict[str, Any],
    max_retries: int,
    base_delay: float,
) -> tuple[Completion, int]:
    """Returns (completion, attempts). Raises the last ProviderError when exhausted."""
    attempt = 0
    while True:
        attempt += 1
        try:
            c = await provider.complete(prompt, model=model, system=system, max_tokens=max_tokens, params=params)
            return c, attempt
        except ProviderError as e:
            if not e.retryable or attempt > max_retries:
                raise
            # Full jitter: sleep uniformly in [0, base * 2^(attempt-1)]
            delay = random.uniform(0, base_delay * 2 ** (attempt - 1))
            log.warning("retryable provider error (attempt %d): %s; sleeping %.2fs", attempt, e, delay)
            await asyncio.sleep(delay)


async def score_output(ctx: ScoreContext, specs: list[dict[str, Any]]) -> tuple[list[ScoreResult], float, bool]:
    """Run all scorers. A case passes only if EVERY scorer passes (AND semantics);
    the aggregate score is the weight-averaged score (for ranking/trends)."""
    results: list[ScoreResult] = []
    for spec in specs:
        scorer = get_scorer(spec["type"])
        try:
            r = await scorer(ctx, spec.get("params", {}))
        except Exception as e:  # a buggy scorer config must not kill the run
            r = ScoreResult(spec["type"], 0.0, False, f"scorer error: {e!r}")
        r.weight = float(spec.get("weight", 1.0))
        results.append(r)
    total_w = sum(r.weight for r in results) or 1.0
    agg = sum(r.score * r.weight for r in results) / total_w
    return results, agg, all(r.passed for r in results)


async def evaluate_case(
    case: CaseSpec,
    provider: Provider,
    target: dict[str, Any],
    judge_fn,
    settings: Settings,
) -> dict[str, Any]:
    start = time.perf_counter()
    try:
        completion, attempts = await asyncio.wait_for(
            call_with_retries(
                provider,
                case.input,
                model=target["model"],
                system=target.get("system_prompt"),
                max_tokens=target.get("max_tokens", 1024),
                params=target.get("params", {}),
                max_retries=settings.provider_max_retries,
                base_delay=settings.retry_base_delay_s,
            ),
            timeout=settings.case_timeout_s,
        )
    except asyncio.TimeoutError:
        return _errored(case, start, f"timeout after {settings.case_timeout_s}s")
    except ProviderError as e:
        return _errored(case, start, str(e))

    latency_ms = (time.perf_counter() - start) * 1000
    ctx = ScoreContext(case.input, completion.text, case.expected, latency_ms, judge_fn)
    scores, agg, passed = await score_output(ctx, case.scorers)
    return {
        "case_id": case.id,
        "case_name": case.name,
        "output": completion.text,
        "scores": [s.to_dict() for s in scores],
        "score": agg,
        "passed": passed,
        "latency_ms": latency_ms,
        "input_tokens": completion.input_tokens,
        "output_tokens": completion.output_tokens,
        "attempts": attempts,
        "error": None,
    }


def _errored(case: CaseSpec, start: float, error: str) -> dict[str, Any]:
    return {
        "case_id": case.id, "case_name": case.name, "output": None, "scores": [], "score": 0.0,
        "passed": False, "latency_ms": (time.perf_counter() - start) * 1000,
        "input_tokens": 0, "output_tokens": 0, "attempts": 0, "error": error,
    }


def _make_judge(target: dict[str, Any], settings: Settings, http: httpx.AsyncClient):
    cfg = target.get("judge")
    if not cfg:
        return None
    judge_provider = build_provider(cfg["provider"], settings, http)

    async def judge(prompt: str, scorer_params: dict[str, Any]) -> Completion:
        c, _ = await call_with_retries(
            judge_provider, prompt, model=cfg["model"], system=None, max_tokens=512,
            params={**cfg.get("params", {}), **scorer_params.get("judge_params", {})},
            max_retries=settings.provider_max_retries, base_delay=settings.retry_base_delay_s,
        )
        return c

    return judge


async def execute_run(
    run_id: str,
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    http: httpx.AsyncClient,
) -> None:
    # 1) Load + snapshot, mark running. Short transaction.
    async with sessionmaker() as s:
        run = await s.get(Run, run_id)
        if run is None or run.status != "queued":
            return  # idempotent: a re-delivered job is a no-op
        rows = (await s.scalars(select(EvalCase).where(EvalCase.suite_id == run.suite_id)
                                .order_by(EvalCase.position))).all()
        cases = [CaseSpec(c.id, c.name, c.input, c.expected, c.scorers) for c in rows]
        target = dict(run.target)
        run.status, run.started_at, run.total_cases = "running", utcnow(), len(cases)
        await s.commit()

    # 2) Execute — no DB connection held while we wait on the network.
    try:
        provider = build_provider(target["provider"], settings, http)
        judge = _make_judge(target, settings, http)
        sem = asyncio.Semaphore(settings.max_concurrency)

        async def bounded(case: CaseSpec) -> dict[str, Any]:
            async with sem:
                return await evaluate_case(case, provider, target, judge, settings)

        results = await asyncio.gather(*(bounded(c) for c in cases))
    except Exception as e:
        log.exception("run %s failed", run_id)
        async with sessionmaker() as s:
            run = await s.get(Run, run_id)
            run.status, run.error, run.finished_at = "failed", repr(e), utcnow()
            await s.commit()
        return

    # 3) Persist results + aggregates in ONE transaction (all-or-nothing).
    async with sessionmaker() as s:
        run = await s.get(Run, run_id)
        s.add_all(CaseResult(run_id=run_id, **r) for r in results)
        ok_latencies = [r["latency_ms"] for r in results if r["error"] is None]
        run.passed_cases = sum(r["passed"] for r in results)
        run.errored_cases = sum(r["error"] is not None for r in results)
        run.avg_score = sum(r["score"] for r in results) / len(results) if results else None
        run.p50_latency_ms = percentile(ok_latencies, 50)
        run.p95_latency_ms = percentile(ok_latencies, 95)
        run.input_tokens = sum(r["input_tokens"] for r in results)
        run.output_tokens = sum(r["output_tokens"] for r in results)
        run.status, run.finished_at = "completed", utcnow()
        await s.commit()
    log.info("run %s completed: %d/%d passed", run_id, run.passed_cases, run.total_cases)
