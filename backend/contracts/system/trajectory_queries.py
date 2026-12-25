# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Typed trajectory reads. Bind handlers to a caller, never to caller-supplied identity fields."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, NotRequired, overload

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator
from typing_extensions import TypedDict

# isort: split
from contracts.system.trajectory import RecordsQuery, StepSearchQuery

DiagnosisSource = Literal["reply", "execution", "evaluation"]
DiagnosisResult = Literal["running", "findings", "no_findings", "failed", "insufficient_evidence"]


class DiagnosisHistoryQuery(BaseModel):
    """Personal report history. The authenticated service supplies both user and tenant."""

    model_config = ConfigDict(extra="forbid")
    offset: int = Field(0, ge=0)
    limit: int = Field(10, ge=1, le=50)
    since: AwareDatetime | None = None
    until: AwareDatetime | None = None
    agent: str = Field("", max_length=100)
    keyword: str = Field("", max_length=200)
    source: DiagnosisSource | None = None
    result: DiagnosisResult | None = None

    @field_validator("agent", "keyword")
    @classmethod
    def trim_search(cls, value: str) -> str:
        return value.strip()


class RecordsPage(TypedDict):
    items: list[dict]
    total: int
    page: int
    page_size: int
    as_of: str
    summary: dict
    matched_reply_count: NotRequired[int]
    independent_execution_count: NotRequired[int]
    agent_version_options: NotRequired[list[int]]


class FacetPage(TypedDict):
    items: list[dict]
    next_cursor: str | None


class StepPage(TypedDict):
    items: list[dict]
    snapshot_id: str
    next_cursor: str | None
    execution_count: int
    step_count: int
    dispatch_count: int
    reply_count: int
    unlinked_execution_count: int
    coverage: Literal["complete", "partial"]


class DiagnosisPage(TypedDict):
    items: list[dict]
    total: int


TrajectoryRequest = RecordsQuery | StepSearchQuery | DiagnosisHistoryQuery
TrajectoryPage = RecordsPage | FacetPage | StepPage | DiagnosisPage


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class TrajectoryQueries:
    """Use the same read interface for a service's own handlers and an authenticated gateway client."""

    records: Callable[[RecordsQuery], RecordsPage | FacetPage] | None = None
    steps: Callable[[StepSearchQuery], StepPage] | None = None
    diagnoses: Callable[[DiagnosisHistoryQuery], DiagnosisPage] | None = None

    @overload
    def query(self, request: RecordsQuery) -> RecordsPage | FacetPage: ...

    @overload
    def query(self, request: StepSearchQuery) -> StepPage: ...

    @overload
    def query(self, request: DiagnosisHistoryQuery) -> DiagnosisPage: ...

    def query(self, request: TrajectoryRequest) -> TrajectoryPage:
        if isinstance(request, RecordsQuery):
            if self.records is not None:
                return self.records(request)
        elif isinstance(request, StepSearchQuery):
            if self.steps is not None:
                return self.steps(request)
        elif isinstance(request, DiagnosisHistoryQuery):
            if self.diagnoses is not None:
                return self.diagnoses(request)
        else:
            raise TypeError("Unsupported trajectory query type")
        raise LookupError(f"No handler bound for {type(request).__name__}")
