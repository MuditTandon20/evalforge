# 05 — Monetisation Plan

> Honest framing: this is a credible *micro-SaaS / open-core* business, not a
> guaranteed income. Its biggest payoff for you is likely the **job** it helps you
> land; revenue is a bonus that also proves you can ship to real users.

## 1. Who pays and why
| Segment | Pain | Willingness to pay |
|---|---|---|
| Indie devs / small startups shipping LLM features | prompt changes break things silently | low–medium ($0–29/mo) |
| Agencies building chatbots for clients | must *prove* quality to clients each release | medium ($49–199/mo) — the report is a deliverable |
| Mid-size product teams | need CI gates, history, audit trail | high ($199+/mo) |

Lead with **agencies & small teams**: they feel the pain, decide fast, and the PR
report doubles as a client-facing artifact.

## 2. Model: open-core
* **Open source (MIT):** this repo — self-host, CLI, all scorers. Drives adoption & GitHub stars (which also help your résumé).
* **Hosted cloud (paid):** no infra, history, team accounts, GitHub PR comments, dashboards, managed judge models.

| Plan | Price | Case executions / mo | Extras |
|---|---|---|---|
| Free | $0 | 1,000 | 1 user, 7-day history |
| Pro | $29 | 50,000 | GitHub PR comments, 90-day history |
| Team | $199 | 500,000 | SSO, unlimited history, Slack alerts, priority queue |
| Enterprise | custom | custom | self-hosted support, SLA, VPC |

Limits already enforced in code: `services/metering.py::PLAN_LIMITS` + HTTP 402.

## 3. Unit economics (sanity check)
* Hosting: 1 small VM + managed Postgres ≈ $30–60/mo covers early hundreds of users.
* Customers bring their **own** model API keys (BYOK) → you don't pay for their LLM calls.
* The only LLM cost you carry is the optional managed judge — price it into Pro/Team or meter it separately.
* ⇒ Gross margin > 85 % once a few Pro customers exist. Break-even ≈ 2–3 Pro subscribers.

## 4. Go-to-market (zero budget)
1. Publish on GitHub with a great README + GIF of the PR comment.
2. Write 3 posts: *"Why your LLM app needs regression tests"*, *"McNemar's test: the statistic every eval tool should use"*, *"How I gate prompt changes in CI"*. Post on LinkedIn, dev.to, r/LocalLLaMA, Hacker News (Show HN).
3. Ship a **GitHub Action** wrapper (`uses: you/evalforge-action@v1`) — distribution through the marketplace.
4. Offer free setup calls to 10 agencies → testimonials → case studies.
5. Freelance offering: "I'll set up LLM regression testing for your product" ($300–1,000 fixed fee) — immediate cash, real feedback.

## 5. What to build next for paying users (priority order)
1. GitHub App posting the markdown report on PRs (the "aha" feature).
2. Minimal web dashboard: run history + pass-rate trend chart.
3. Stripe Checkout + webhook → set `organizations.plan`.
4. Dataset import from production logs (CSV/JSONL) → "turn real failures into test cases".
5. Scheduled runs (nightly drift detection against provider model updates).

## 6. Risks
* Competition (Promptfoo, Braintrust, LangSmith, DeepEval). **Differentiator:** dead-simple
  CI-first workflow, statistically honest regression verdicts, open-core self-hosting, low price.
* Providers may ship built-in evals → stay model-agnostic; that's the value they can't offer.
