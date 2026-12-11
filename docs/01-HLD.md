# 01 — High-Level Design (HLD)

> Read this first. It answers *what* we are building, *for whom*, and *how the big
> pieces fit together*. The LLD (02) answers *how each piece works inside*.

## 1. Problem statement

Every company shipping an LLM feature hits the same wall:

> "We changed the prompt / upgraded the model / tweaked RAG, and **something
> somewhere got worse** — and we only found out from an angry customer."

Traditional unit tests don't work for LLM output because it is **non-deterministic
and fuzzy**: there is no single correct string. Teams end up "vibe-checking" in a
notebook. That is exactly the gap QA engineering exists to close.

**EvalForge** is a backend service + CLI that brings software-testing discipline to
LLM apps:

| Software testing concept | EvalForge equivalent |
|---|---|
| test file              | **Suite** (YAML, versioned in git) |
| test case + assertion  | **Case** + **Scorers** (exact, regex, JSON, similarity, latency, LLM-judge) |
| test run               | **Run** = suite × target model config |
| CI gate                | `evalforge run … --min-pass-rate 0.9` exits 1 |
| regression report      | **Compare** two runs: newly failing cases + statistical significance |

## 2. Requirements

### Functional
1. Multi-tenant orgs with API-key auth.
2. Define suites declaratively (suite-as-code), idempotent upsert.
3. Run a suite against any model (OpenAI-compatible, Claude, mock) asynchronously.
4. Score each output with pluggable scorers; a case passes if all scorers pass.
5. Compare two runs and produce a regression verdict.
6. CLI that plugs into any CI system via exit codes.
7. Usage metering and plan quotas (monetisation).

### Non-functional (the part interviewers actually probe)
| NFR | Target | How |
|---|---|---|
| Latency (API) | p95 < 100 ms for CRUD | async I/O, indexed lookups, no LLM call on request path |
| Throughput (runs) | 1k-case suite in minutes | bounded fan-out concurrency per run |
| Reliability | one bad case never kills a run | per-case isolation, retries, timeouts |
| Correctness | no double-billing on retries | idempotency keys + unique constraint |
| Security | tenant isolation, no plaintext secrets | org-scoped queries, hashed keys, 404-not-403 |
| Operability | debuggable in prod | JSON logs, request IDs, health check, crash recovery |
| Portability | laptop → cloud with no code change | 12-factor config, SQLite ⇄ Postgres, Docker |
| Testability | runs offline & deterministic | mock provider, DI, app factory |

### Out of scope for v1 (deliberately)
Web dashboard, SSO, dataset generation, tracing ingestion. See roadmap in README.

## 3. System context (C4 level 1)

```mermaid
flowchart LR
    dev["👩‍💻 Developer / QA engineer"] -- "evalforge CLI / REST" --> EF["EvalForge"]
    ci["⚙️ CI (GitHub Actions, GitLab)"] -- "evalforge run --min-pass-rate" --> EF
    EF -- "chat completions" --> oai["OpenAI-compatible APIs<br/>(OpenAI, Groq, Ollama, vLLM)"]
    EF -- "Messages API (SDK)" --> claude["Anthropic Claude"]
    EF -- "invoices (future)" --> stripe["Stripe"]
```

## 4. Containers (C4 level 2)

```mermaid
flowchart TB
    subgraph client["Clients"]
        cli["CLI (httpx)"]
        rest["Any HTTP client"]
    end
    subgraph svc["EvalForge service (one container in v1)"]
        api["FastAPI HTTP layer<br/>auth · validation · routing"]
        q["Job queue<br/>(in-process asyncio, swappable)"]
        runner["Run executor<br/>fan-out · retry · timeout"]
        scorers["Scorer registry"]
        prov["Provider adapters"]
        reg["Regression engine<br/>(pure functions)"]
        meter["Metering / quotas"]
    end
    db[("Postgres / SQLite")]
    llm["LLM providers"]

    cli & rest --> api
    api --> meter --> db
    api --> q --> runner
    runner --> prov --> llm
    runner --> scorers
    scorers -. "llm_judge" .-> prov
    runner --> db
    api --> reg
    api --> db
```

## 5. Key flow — CI run with quality gate

```mermaid
sequenceDiagram
    autonumber
    participant CI as CI job
    participant API as EvalForge API
    participant DB as Database
    participant Q as Job queue
    participant R as Runner
    participant LLM as LLM provider

    CI->>API: PUT /v1/suites/by-name/support-bot (YAML cases)
    API->>DB: upsert suite, version++
    CI->>API: POST /v1/suites/{id}/runs  (Idempotency-Key)
    API->>DB: quota check + insert Run(queued) + UsageEvent (1 txn)
    API->>Q: enqueue(execute_run)
    API-->>CI: 202 Accepted {run_id}
    Q->>R: execute_run(run_id)
    R->>DB: status=running, snapshot cases
    par bounded concurrency (semaphore = N)
        R->>LLM: case 1 (retry w/ jittered backoff, timeout)
        R->>LLM: case 2
        R->>LLM: case k
    end
    R->>R: score outputs (deterministic + LLM judge)
    R->>DB: results + aggregates, status=completed (1 txn)
    loop poll
        CI->>API: GET /v1/runs/{id}
    end
    CI->>API: GET /v1/runs/{id}/compare/{baseline}
    API-->>CI: verdict + newly failing cases + McNemar p
    CI->>CI: exit 0 (pass) / 1 (block merge)
```

## 6. Data model overview

`Organization 1─* ApiKey`, `Organization 1─* Suite 1─* EvalCase`,
`Suite 1─* Run 1─* CaseResult`, `Organization 1─* UsageEvent`.
Full ER diagram and indexes are in the LLD.

## 7. Scaling path (how this grows — great interview material)

| Stage | Load | Architecture change | Why at that point |
|---|---|---|---|
| **v1 (this repo)** | 1 node, ≤ ~50 concurrent runs | API + in-process queue, SQLite/Postgres | Simplest thing that works; zero infra |
| **v2** | multiple API replicas | Move queue to **Redis + arq** (or SQS); dedicated worker deployment | In-process jobs can't survive restarts or scale separately from the API |
| **v3** | 1M+ case results/day | Partition `case_results` by month; read replica for reports; object storage (S3) for large outputs | Results table dominates storage & write I/O |
| **v4** | many tenants hitting provider limits | Per-tenant + per-provider **token-bucket rate limiter** in Redis; priority queues by plan | Noisy-neighbour isolation; paid plans get priority |
| **v5** | cost-sensitive at scale | Response cache keyed by hash(model, prompt, params) for deterministic configs; batch APIs (50% cheaper) | LLM spend becomes the main COGS line |

The code is already shaped for this: the API depends on a `JobQueue` *protocol*,
providers are *adapters*, and the regression engine is *pure* — each future change is
"add a class", not "rewrite the system".

## 8. Failure modes & mitigations

| Failure | Effect without mitigation | Mitigation in EvalForge |
|---|---|---|
| Provider 429 / 503 | run fails randomly | retry retryable errors only, exp. backoff + full jitter |
| Provider hangs | run never finishes | per-case `asyncio.wait_for` deadline |
| One malformed case / scorer config | whole run crashes | per-case & per-scorer exception isolation → recorded as errored |
| Server restart mid-run | client polls forever | startup recovery marks orphaned runs `failed` |
| CI retries the POST | double run, double bill | `Idempotency-Key` + unique `(org_id, idempotency_key)` |
| Concurrent identical POSTs | race → duplicate | unique constraint catches it → return existing run |
| Customer floods runs | surprise bill / abuse | quota reserved *before* execution, 402 when exceeded |
| DB leak | API keys usable by attacker | only SHA-256 hashes stored |

## 9. Security model
* **AuthN:** `Authorization: Bearer ef_<prefix>_<secret>`; prefix lookup + constant-time hash compare.
* **AuthZ / tenancy:** every query filters by `org_id`; cross-tenant access → 404.
* **Admin plane** (org creation) separated by an admin token; in production put it behind a private network.
* **Prompt injection into the judge:** rubric tells the judge to ignore instructions inside the response; judge output must parse as strict JSON or the scorer fails closed.
* **Container:** non-root user, slim image, no secrets baked in (env only).
