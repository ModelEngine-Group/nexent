# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Vendor-neutral port for a rebuildable search index, never a source of authorization."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable


class IndexUnavailable(RuntimeError):
    """The index cannot guarantee a complete answer or a durable, searchable write."""


@dataclass(frozen=True, slots=True)
class IndexSettings:
    url: str | None = field(default=None, repr=False)
    api_key: str | None = field(default=None, repr=False)
    index_name: str = "nexent-trajectory-steps-v1"


@dataclass(frozen=True, slots=True)
class StepKey:
    tenant_id: str
    trajectory_id: str
    revision: str


@dataclass(frozen=True, slots=True)
class StepDocument:
    """All fields an external provider may receive. Never pass raw spans or ORM instances."""

    step_id: str
    agent_id: int
    agent_version_no: int | None
    tool_name: str
    started_at: datetime
    dispatched: bool
    step_status: str
    recovered: bool
    same_target: bool | None
    parameters_changed: bool | None
    result_changed: bool | None


@dataclass(frozen=True, slots=True)
class StepFilter:
    agent_id: int
    agent_version_no: int | None
    tool_name: str
    started_from: datetime
    started_to: datetime
    behavior: Literal["all", "rejected", "failed", "recovered", "repeated"]


@runtime_checkable
class StepIndex(Protocol):
    """Implementations are shared across threads and must bound all network operations."""

    def generation(self, *, create: bool = False) -> str:
        """Return a unique physical index identity. Provision only if the writer passes create=True."""
        ...

    def upsert(self, key: StepKey, documents: Sequence[StepDocument]) -> None:
        """Idempotently store immutable steps. Return only after every item is searchable."""
        ...

    def search(self, tenant_id: str, filters: StepFilter, *, limit: int) -> list[str]:
        """Return all distinct matching execution UUIDs, or raise IndexUnavailable on overflow or gaps."""
        ...

    def delete(self, key: StepKey) -> None:
        """Idempotently remove exactly one tenant's execution revision."""
        ...

    def close(self) -> None:
        """Release resources after the last reader and worker have stopped."""
        ...
