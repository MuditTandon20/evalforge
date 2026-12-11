# 03 — Architecture Decision Records (ADRs)

> An ADR captures **one decision**: the context, what we chose, what we rejected,
> and the consequences we accept. Senior engineers are judged less on *what* they
> chose than on whether they can articulate *why* and *what it costs*. Practise
> explaining each of these out loud — they are ready-made interview answers.

Format: **Context → Decision → Alternatives → Consequences → 🎓 Lesson**

---

## ADR-001 — Product: an LLM *evaluation & regression* platform
**Context.** You want AI/ML + backend + QA roles. Most portfolio projects are "a
chatbot with RAG" — reviewers have seen thousands.
**Decision.** Build the *testing infrastructure* for LLM apps.
**Alternatives.** RAG chatbot (crowded, shows little backend depth); fine-tuning
project (GPU cost, weak backend signal); generic test framework (no AI signal).
**Consequences.** Hits all three skill areas at once: backend (async jobs, multi-tenancy,
idempotency), AI/ML (evaluation metrics, LLM-as-judge, statistics), QA (test design,
quality gates, CI). Real market (LLMOps tooling) → monetisable.
**🎓** Pick projects at the *intersection* of the roles you want. "I built the tool that
tests AI" is a rarer and stronger story than "I built another AI app".

## ADR-002 — Python + FastAPI
**Context.** Needs async I/O, strong typing, auto-generated API docs; the AI/ML world is Python.
**Decision.** FastAPI + Pydantic v2.
**Alternatives.** Django/DRF (sync-first, heavier ORM coupling); Flask (no native
async/validation); Node/Express (ecosystem mismatch with ML libs); Go (great perf,
but fewer AI/ML employers expect it for this role).
**Consequences.** OpenAPI docs for free at `/docs`; validation at the edge; DI system
makes testing easy. Accept: Python's GIL — irrelevant here because we are I/O-bound.
**🎓** Choose the stack your *target employers* use; mention why the GIL doesn't matter for I/O-bound work.

## ADR-003 — Async all the way (asyncio + async SQLAlchemy)
**Context.** A run = hundreds of LLM calls that each wait 1–30 s on the network.
**Decision.** asyncio end to end; concurrency bounded by a semaphore.
**Alternatives.** Threads (≈8 MB stack each, harder to bound/cancel); multiprocessing
(for CPU work, not waiting); sync code (one call at a time → 1000 cases × 3 s = 50 min).
**Consequences.** Hundreds of in-flight calls in one process. Accept: async pitfalls
(no blocking calls in handlers; lazy-loading ORM relationships is forbidden → we use
`selectinload` and `expire_on_commit=False`).
**🎓** Know the rule: *I/O-bound → async/threads; CPU-bound → processes.*

## ADR-004 — SQLAlchemy 2.0 ORM; SQLite for dev, Postgres for prod
**Context.** Want zero-setup local dev but a real production database.
**Decision.** One ORM codebase; `DATABASE_URL` switches SQLite⇄Postgres.
**Alternatives.** Raw SQL (more control, more boilerplate, injection risk if careless);
MongoDB (relations — org→suite→run→result — are naturally relational; we need
constraints for idempotency); Postgres-only (forces Docker on every contributor).
**Consequences.** `git clone && pip install && pytest` just works. Accept: SQLite
differences (locking, types) → CI should also run against Postgres (roadmap). JSON
columns for flexible shapes (scorer params), real columns for anything we filter/join.
**🎓** "Relational for relationships and constraints; JSON for flexible, read-only payloads."

## ADR-005 — Asynchronous job pattern: `202 Accepted` + polling
**Context.** Runs take minutes; HTTP connections behind load balancers die at ~60 s.
**Decision.** POST returns 202 with a run resource; clients poll `GET /runs/{id}`.
**Alternatives.** Long synchronous request (timeouts, ties up workers); WebSockets/SSE
(nicer UX, more infra/complexity — good v2 addition); webhooks (great for integrations; roadmap).
**Consequences.** Robust and simple; CLI polls every 2 s. Accept: polling overhead (tiny).
**🎓** Any operation > a few seconds should be modelled as a *resource with a status*.

## ADR-006 — In-process queue behind a `JobQueue` protocol (not Redis/Celery yet)
**Context.** Need background execution; want minimal infra for v1.
**Decision.** `InProcessQueue` (asyncio tasks) behind a protocol; startup recovery
marks orphaned runs as `failed`.
**Alternatives.** Celery + Redis (battle-tested, heavy, sync-oriented); arq/Redis
(async-native, the planned v2); SQS (managed, AWS lock-in); FastAPI `BackgroundTasks`
(no handle to await/cancel in tests or on shutdown).
**Consequences.** One container, no broker. Accept: jobs die with the process and can't
scale independently of the API — explicitly documented with a migration path (HLD §7).
The runner is already an *idempotent consumer* (checks `status == queued`), which is
the prerequisite for at-least-once brokers.
**🎓** "Start simple, but put a seam where you know you'll need to scale." YAGNI + seams.

## ADR-007 — Provider adapters; raw HTTP for OpenAI-compatible, official SDK for Claude
**Context.** The whole point of evals is comparing models on the same suite.
**Decision.** A 1-method `Provider` protocol, a factory, and one adapter per API family.
OpenAI-compatible uses one shared `httpx.AsyncClient` (covers OpenAI, Groq, Together,
Ollama, vLLM by changing `base_url`). Claude uses the official `anthropic` SDK (typed
errors, credential resolution).
**Alternatives.** LiteLLM/LangChain (fast to start; heavy dependency, hides the very
mechanics you want to learn and explain); one vendor only (defeats the purpose).
**Consequences.** Adding Gemini/Bedrock = one new file. SDK-level retries are turned
off (`max_retries=0`) so **one** layer owns the retry policy — stacked retries multiply
attempts and distort latency metrics.
**Notable sub-decision:** server-side refusal *fallbacks* are intentionally **not**
enabled for Claude: an eval must measure exactly the model under test. A refusal is
recorded (`stop_reason`) instead of being silently answered by another model.
**🎓** Adapter + Factory patterns; "own your retry policy in exactly one place".

## ADR-008 — Scorers as a Strategy registry; AND semantics + weighted score
**Context.** Different cases need different assertions; users must configure them in YAML.
**Decision.** `@register("name")` functions returning `ScoreResult(score∈[0,1], passed)`.
A case passes only if **all** scorers pass; a weighted mean gives a continuous score.
**Alternatives.** Single global metric (too coarse); hard-coded if/else (violates
Open/Closed); pass if weighted score ≥ threshold (lets a critical safety check be
"averaged away" by good style scores — dangerous).
**Consequences.** Safety scorers act as hard gates; the continuous score still shows trends.
Unknown scorer names fail validation at the API edge (422), not mid-run.
**🎓** Separate *gating* (boolean, strict) from *ranking* (continuous) metrics.

## ADR-009 — Meter "case executions"; reserve quota before running
**Context.** Need a pricing unit and abuse protection.
**Decision.** Append-only `usage_events` ledger; quota reserved in the same transaction
as the run insert; `402` when exceeded.
**Alternatives.** Meter tokens (unpredictable for customers, depends on their model);
seats (doesn't scale with value); charge after the fact (customers can blow past limits).
**Consequences.** Predictable for customers, maps to our cost. Accept: a narrow race
under extreme concurrency (documented, with the Redis `INCRBY` fix).
**🎓** Ledgers (append-only events) beat mutable counters for auditability & billing disputes.

## ADR-010 — Idempotency keys for run creation
**Context.** CI systems retry failed steps; networks drop responses after the server did the work.
**Decision.** Optional `Idempotency-Key` header; duplicate → return the original run (200).
Enforced by an app-level lookup *and* a DB unique constraint.
**Alternatives.** None (double runs/bills); client-side dedupe (unreliable).
**Consequences.** Safe retries. The same pattern Stripe uses for payments.
**🎓** "POST is not idempotent by default — make it so when retries cost money."

## ADR-011 — API keys: prefixed, hashed with SHA-256, constant-time compare
**Context.** Machine-to-machine auth for CI.
**Decision.** `ef_<8-hex prefix>_<256-bit secret>`; store SHA-256 only; look up by prefix.
**Alternatives.** JWT (stateless but hard to revoke; overkill for API keys); bcrypt
(designed for weak human passwords — slow on every request for no benefit with
high-entropy keys); OAuth (needed later for a web UI, not for CI).
**Consequences.** Fast auth, revocable, DB leak ≠ key leak, greppable by secret scanners.
**🎓** Know *why* bcrypt is right for passwords and unnecessary for random 256-bit tokens.

## ADR-012 — Multi-tenancy: shared schema with `org_id` on every row; 404 not 403
**Context.** Many customers, one deployment.
**Decision.** Shared DB/schema; every query filtered by `org_id`; foreign resources → 404.
**Alternatives.** DB-per-tenant (strong isolation, ops nightmare at 1000s of tenants);
schema-per-tenant (middle ground, migration pain); Postgres Row-Level Security
(excellent hardening layer — good roadmap item).
**Consequences.** Cheap and simple; isolation correctness depends on code → covered by an
explicit test (`test_tenant_isolation_returns_404`).
**🎓** Tenant isolation is a *security* requirement — always have a test for it.

## ADR-013 — Regression verdict: pass-rate budget + McNemar's test
**Context.** LLM outputs are noisy; a 1-case flip shouldn't always block a release, but
real regressions must.
**Decision.** Verdict from a configurable pass-rate drop budget; report McNemar's exact
p-value and the exact list of newly failing cases alongside.
**Alternatives.** Any flip = fail (too flaky → people disable the gate); only p-value
(hard for PMs to reason about; small suites are never "significant"); unpaired z-test
(statistically wrong for paired data).
**Consequences.** Explainable gate + statistically honest context. Float comparisons use
an epsilon (a real bug our own tests caught: `0.95 − 1.0 = −0.050000000000000044`).
**🎓** Paired data → paired test. And never compare floats with bare `<`/`==`.

## ADR-014 — Testing strategy: offline mock provider, app factory, real HTTP layer
**Context.** Tests must be fast, deterministic, free, and runnable in CI without secrets.
**Decision.** `MockProvider` (can simulate latency, transient 503s, fatal 400s); a fresh
app + SQLite file per test via `create_app(settings)`; integration tests through
`httpx.ASGITransport`.
**Alternatives.** Mocking at function level everywhere (brittle, tests implementation);
calling real LLMs in tests (slow, flaky, costs money, needs secrets).
**Consequences.** ~60 tests in ~10 s; failure paths (retries, timeouts) are actually exercised.
See `04-TESTING-STRATEGY.md`.
**🎓** Design *for* testability: inject dependencies, build test doubles that model failure.

## ADR-015 — Operability built in: JSON logs, request IDs, health check, crash recovery
**Decision.** Structured JSON logging, `x-request-id` correlation, `/healthz`, Docker
`HEALTHCHECK`, non-root container, startup recovery of orphaned runs, graceful shutdown
(close queue → HTTP client → DB pool).
**🎓** "Works on my machine" isn't done. *Operable in production* is done.

## ADR-016 — Suites as code (YAML + idempotent PUT by name)
**Context.** Test cases should be reviewed in PRs next to the prompt they test.
**Decision.** YAML file in the customer's repo; CLI does `PUT /suites/by-name/{name}`
(full desired state, version++).
**Alternatives.** UI-only editing (no review, no history); PATCH per case (chatty, drift-prone).
**Consequences.** Git is the source of truth; history and review come free.
**🎓** Declarative + idempotent APIs are what make GitOps/CI integrations reliable.
