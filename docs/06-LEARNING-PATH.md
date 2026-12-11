# 06 — Learning Path & Interview Playbook

The goal isn't "have a repo". It's **being able to explain every line** and extend it
under pressure. Work through this in order.

## Week 1 — Read & run (understand)
1. Run it: README quick start. Hit `/docs`, create an org, run the example suite.
2. Read in this order (each file's docstring explains its *why*):
   `config.py → models.py → schemas.py → security.py → api/deps.py → api/routes.py →
   jobs.py → services/runner.py → scorers/* → services/regression.py → cli.py`.
3. For each ADR in `03-DECISIONS.md`, say the decision + one alternative + the trade-off **out loud** in under 60 seconds. Record yourself.
4. Break things on purpose: remove the `org_id` filter in `_get_run` → which test fails? Remove the epsilon in `compare_runs` → which test fails? (This is how you learn what the tests protect.)

## Week 2 — Extend (build muscle)
Do these exercises; each maps to a skill employers screen for.

| # | Exercise | Skill it proves |
|---|---|---|
| 1 | Add a `semantic_similarity` scorer using sentence-transformers embeddings + cosine | ML / embeddings |
| 2 | Add a `faithfulness` judge for RAG: is every claim supported by a given context? | AI evaluation |
| 3 | Add Alembic migrations; add a `runs.duration_ms` column via migration | backend / DB ops |
| 4 | Replace `InProcessQueue` with an `ArqQueue` (Redis) + a separate worker process | distributed systems |
| 5 | Add a per-provider token-bucket rate limiter (in Redis) | scalability |
| 6 | Hypothesis property tests for `token_f1` and `mcnemar_exact_p` | QA / SDET |
| 7 | Locust load test; write up where it broke and why | performance testing |
| 8 | GitHub Action that posts `render_report` as a PR comment | DevOps / CI |
| 9 | `GET /v1/suites/{id}/trend` — pass rate over the last N runs | API design / SQL |
| 10 | Response cache keyed by sha256(model, system, prompt, params) | caching / cost |

## Week 3 — Ship (prove)
* Deploy with `docker compose` to a $5–10 VPS (or Render/Fly/Railway).
* Write the README GIF + one blog post (see 05-MONETIZATION).
* Put it on your résumé (below) and pin it on GitHub.

## Résumé bullets (edit numbers to your real ones)
- Built **EvalForge**, an open-source LLM regression-testing platform (FastAPI, async SQLAlchemy, Postgres, Docker) that gates prompt/model changes in CI via pass-rate thresholds and McNemar significance testing.
- Designed a fault-tolerant async run executor with bounded concurrency, exponential backoff with full jitter, per-case timeouts and failure isolation; supports OpenAI-compatible APIs and Claude through a provider-adapter layer.
- Implemented multi-tenant API-key auth (hashed keys, tenant isolation), idempotent job creation and usage-metered plan quotas for a SaaS billing model.
- Wrote 57 unit/integration tests (86% coverage) with fault injection; caught and fixed an IEEE-754 boundary bug in regression gating.

## Interview questions this project prepares you for
**Backend**
- *How do you make a POST endpoint safe to retry?* → ADR-010.
- *Why not hold a DB transaction during the LLM call?* → LLD §4 (pool exhaustion).
- *How would you scale this to 100× load?* → HLD §7 table.
- *How do you prevent one tenant from reading another's data?* → ADR-012 + the test.
- *Why 202 and not 200/201?* → LLD §7.

**AI/ML**
- *How do you evaluate an LLM when there's no single right answer?* → layered scorers; deterministic first, LLM-judge for fuzzy rubric criteria.
- *What are the weaknesses of LLM-as-a-judge and how do you mitigate them?* → `scorers/judge.py` docstring.
- *Your new prompt passes 2 more cases and fails 1 — is it better?* → McNemar, paired data, ADR-013.
- *Why token F1 instead of exact match?* → robustness to paraphrase; know its blind spot (no semantics → exercise #1).

**QA / SDET**
- *How do you test retry logic without a flaky network?* → fault-injecting mock provider.
- *How do you keep async tests from being flaky?* → join the queue, no sleeps; isolated DB per test.
- *What's your test pyramid and why?* → 04-TESTING-STRATEGY.
- *Tell me about a bug your tests caught.* → the float epsilon bug (true story from building this).

## Concepts glossary (look each up until you can teach it)
asyncio event loop · semaphore · backoff with jitter · idempotency · ACID transaction ·
unique constraint · N+1 query / `selectinload` · connection pool · multi-tenancy ·
constant-time comparison · 12-factor config · adapter / strategy / factory / registry patterns ·
functional core–imperative shell · McNemar's test · nearest-rank percentile · p95 latency ·
token F1 · LLM-as-a-judge · open-core business model.
