"""FastAPI dependencies: DB session + authentication (Dependency Injection).

DI makes every route testable: tests can override ``get_session`` or the
settings without monkey-patching globals.
"""

import hmac
from collections.abc import AsyncIterator

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from evalforge.config import Settings
from evalforge.models import ApiKey, Organization
from evalforge.security import parse_prefix, verify_key


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        yield session


_UNAUTHORIZED = HTTPException(
    status.HTTP_401_UNAUTHORIZED, "invalid or missing API key", headers={"WWW-Authenticate": "Bearer"}
)


async def get_org(
    authorization: str | None = Header(default=None),
    session: AsyncSession = Depends(get_session),
) -> Organization:
    if not authorization or not authorization.startswith("Bearer "):
        raise _UNAUTHORIZED
    key = authorization.removeprefix("Bearer ").strip()
    try:
        prefix = parse_prefix(key)
    except ValueError:
        raise _UNAUTHORIZED from None
    row = await session.scalar(select(ApiKey).where(ApiKey.prefix == prefix, ApiKey.revoked.is_(False)))
    # Same error for "no such key" and "wrong secret": don't tell attackers which part was right.
    if row is None or not verify_key(key, row.key_hash):
        raise _UNAUTHORIZED
    org = await session.get(Organization, row.org_id)
    if org is None:
        raise _UNAUTHORIZED
    return org


def require_admin(
    x_admin_token: str | None = Header(default=None),
    settings: Settings = Depends(get_settings_dep),
) -> None:
    if not x_admin_token or not hmac.compare_digest(x_admin_token, settings.admin_token):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "admin token required")
