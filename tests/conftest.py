"""Test fixtures.

Each test gets a brand-new app + SQLite file in a temp dir -> tests are
isolated and order-independent (you can run them in parallel with xdist).
"""

import httpx
import pytest

from evalforge.config import Settings
from evalforge.main import create_app

ADMIN = "test-admin"


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        admin_token=ADMIN,
        retry_base_delay_s=0.001,  # keep retry tests fast
        case_timeout_s=2.0,
        log_level="WARNING",
    )


@pytest.fixture
async def app(settings):
    app = create_app(settings)
    async with app.router.lifespan_context(app):  # httpx's ASGITransport doesn't run lifespan
        yield app


@pytest.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def make_org(client: httpx.AsyncClient, name: str = "acme", plan: str = "free") -> dict:
    r = await client.post("/v1/orgs", json={"name": name, "plan": plan}, headers={"x-admin-token": ADMIN})
    assert r.status_code == 201, r.text
    body = r.json()
    body["headers"] = {"Authorization": f"Bearer {body['api_key']}"}
    return body


@pytest.fixture
async def org(client):
    return await make_org(client)
