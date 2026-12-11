# 04 — Testing Strategy (the QA engineer's view)

EvalForge is a QA product, so its own test suite has to be exemplary. This doc
explains *what* we test, *at which level*, and *why* — the way you'd present a test
plan in a QA/SDET interview.

## 1. The pyramid we use

```
            ▲  E2E smoke (CI "eval-gate" job: real server + real CLI)        1 job
           ▲▲▲ Integration (HTTP → DB → queue → runner), tests/test_api.py   ~16
       ▲▲▲▲▲▲▲ Unit (pure logic: scorers, regression, security, retries)    ~40
```
Most value per second comes from unit tests on **pure functions** — that's why the
regression engine and scorers were designed with no I/O (functional core).

## 2. What each file covers

| File | Level | Focus | Techniques |
|---|---|---|---|
| `test_scorers.py` | unit | every scorer's pass/fail/partial-credit behaviour | parametrised tests, boundary values, property checks (F1 symmetry) |
| `test_regression.py` | unit | McNemar against hand-computed values, verdict policy, empty inputs | known-answer tests, boundary (drop == budget), zero-division |
| `test_security.py` | unit | key round-trip, uniqueness, malformed input | negative testing |
| `test_runner.py` | unit | retries, give-up, no retry on 4xx, timeouts, scorer crash isolation | fault injection via mock provider |
| `test_api.py` | integration | auth, tenant isolation, idempotency, quota 402, full lifecycle, compare | black-box through HTTP |
| `test_cli.py` | unit | report rendering, arg defaults | golden-string assertions |
| CI `eval-gate` | E2E | server boots, CLI gates the example suite | smoke / dogfooding |

## 3. Test-design techniques demonstrated (name them in interviews)
* **Equivalence partitioning & boundary values** — `max_latency` at, under, 1.5× and 5× the limit; drop exactly equal to the budget (this found a real float bug).
* **Negative testing** — malformed keys, wrong admin token, unknown scorer/provider, unparseable judge output.
* **Fault injection** — `MockProvider(fail_times=N, fatal=True, latency_ms=…)` exercises paths that are near-impossible to trigger against a real API.
* **Security testing** — tenant isolation (another org gets 404 everywhere), uniform 401 messages (no user enumeration).
* **Idempotency testing** — same key twice ⇒ same run, billed once.
* **Known-answer tests** — McNemar p for (6,0) must equal 2·0.5⁶ = 0.03125.
* **Property-style checks** — token-F1 is symmetric and 1.0 on identical input.

## 4. Determinism rules
* No network in tests: mock provider only.
* Each test gets a fresh app + temp SQLite DB → order-independent.
* Retry delays set to 1 ms via settings → fast, but code paths identical.
* `await app.state.queue.join()` instead of `sleep()` → no timing flakiness.

## 5. Coverage & gates
* `pytest --cov` ≈ 86 %; CI fails below 80 %.
* Note `concurrency = ["greenlet", "thread"]` in coverage config: SQLAlchemy async runs
  DB code on greenlets, and without it coverage silently under-reports (it showed routes at 52 % instead of 93 %). Always question a surprising metric.
* Untested on purpose: real OpenAI/Anthropic adapters (need keys/money) — covered by
  contract tests in the roadmap (record/replay with `respx`).

## 6. Next steps (good exercises — see 06-LEARNING-PATH)
1. **Property-based tests** with Hypothesis for scorers (`token_f1 ∈ [0,1]` for all strings).
2. **Contract tests** for provider adapters with `respx` (mock httpx at transport level).
3. **Load test** with Locust: 50 concurrent runs × 200 cases; find where SQLite locks and prove Postgres fixes it.
4. **Mutation testing** with `mutmut` on `regression.py` to measure test-suite strength.
5. **Postgres in CI** via a service container to catch dialect differences.
6. **Chaos test**: kill the server mid-run; assert the run ends `failed` on restart.
