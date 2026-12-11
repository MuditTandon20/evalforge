"""Integration tests through the real HTTP layer (ASGI, no network)."""

from conftest import ADMIN, make_org

SUITE = {
    "description": "demo",
    "cases": [
        {"name": "greets", "input": "hello", "scorers": [{"type": "contains", "params": {"values": ["hello"]}}]},
        {"name": "capital", "input": "capital of france?", "expected": "Paris",
         "scorers": [{"type": "exact_match"}]},
    ],
}
MOCK = {"provider": "mock", "model": "m", "params": {"responses": {"capital of france?": "Paris"}}}


async def upsert(client, org, name="demo", body=SUITE):
    r = await client.put(f"/v1/suites/by-name/{name}", json=body, headers=org["headers"])
    assert r.status_code in (200, 201), r.text
    return r.json()


async def run_and_wait(client, app, org, suite_id, target=MOCK, **headers):
    r = await client.post(f"/v1/suites/{suite_id}/runs", json={"target": target},
                          headers={**org["headers"], **headers})
    assert r.status_code in (200, 202), r.text
    await app.state.queue.join()
    return (await client.get(f"/v1/runs/{r.json()['id']}", headers=org["headers"])).json()


# ---------------------------------------------------------------- auth
async def test_healthz(client):
    assert (await client.get("/healthz")).json()["status"] == "ok"


async def test_org_creation_requires_admin(client):
    assert (await client.post("/v1/orgs", json={"name": "x"})).status_code == 403
    assert (await client.post("/v1/orgs", json={"name": "x"}, headers={"x-admin-token": "wrong"})).status_code == 403


async def test_auth_failures_are_uniform_401(client, org):
    for header in [None, "Bearer nope", "Bearer ef_00000000_x", f"Bearer {org['api_key']}x"]:
        headers = {"Authorization": header} if header else {}
        r = await client.get("/v1/me", headers=headers)
        assert r.status_code == 401 and r.json()["detail"] == "invalid or missing API key"


async def test_me(client, org):
    assert (await client.get("/v1/me", headers=org["headers"])).json()["name"] == "acme"


async def test_request_id_is_echoed(client):
    r = await client.get("/healthz", headers={"x-request-id": "abc123"})
    assert r.headers["x-request-id"] == "abc123"


# ---------------------------------------------------------------- suites
async def test_upsert_is_idempotent_and_versions(client, org):
    first = await upsert(client, org)
    second = await upsert(client, org)
    assert first["id"] == second["id"]
    assert (first["version"], second["version"]) == (1, 2)
    assert [c["name"] for c in second["cases"]] == ["greets", "capital"]


async def test_validation_rejects_unknown_scorer_and_duplicates(client, org):
    bad = {"cases": [{"name": "a", "input": "x", "scorers": [{"type": "vibes"}]}]}
    r = await client.put("/v1/suites/by-name/bad", json=bad, headers=org["headers"])
    assert r.status_code == 422 and "unknown scorer" in r.text

    dup = {"cases": [SUITE["cases"][0], SUITE["cases"][0]]}
    r = await client.put("/v1/suites/by-name/bad", json=dup, headers=org["headers"])
    assert r.status_code == 422 and "duplicate" in r.text


async def test_tenant_isolation_returns_404(client, app, org):
    suite = await upsert(client, org)
    run = await run_and_wait(client, app, org, suite["id"])
    other = await make_org(client, "evil-corp")
    assert (await client.get(f"/v1/suites/{suite['id']}", headers=other["headers"])).status_code == 404
    assert (await client.get(f"/v1/runs/{run['id']}", headers=other["headers"])).status_code == 404
    assert (await client.get("/v1/suites", headers=other["headers"])).json() == []
    r = await client.post(f"/v1/suites/{suite['id']}/runs", json={"target": MOCK}, headers=other["headers"])
    assert r.status_code == 404


# ---------------------------------------------------------------- runs
async def test_full_run_lifecycle(client, app, org):
    suite = await upsert(client, org)
    run = await run_and_wait(client, app, org, suite["id"])
    assert run["status"] == "completed"
    assert run["total_cases"] == 2 and run["passed_cases"] == 2 and run["pass_rate"] == 1.0
    assert run["p95_latency_ms"] is not None and run["input_tokens"] > 0

    results = (await client.get(f"/v1/runs/{run['id']}/results", headers=org["headers"])).json()
    assert {r["case_name"] for r in results} == {"greets", "capital"}
    assert all(r["passed"] for r in results)

    usage = (await client.get("/v1/usage", headers=org["headers"])).json()
    assert usage["case_executions_used"] == 2


async def test_failed_cases_and_filter(client, app, org):
    suite = await upsert(client, org)
    run = await run_and_wait(client, app, org, suite["id"], target={"provider": "mock", "model": "m"})
    assert run["passed_cases"] == 1  # echo provider fails the 'capital' case
    failed = (await client.get(f"/v1/runs/{run['id']}/results?failed_only=true", headers=org["headers"])).json()
    assert [r["case_name"] for r in failed] == ["capital"]


async def test_provider_errors_are_isolated_per_case(client, app, org):
    suite = await upsert(client, org)
    run = await run_and_wait(client, app, org, suite["id"],
                             target={"provider": "mock", "model": "m", "params": {"fatal": True}})
    assert run["status"] == "completed" and run["errored_cases"] == 2 and run["passed_cases"] == 0
    results = (await client.get(f"/v1/runs/{run['id']}/results", headers=org["headers"])).json()
    assert all("fatal" in r["error"] for r in results)


async def test_idempotency_key_prevents_duplicate_runs(client, app, org):
    suite = await upsert(client, org)
    a = await run_and_wait(client, app, org, suite["id"], **{"Idempotency-Key": "ci-123"})
    b = await run_and_wait(client, app, org, suite["id"], **{"Idempotency-Key": "ci-123"})
    assert a["id"] == b["id"]
    usage = (await client.get("/v1/usage", headers=org["headers"])).json()
    assert usage["case_executions_used"] == 2  # billed once


async def test_unknown_provider_is_422(client, org):
    suite = await upsert(client, org)
    r = await client.post(f"/v1/suites/{suite['id']}/runs", json={"target": {"provider": "x", "model": "m"}},
                          headers=org["headers"])
    assert r.status_code == 422


async def test_quota_exceeded_returns_402(client, app, monkeypatch):
    from evalforge.services import metering

    monkeypatch.setitem(metering.PLAN_LIMITS, "free", 3)
    org = await make_org(client, "tiny")
    suite = await upsert(client, org)
    await run_and_wait(client, app, org, suite["id"])  # uses 2 of 3
    r = await client.post(f"/v1/suites/{suite['id']}/runs", json={"target": MOCK}, headers=org["headers"])
    assert r.status_code == 402 and "quota exceeded" in r.text


async def test_compare_detects_regression(client, app, org):
    suite = await upsert(client, org)
    good = await run_and_wait(client, app, org, suite["id"])
    bad = await run_and_wait(client, app, org, suite["id"], target={"provider": "mock", "model": "m"})
    r = await client.get(f"/v1/runs/{bad['id']}/compare/{good['id']}", headers=org["headers"])
    report = r.json()
    assert report["verdict"] == "regressed"
    assert report["newly_failing"] == ["capital"]
    assert report["pass_rate_delta"] == -0.5

    # The reverse direction is an improvement.
    r = await client.get(f"/v1/runs/{good['id']}/compare/{bad['id']}", headers=org["headers"])
    assert r.json()["verdict"] == "improved"


async def test_list_runs(client, app, org):
    suite = await upsert(client, org)
    await run_and_wait(client, app, org, suite["id"])
    await run_and_wait(client, app, org, suite["id"])
    runs = (await client.get(f"/v1/runs?suite_id={suite['id']}", headers=org["headers"])).json()
    assert len(runs) == 2


async def test_admin_constant_is_used(client):
    # guards against fixture drift
    r = await client.post("/v1/orgs", json={"name": "y"}, headers={"x-admin-token": ADMIN})
    assert r.status_code == 201
