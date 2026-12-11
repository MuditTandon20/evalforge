"""ORM models (the persistence layer). See docs/02-LLD.md for the ER diagram.

Design notes:
* Every tenant-owned table carries ``org_id`` so *every* query can be scoped by
  tenant. This is the "shared database, shared schema" multi-tenancy model.
* IDs are random UUID hex strings, not auto-increment ints, so they are not
  guessable (no ID enumeration attacks) and can be generated client-side.
* Flexible, evolving shapes (scorer configs, per-case scores, target model
  config) are stored as JSON — relational columns for what we filter/join on,
  JSON for what we only read back.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from evalforge.db import Base


def new_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    plan: Mapped[str] = mapped_column(String(20), default="free")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ApiKey(Base):
    """We store only a SHA-256 hash of the key; the plaintext is shown once."""

    __tablename__ = "api_keys"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    prefix: Mapped[str] = mapped_column(String(16), unique=True, index=True)  # O(1) lookup
    key_hash: Mapped[str] = mapped_column(String(64))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Suite(Base):
    """A named collection of eval cases — think 'a pytest file for one LLM feature'."""

    __tablename__ = "suites"
    __table_args__ = (UniqueConstraint("org_id", "name", name="uq_suite_org_name"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(Integer, default=1)  # bumped on every upsert
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    cases: Mapped[list["EvalCase"]] = relationship(
        back_populates="suite", cascade="all, delete-orphan", order_by="EvalCase.position"
    )


class EvalCase(Base):
    # Named EvalCase (not TestCase) so pytest never tries to collect it.
    __tablename__ = "eval_cases"
    __table_args__ = (UniqueConstraint("suite_id", "name", name="uq_case_suite_name"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    suite_id: Mapped[str] = mapped_column(ForeignKey("suites.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0)
    input: Mapped[str] = mapped_column(Text)
    expected: Mapped[str | None] = mapped_column(Text, nullable=True)
    scorers: Mapped[list] = mapped_column(JSON, default=list)  # [{type, params, weight}]
    tags: Mapped[list] = mapped_column(JSON, default=list)

    suite: Mapped[Suite] = relationship(back_populates="cases")


class Run(Base):
    """One execution of a suite against one target model configuration.

    State machine:  queued -> running -> completed | failed
    """

    __tablename__ = "runs"
    __table_args__ = (
        # Idempotency: the same client retrying POST /runs must not create two runs.
        UniqueConstraint("org_id", "idempotency_key", name="uq_run_idempotency"),
        Index("ix_runs_suite_created", "suite_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    suite_id: Mapped[str] = mapped_column(ForeignKey("suites.id", ondelete="CASCADE"))
    suite_version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="queued")
    target: Mapped[dict] = mapped_column(JSON)  # {provider, model, system_prompt, params...}
    label: Mapped[str | None] = mapped_column(String(200), nullable=True)  # e.g. git sha
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True)

    total_cases: Mapped[int] = mapped_column(Integer, default=0)
    passed_cases: Mapped[int] = mapped_column(Integer, default=0)
    errored_cases: Mapped[int] = mapped_column(Integer, default=0)
    avg_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    p50_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    p95_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    @property
    def pass_rate(self) -> float | None:
        return None if not self.total_cases else self.passed_cases / self.total_cases


class CaseResult(Base):
    __tablename__ = "case_results"
    __table_args__ = (UniqueConstraint("run_id", "case_id", name="uq_result_run_case"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    case_id: Mapped[str] = mapped_column(String(32))  # not an FK: suites can be edited later
    case_name: Mapped[str] = mapped_column(String(200))  # denormalised for stable reports
    output: Mapped[str | None] = mapped_column(Text, nullable=True)
    scores: Mapped[list] = mapped_column(JSON, default=list)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    passed: Mapped[bool] = mapped_column(Boolean, default=False)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class UsageEvent(Base):
    """Append-only metering ledger -> billing & quota enforcement."""

    __tablename__ = "usage_events"
    __table_args__ = (Index("ix_usage_org_time", "org_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    org_id: Mapped[str] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(40))  # "case_execution"
    quantity: Mapped[int] = mapped_column(Integer)
    ref_id: Mapped[str | None] = mapped_column(String(32), nullable=True)  # run id
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
