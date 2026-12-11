"""Database engine/session factory.

WHY async SQLAlchemy: the workload is I/O bound (LLM calls take seconds, DB calls
milliseconds). An async stack lets one process juggle hundreds of in-flight LLM
calls without one thread per call.

WHY a sessionmaker instead of a global session: each request / background job
gets its own short-lived unit of work -> no cross-request state leaks.
"""

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


def make_engine(url: str) -> AsyncEngine:
    engine = create_async_engine(url, pool_pre_ping=True)
    if url.startswith("sqlite"):
        # SQLite ignores foreign keys unless asked, and WAL mode lets readers and a
        # writer work concurrently (the API reads while the runner writes).
        @event.listens_for(engine.sync_engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _):  # pragma: no cover - trivial
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.close()

    return engine


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False: objects stay readable after commit, which is what
    # you want when you return them in an HTTP response.
    return async_sessionmaker(engine, expire_on_commit=False)


async def create_schema(engine: AsyncEngine) -> None:
    """Dev convenience. In production use Alembic migrations (see docs/03-DECISIONS.md)."""
    from evalforge import models  # noqa: F401  (register tables)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
