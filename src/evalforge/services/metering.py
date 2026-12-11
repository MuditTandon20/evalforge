"""Usage metering & quota enforcement — the monetisation backbone.

We meter *case executions* (one test case run against one model). It is the
unit that maps to our own cost (compute + judge calls) AND to customer value,
which makes it a fair, explainable pricing metric.
"""

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from evalforge.models import UsageEvent

PLAN_LIMITS: dict[str, int] = {
    "free": 1_000,      # hobby / students: enough for a real project
    "pro": 50_000,      # indie devs & startups ($29/mo)
    "team": 500_000,    # teams with CI on every PR ($199/mo)
}


class QuotaExceeded(Exception):
    def __init__(self, used: int, requested: int, limit: int):
        super().__init__(f"quota exceeded: used {used} + requested {requested} > limit {limit}")
        self.used, self.requested, self.limit = used, requested, limit


def period_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def used_this_period(session: AsyncSession, org_id: str) -> int:
    stmt = select(func.coalesce(func.sum(UsageEvent.quantity), 0)).where(
        UsageEvent.org_id == org_id,
        UsageEvent.kind == "case_execution",
        UsageEvent.created_at >= period_start(),
    )
    return int(await session.scalar(stmt) or 0)


async def reserve(session: AsyncSession, org_id: str, plan: str, quantity: int, ref_id: str) -> None:
    """Check the quota and record usage up-front ("reserve then run").

    Reserving before execution prevents a customer from starting 50 runs at
    once and blowing past their limit. The caller commits in the same
    transaction as the Run row, so the reservation and the run are atomic.
    (Under very high concurrency you would add a row lock / Redis counter.)
    """
    limit = PLAN_LIMITS.get(plan, PLAN_LIMITS["free"])
    used = await used_this_period(session, org_id)
    if used + quantity > limit:
        raise QuotaExceeded(used, quantity, limit)
    session.add(UsageEvent(org_id=org_id, kind="case_execution", quantity=quantity, ref_id=ref_id))
