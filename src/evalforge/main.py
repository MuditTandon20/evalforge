"""Application factory + lifespan.

WHY a factory (``create_app(settings)``) instead of a module-level ``app``:
tests build an isolated app per test with its own DB, and nothing leaks
between tests through import-time globals.
"""

import json
import logging
import time
import uuid
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from sqlalchemy import update

from evalforge import __version__
from evalforge.api.routes import router
from evalforge.config import Settings, get_settings
from evalforge.db import create_schema, make_engine, make_sessionmaker
from evalforge.jobs import InProcessQueue
from evalforge.models import Run, utcnow

log = logging.getLogger("evalforge")


class JsonFormatter(logging.Formatter):
    """Structured logs: one JSON object per line -> searchable in Datadog/Loki/CloudWatch."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {"level": record.levelname, "logger": record.name, "msg": record.getMessage()}
        payload.update(getattr(record, "extra_fields", {}))
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def _configure_logging(level: str) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger("evalforge")
    root.handlers[:] = [handler]
    root.setLevel(level)


async def _recover_orphaned_runs(sessionmaker) -> None:
    """In-process jobs die with the process. On boot, anything still 'queued' or
    'running' is an orphan from a crash/deploy -> mark failed so clients don't
    poll forever. (A durable queue would re-deliver instead — see ADR-006.)"""
    async with sessionmaker() as s:
        res = await s.execute(
            update(Run)
            .where(Run.status.in_(["queued", "running"]))
            .values(status="failed", error="interrupted by server restart", finished_at=utcnow())
        )
        await s.commit()
        if res.rowcount:
            log.warning("marked %d orphaned runs as failed", res.rowcount)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    _configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = make_engine(settings.database_url)
        await create_schema(engine)
        app.state.settings = settings
        app.state.sessionmaker = make_sessionmaker(engine)
        # ONE shared HTTP client for the whole process -> connection pooling.
        app.state.http = httpx.AsyncClient(timeout=httpx.Timeout(settings.case_timeout_s, connect=10))
        app.state.queue = InProcessQueue()
        await _recover_orphaned_runs(app.state.sessionmaker)
        yield
        # Graceful shutdown: stop jobs, close sockets, close the DB pool.
        await app.state.queue.close()
        await app.state.http.aclose()
        await engine.dispose()

    app = FastAPI(
        title="EvalForge",
        version=__version__,
        description="Regression testing & quality gates for LLM applications.",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        # Correlation ID: propagate the caller's or mint one; echo it back so a
        # user's bug report can be matched to our logs in seconds.
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        start = time.perf_counter()
        response = await call_next(request)
        response.headers["x-request-id"] = rid
        log.info(
            "request",
            extra={"extra_fields": {
                "request_id": rid, "method": request.method, "path": request.url.path,
                "status": response.status_code, "ms": round((time.perf_counter() - start) * 1000, 1),
            }},
        )
        return response

    @app.get("/healthz", tags=["ops"])
    async def healthz():
        return {"status": "ok", "version": __version__}

    app.include_router(router)
    return app


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run("evalforge.main:create_app", factory=True, host="0.0.0.0", port=8000)
