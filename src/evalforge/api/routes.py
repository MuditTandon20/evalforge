"""HTTP routes (the 'imperative shell'). Thin: validate -> call service -> map errors.

Multi-tenancy rule enforced everywhere: every lookup is filtered by the
caller's org_id, and a resource owned by another org returns **404, not 403**
— a 403 would leak that the ID exists.
"""

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from evalforge import schemas as S
from evalforge.api.deps import get_org, get_session, require_admin
from evalforge.models import ApiKey, CaseResult, EvalCase, Organization, Run, Suite, utcnow
from evalforge.security import generate_api_key
from evalforge.services import metering
from evalforge.services.regression import CaseOutcome, compare_runs
from evalforge.services.runner import execute_run

router = APIRouter(prefix="/v1")


# ------------------------------------------------------------------ orgs
@router.post("/orgs", response_model=S.OrgCreated, status_code=201, dependencies=[Depends(require_admin)])
async def create_org(body: S.OrgCreate, session: AsyncSession = Depends(get_session)):
    org = Organization(name=body.name, plan=body.plan)
    session.add(org)
    await session.flush()  # assigns org.id
    key, prefix, key_hash = generate_api_key()
    session.add(ApiKey(org_id=org.id, prefix=prefix, key_hash=key_hash))
    await session.commit()
    return S.OrgCreated(org_id=org.id, name=org.name, plan=org.plan, api_key=key)


@router.get("/me", response_model=S.OrgOut)
async def me(org: Organization = Depends(get_org)):
    return org


@router.get("/usage", response_model=S.UsageOut)
async def usage(org: Organization = Depends(get_org), session: AsyncSession = Depends(get_session)):
    return S.UsageOut(
        plan=org.plan,
        period_start=metering.period_start(),
        case_executions_used=await metering.used_this_period(session, org.id),
        case_executions_limit=metering.PLAN_LIMITS.get(org.plan, metering.PLAN_LIMITS["free"]),
    )


# ------------------------------------------------------------------ suites
async def _get_suite(session: AsyncSession, org: Organization, suite_id: str) -> Suite:
    suite = await session.scalar(
        select(Suite).where(Suite.id == suite_id, Suite.org_id == org.id).options(selectinload(Suite.cases))
    )
    if suite is None:
        raise HTTPException(404, "suite not found")
    return suite


@router.put("/suites/by-name/{name}", response_model=S.SuiteDetail)
async def upsert_suite(
    name: str,
    body: S.SuiteUpsert,
    response: Response,
    org: Organization = Depends(get_org),
    session: AsyncSession = Depends(get_session),
):
    """Declarative, idempotent 'suite as code': PUT the full desired state.

    Sending the same YAML twice is a no-op from the user's perspective, which
    is exactly what you want from a CI job that runs on every commit.
    """
    suite = await session.scalar(
        select(Suite).where(Suite.org_id == org.id, Suite.name == name).options(selectinload(Suite.cases))
    )
    if suite is None:
        suite = Suite(org_id=org.id, name=name, cases=[])
        session.add(suite)
        response.status_code = status.HTTP_201_CREATED
    else:
        suite.version += 1
        suite.updated_at = utcnow()
        suite.cases.clear()
        await session.flush()  # delete old cases before inserting same-named ones
    suite.description = body.description
    suite.cases.extend(
        EvalCase(
            name=c.name, position=i, input=c.input, expected=c.expected,
            scorers=[sp.model_dump() for sp in c.scorers], tags=c.tags,
        )
        for i, c in enumerate(body.cases)
    )
    await session.commit()
    return await _get_suite(session, org, suite.id)


@router.get("/suites", response_model=list[S.SuiteOut])
async def list_suites(org: Organization = Depends(get_org), session: AsyncSession = Depends(get_session)):
    return (await session.scalars(select(Suite).where(Suite.org_id == org.id).order_by(Suite.name))).all()


@router.get("/suites/{suite_id}", response_model=S.SuiteDetail)
async def get_suite(suite_id: str, org: Organization = Depends(get_org), session: AsyncSession = Depends(get_session)):
    return await _get_suite(session, org, suite_id)


# ------------------------------------------------------------------ runs
async def _get_run(session: AsyncSession, org: Organization, run_id: str) -> Run:
    run = await session.scalar(select(Run).where(Run.id == run_id, Run.org_id == org.id))
    if run is None:
        raise HTTPException(404, "run not found")
    return run


@router.post("/suites/{suite_id}/runs", response_model=S.RunOut, status_code=202)
async def create_run(
    suite_id: str,
    body: S.RunCreate,
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, max_length=100),
    org: Organization = Depends(get_org),
    session: AsyncSession = Depends(get_session),
):
    """Async job pattern: 202 Accepted + a resource the client polls.

    LLM runs take minutes; holding an HTTP request open that long breaks on
    load balancers (typical 60s idle timeout) and wastes a worker.
    """
    if idempotency_key:
        existing = await session.scalar(
            select(Run).where(Run.org_id == org.id, Run.idempotency_key == idempotency_key)
        )
        if existing:
            response.status_code = status.HTTP_200_OK
            return existing

    suite = await _get_suite(session, org, suite_id)
    run = Run(
        org_id=org.id, suite_id=suite.id, suite_version=suite.version, target=body.target.model_dump(),
        label=body.label, idempotency_key=idempotency_key, total_cases=len(suite.cases),
    )
    session.add(run)
    await session.flush()
    try:
        await metering.reserve(session, org.id, org.plan, len(suite.cases), run.id)
        await session.commit()
    except metering.QuotaExceeded as e:
        await session.rollback()
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, str(e)) from None
    except IntegrityError:  # two concurrent requests with the same idempotency key
        await session.rollback()
        existing = await session.scalar(
            select(Run).where(Run.org_id == org.id, Run.idempotency_key == idempotency_key)
        )
        if existing is None:
            raise
        response.status_code = status.HTTP_200_OK
        return existing

    st = request.app.state
    await st.queue.enqueue(execute_run, run.id, st.sessionmaker, st.settings, st.http)
    return run


@router.get("/runs", response_model=list[S.RunOut])
async def list_runs(
    suite_id: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    org: Organization = Depends(get_org),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(Run).where(Run.org_id == org.id)
    if suite_id:
        stmt = stmt.where(Run.suite_id == suite_id)
    return (await session.scalars(stmt.order_by(Run.created_at.desc()).limit(limit))).all()


@router.get("/runs/{run_id}", response_model=S.RunOut)
async def get_run(run_id: str, org: Organization = Depends(get_org), session: AsyncSession = Depends(get_session)):
    return await _get_run(session, org, run_id)


@router.get("/runs/{run_id}/results", response_model=list[S.CaseResultOut])
async def get_results(
    run_id: str,
    failed_only: bool = False,
    org: Organization = Depends(get_org),
    session: AsyncSession = Depends(get_session),
):
    await _get_run(session, org, run_id)
    stmt = select(CaseResult).where(CaseResult.run_id == run_id)
    if failed_only:
        stmt = stmt.where(CaseResult.passed.is_(False))
    return (await session.scalars(stmt.order_by(CaseResult.case_name))).all()


@router.get("/runs/{run_id}/compare/{baseline_id}")
async def compare(
    run_id: str,
    baseline_id: str,
    max_pass_rate_drop: float = Query(default=0.0, ge=0, le=1),
    org: Organization = Depends(get_org),
    session: AsyncSession = Depends(get_session),
):
    candidate, baseline = await _get_run(session, org, run_id), await _get_run(session, org, baseline_id)
    for r in (candidate, baseline):
        if r.status != "completed":
            raise HTTPException(409, f"run {r.id} is {r.status}, not completed")

    async def outcomes(rid: str) -> list[CaseOutcome]:
        rows = (await session.scalars(select(CaseResult).where(CaseResult.run_id == rid))).all()
        # Match by case *name*: case ids change when a suite is re-upserted, names are stable.
        return [CaseOutcome(r.case_name, r.case_name, r.passed, r.score, r.latency_ms) for r in rows]

    report = compare_runs(
        baseline.id, await outcomes(baseline.id), candidate.id, await outcomes(candidate.id),
        max_pass_rate_drop=max_pass_rate_drop,
    )
    out = report.to_dict()
    out["latency_p95_delta_ms"] = (
        None if candidate.p95_latency_ms is None or baseline.p95_latency_ms is None
        else round(candidate.p95_latency_ms - baseline.p95_latency_ms, 1)
    )
    return out
