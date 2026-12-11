# 02 — Low-Level Design (LLD)

> How each component works inside: module layout, classes, schema, API contract,
> algorithms and state machines. Every section links to the code that implements it.

## 1. Module layout (layered architecture)

```
src/evalforge/
├── main.py            # app factory, lifespan, middleware, logging      (composition root)
├── config.py          # typed env config (pydantic-settings)
├── db.py              # engine/session factory
├── models.py          # ORM tables                                      (persistence layer)
├── schemas.py         # request/response DTOs + edge validation         (contract layer)
├── security.py        # API key generate/parse/verify
├── jobs.py            # JobQueue protocol + InProcessQueue
├── api/
│   ├── deps.py        # DI: session, auth, admin
│   └── routes.py      # HTTP handlers (thin)                            (presentation layer)
├── services/                                                            (domain/service layer)
│   ├── runner.py      # run execution: fan-out, retry, timeout, persist
│   ├── regression.py  # PURE: compare runs, McNemar, percentiles
│   └── metering.py    # quotas + usage ledger
├── providers/         # Adapter pattern per LLM vendor
│   ├── base.py  mock.py  openai_compat.py  anthropic_provider.py  __init__.py (factory)
├── scorers/           # Strategy + Registry pattern
│   ├── base.py  builtin.py  judge.py
└── cli.py             # CI entry point
```

**Dependency rule:** arrows only point inward/downward —
`routes → services → (providers, scorers, models)`. Services never import FastAPI,
so they're testable without HTTP and reusable from the CLI or a worker.

## 2. Class / component diagram

```mermaid
classDiagram
    class Provider {
        <<Protocol>>
        +name: str
        +complete(prompt, model, system, max_tokens, params) Completion
    }
    class MockProvider
    class OpenAICompatProvider
    class AnthropicProvider
    Provider <|.. MockProvider
    Provider <|.. OpenAICompatProvider
    Provider <|.. AnthropicProvider

    class Completion { text; input_tokens; output_tokens; stop_reason }
    class ProviderError { retryable: bool; status: int }

    class ScoreContext { input; output; expected; latency_ms; judge }
    class ScoreResult { scorer; score∈[0,1]; passed; detail; weight }
    class REGISTRY { dict~str, Scorer~ }

    class JobQueue {
        <<Protocol>>
        +enqueue(fn, *args)
        +join()
        +close()
    }
    class InProcessQueue
    JobQueue <|.. InProcessQueue

    class Runner {
        +execute_run(run_id)
        +evaluate_case(case) dict
        +call_with_retries() (Completion, attempts)
        +score_output(ctx, specs)
    }
    Runner --> Provider
    Runner --> REGISTRY
    REGISTRY --> ScoreResult
```

## 3. Database schema

```mermaid
erDiagram
    organizations ||--o{ api_keys : has
    organizations ||--o{ suites : owns
    organizations ||--o{ runs : owns
    organizations ||--o{ usage_events : billed
    suites ||--o{ eval_cases : contains
    suites ||--o{ runs : executed_as
    runs ||--o{ case_results : produces

    organizations { str id PK; str name; str plan; ts created_at }
    api_keys { str id PK; str org_id FK; str prefix UK; str key_hash; bool revoked }
    suites { str id PK; str org_id FK; str name; int version; "UK(org_id,name)" }
    eval_cases { str id PK; str suite_id FK; str name; int position; text input; text expected; json scorers; json tags }
    runs { str id PK; str org_id FK; str suite_id FK; int suite_version; str status; json target; str idempotency_key; int passed_cases; float p95_latency_ms; "UK(org_id,idempotency_key)" }
    case_results { str id PK; str run_id FK; str case_id; str case_name; text output; json scores; float score; bool passed; float latency_ms; int attempts; text error }
    usage_events { str id PK; str org_id FK; str kind; int quantity; str ref_id; ts created_at }
```

### Index & constraint rationale
| Index / constraint | Query it serves | Why |
|---|---|---|
| `api_keys.prefix` UNIQUE | auth on **every** request | O(log n) lookup, then hash compare |
| `suites (org_id, name)` UNIQUE | `PUT /suites/by-name/{name}` | upsert by natural key; prevents dupes |
| `eval_cases (suite_id, name)` UNIQUE | stable case identity | compare runs by name across suite versions |
| `runs (org_id, idempotency_key)` UNIQUE | idempotent POST | the DB is the final arbiter of races |
| `runs (suite_id, created_at)` | "latest runs of a suite" | history pages / baseline selection |
| `case_results (run_id, case_id)` UNIQUE | results per run | prevents double-writes on job redelivery |
| `usage_events (org_id, created_at)` | monthly quota SUM | range scan instead of full table scan |

`case_results.case_id` is deliberately **not** a foreign key: suites are edited
(cases replaced) but historical results must survive and stay reportable. We also
denormalise `case_name` so old reports read correctly forever.

## 4. Run execution algorithm (`services/runner.py`)

```
execute_run(run_id):
  TXN 1 (short):  load run; if status != queued: return   # idempotent consumer
                  snapshot cases -> immutable CaseSpec list
                  status = running
  NO TXN:         provider = factory(target.provider)
                  sem = Semaphore(MAX_CONCURRENCY)
                  results = gather(bounded(evaluate_case(c)) for c in cases)
  TXN 2 (atomic): insert all CaseResults; compute aggregates; status = completed
  on unexpected error: status = failed, error = repr(e)
```

Why **no DB transaction is held during LLM calls**: a run takes minutes; holding a
pooled connection that long would exhaust the pool with a handful of runs.

### Per-case pipeline
```
start = now
try:
    completion, attempts = wait_for(call_with_retries(...), timeout=CASE_TIMEOUT)
except Timeout | ProviderError as e:
    return errored(e)              # isolation: never raises
scores = [scorer(ctx, params) for each spec]  # each scorer also isolated
passed = all(s.passed)             # AND semantics: any failing assertion fails the case
score  = Σ wᵢ·sᵢ / Σ wᵢ            # weighted mean for ranking & trend lines
```

### Retry policy — exponential backoff with full jitter
```
attempt n fails with retryable error →
    sleep uniform(0, base · 2^(n-1))
non-retryable (400/401/403/404/422) → raise immediately (retrying can't help & costs money)
```
*Full jitter* (AWS Architecture Blog) spreads retries out so 100 parallel workers
don't all hammer the provider again at the same millisecond.

## 5. Run state machine

```mermaid
stateDiagram-v2
    [*] --> queued: POST /runs (quota reserved)
    queued --> running: worker picks up
    running --> completed: all cases evaluated (some may be errored)
    running --> failed: provider factory / unexpected error
    queued --> failed: server restart (startup recovery)
    running --> failed: server restart (startup recovery)
    completed --> [*]
    failed --> [*]
```

Note: an individual case failing (timeout, 500, bad output) does **not** fail the run.
`failed` means *the run itself couldn't execute*. This distinction matters for
dashboards: "model is bad" vs "infra is broken" are different pages for different people.

## 6. Regression algorithm (`services/regression.py`)

Inputs: per-case outcomes of baseline B and candidate C, matched by case name.

```
common         = names(B) ∩ names(C)
newly_failing  = {c ∈ common : B.pass ∧ ¬C.pass}     # b
newly_passing  = {c ∈ common : ¬B.pass ∧ C.pass}     # c
Δ pass rate    = rate(C) − rate(B)
p (McNemar)    = 2 · Σ_{i=0..min(b,c)} C(b+c, i) / 2^(b+c)
verdict        = regressed  if Δ < −max_drop − ε
                 improved   if Δ > ε
                 unchanged  otherwise
```
Why McNemar and not "compare two percentages"? The same cases are run twice, so
results are **paired**. Only discordant pairs carry information about change.
With 5 flips out of 200 cases, McNemar correctly tells you whether that's noise.

## 7. API contract

| Method | Path | Auth | Success | Errors |
|---|---|---|---|---|
| POST | `/v1/orgs` | admin token | 201 `{org_id, api_key}` (key shown once) | 403, 422 |
| GET | `/v1/me` | key | 200 org | 401 |
| GET | `/v1/usage` | key | 200 `{used, limit, period_start}` | 401 |
| PUT | `/v1/suites/by-name/{name}` | key | 201 created / 200 updated (version++) | 401, 422 |
| GET | `/v1/suites` · `/v1/suites/{id}` | key | 200 | 401, 404 |
| POST | `/v1/suites/{id}/runs` | key, `Idempotency-Key`? | **202** queued / 200 replayed | 401, 402 quota, 404, 422 |
| GET | `/v1/runs?suite_id=&limit=` | key | 200 list (newest first) | 401 |
| GET | `/v1/runs/{id}` | key | 200 | 401, 404 |
| GET | `/v1/runs/{id}/results?failed_only=` | key | 200 | 401, 404 |
| GET | `/v1/runs/{id}/compare/{baseline}?max_pass_rate_drop=` | key | 200 report | 401, 404, 409 not completed |
| GET | `/healthz` | none | 200 | — |

Interactive OpenAPI docs are generated automatically at `/docs`.

### Status-code choices (each is a design decision)
* **202** not 201 for runs: the work hasn't happened yet; client must poll.
* **402 Payment Required** for quota: semantically exact, and lets the CLI print an upgrade hint.
* **404** for other tenants' resources: never confirm existence.
* **409 Conflict** for comparing unfinished runs: the request is valid but the resource state isn't.
* **422** (FastAPI default) for schema violations, with a message listing valid scorer/provider names.

## 8. Concurrency & consistency notes
* Quota check + Run insert + UsageEvent insert happen in **one transaction**. Under
  extreme concurrency two requests could both pass the SUM check; at scale, switch to
  `SELECT … FOR UPDATE` on an org counter row or an atomic Redis `INCRBY` (see ADR-009).
* Idempotency is enforced twice: an application-level lookup (fast path) and a DB
  unique constraint (correctness under races).
* The runner checks `status == queued` before starting, so redelivered jobs are no-ops
  (required once we move to an at-least-once broker like SQS/Redis).

## 9. Observability
* JSON logs, one line per request: `request_id, method, path, status, ms`.
* `x-request-id` propagated from caller or generated, echoed in response.
* Per-run metrics stored in the DB: pass rate, avg score, p50/p95 latency, tokens.
* Next step: OpenTelemetry spans around each provider call (latency per model/provider).
