"""API contracts (DTOs). Kept separate from ORM models on purpose:

* The DB shape and the public API evolve at different speeds.
* We never accidentally serialise a secret column (e.g. key_hash).
* Validation happens at the edge: bad input is a 422 *before* any work starts.
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from evalforge.providers import SUPPORTED_PROVIDERS
from evalforge.scorers import REGISTRY


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------- orgs ----------------
class OrgCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    plan: str = Field(default="free", pattern="^(free|pro|team)$")


class OrgCreated(BaseModel):
    org_id: str
    name: str
    plan: str
    api_key: str = Field(description="Shown ONCE. Store it in your secret manager.")


class OrgOut(ORM):
    id: str
    name: str
    plan: str


# ---------------- suites ----------------
class ScorerSpec(BaseModel):
    type: str
    params: dict[str, Any] = Field(default_factory=dict)
    weight: float = Field(default=1.0, gt=0)

    @field_validator("type")
    @classmethod
    def known_scorer(cls, v: str) -> str:
        if v not in REGISTRY:
            raise ValueError(f"unknown scorer '{v}'. available: {sorted(REGISTRY)}")
        return v


class CaseIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    input: str = Field(min_length=1)
    expected: str | None = None
    scorers: list[ScorerSpec] = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)


class SuiteUpsert(BaseModel):
    description: str = ""
    cases: list[CaseIn] = Field(min_length=1, max_length=5000)

    @field_validator("cases")
    @classmethod
    def unique_names(cls, cases: list[CaseIn]) -> list[CaseIn]:
        names = [c.name for c in cases]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            raise ValueError(f"duplicate case names: {sorted(dupes)}")
        return cases


class CaseOut(ORM):
    id: str
    name: str
    input: str
    expected: str | None
    scorers: list[dict[str, Any]]
    tags: list[str]


class SuiteOut(ORM):
    id: str
    name: str
    description: str
    version: int
    created_at: datetime
    updated_at: datetime


class SuiteDetail(SuiteOut):
    cases: list[CaseOut]


# ---------------- runs ----------------
class TargetConfig(BaseModel):
    """The 'system under test': which model + prompt configuration."""

    provider: str
    model: str
    system_prompt: str | None = None
    max_tokens: int = Field(default=1024, ge=1, le=128_000)
    params: dict[str, Any] = Field(default_factory=dict)
    judge: dict[str, Any] | None = Field(
        default=None, description="{provider, model, params} used by llm_judge scorers"
    )

    @field_validator("provider")
    @classmethod
    def known_provider(cls, v: str) -> str:
        if v not in SUPPORTED_PROVIDERS:
            raise ValueError(f"unknown provider '{v}'. supported: {sorted(SUPPORTED_PROVIDERS)}")
        return v


class RunCreate(BaseModel):
    target: TargetConfig
    label: str | None = Field(default=None, max_length=200, description="e.g. git sha / PR number")


class RunOut(ORM):
    id: str
    suite_id: str
    suite_version: int
    status: str
    target: dict[str, Any]
    label: str | None
    total_cases: int
    passed_cases: int
    errored_cases: int
    pass_rate: float | None
    avg_score: float | None
    p50_latency_ms: float | None
    p95_latency_ms: float | None
    input_tokens: int
    output_tokens: int
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class CaseResultOut(ORM):
    case_id: str
    case_name: str
    output: str | None
    scores: list[dict[str, Any]]
    score: float
    passed: bool
    latency_ms: float
    input_tokens: int
    output_tokens: int
    attempts: int
    error: str | None


class UsageOut(BaseModel):
    plan: str
    period_start: datetime
    case_executions_used: int
    case_executions_limit: int
