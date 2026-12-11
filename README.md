# EvalForge 🔨 — pytest for your prompts

**Regression testing & CI quality gates for LLM applications.**
Change a prompt, swap a model, tweak your RAG pipeline — EvalForge tells you *exactly*
which behaviours broke before your users do, and blocks the merge if quality drops.

```text
## EvalForge run `ed188cea` — 4/5 passed (80.0%)
model: `mock/mock-1` · avg score 0.778 · p95 latency 2 ms · tokens 30+42

| failed case      | score | why                    |
|------------------|-------|------------------------|
| warranty-unknown | 0.00  | missing: ['2 years']   |

### vs baseline `9f1c22aa`: REGRESSED
pass rate 100.0% → 80.0% (Δ -20.0%, McNemar p=1.000)
- newly failing: warranty-unknown
quality gate: FAILED   (exit code 1 → CI blocks the PR)
```

## Features
- **Suites as code** — YAML test cases versioned next to your prompts; idempotent upsert.
- **9 scorers** — `exact_match`, `contains`, `not_contains`, `regex`, `json_valid`, `similarity` (token-F1), `length`, `max_latency`, `llm_judge`.
- **Any model** — OpenAI-compatible (OpenAI, Groq, Together, Ollama, vLLM), Claude (official SDK), offline `mock`.
- **Regression reports** — newly failing/passing cases + McNemar's exact test for paired outcomes.
- **Production-grade backend** — async FastAPI, bounded concurrency, retries with jittered backoff, timeouts, idempotency keys, multi-tenant API keys, usage metering & plan quotas, JSON logs, request IDs, crash recovery.
- **CI-native CLI** — exit code 0/1/2 contract; works in any CI.

## Quick start (local, no API keys needed)
```powershell
cd evalforge
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pytest
```
```powershell
uvicorn evalforge.main:create_app --factory --reload
```
Open http://localhost:8000/docs for interactive API docs. In a second terminal:
```powershell
$org = Invoke-RestMethod -Method Post http://localhost:8000/v1/orgs -Headers @{"x-admin-token"="dev-admin-token"} -ContentType "application/json" -Body '{"name":"me"}'
```
```powershell
$env:EVALFORGE_API_KEY = $org.api_key
```
```powershell
evalforge run examples/support_bot.yaml --min-pass-rate 0.75
```

Run against a real model (keys in `.env`, see `.env.example`):
```powershell
pip install -e ".[anthropic]"
```
```powershell
evalforge run examples/support_bot.yaml --provider anthropic --model claude-opus-5-5
```

### Docker (Postgres)
```powershell
Copy-Item .env.example .env
```
```powershell
docker compose up --build
```

## Gate a pull request in CI
```yaml
- run: evalforge run evals/support_bot.yaml --label $GITHUB_SHA --baseline $BASELINE_RUN --min-pass-rate 0.9 --max-drop 0.02
```
See `.github/workflows/ci.yml` — this repo dogfoods its own gate.

## Documentation (start here if you're learning)
| Doc | What's inside |
|---|---|
| [01-HLD](docs/01-HLD.md) | problem, requirements & NFRs, C4 diagrams, sequence flow, scaling path, failure modes |
| [02-LLD](docs/02-LLD.md) | modules, class & ER diagrams, index rationale, algorithms, state machine, API contract |
| [03-DECISIONS](docs/03-DECISIONS.md) | 16 ADRs — every tech/design choice with alternatives & trade-offs |
| [04-TESTING-STRATEGY](docs/04-TESTING-STRATEGY.md) | test pyramid, techniques, determinism, coverage |
| [05-MONETIZATION](docs/05-MONETIZATION.md) | open-core pricing, unit economics, go-to-market |
| [06-LEARNING-PATH](docs/06-LEARNING-PATH.md) | 3-week plan, 10 extension exercises, résumé bullets, interview Q&A |

## Roadmap
GitHub App PR comments · web dashboard · Redis/arq workers · Alembic migrations ·
embedding-based similarity · RAG faithfulness judge · Stripe billing · scheduled drift runs.

## License
MIT
