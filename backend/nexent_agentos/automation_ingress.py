# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Signed authorization and state transitions for Runtime automation ingress."""

from typing import Literal

from nexent_agentos.protocol import (
    AgentRunReference,
    AgentStop,
    PreparedAgentRun,
    RunSpecModel,
)
from pydantic import Field, JsonValue, PositiveInt, model_validator


class AutomationRunCancellation(RunSpecModel):
    run_id: int


class AutomationCancellationResult(RunSpecModel):
    run: dict[str, JsonValue]
    stop: AgentStop | None = None


class AutomationPreparedSource(RunSpecModel):
    model_id: PositiveInt
    message_id: PositiveInt
    task_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class AutomationManualPreparation(RunSpecModel):
    task_id: int
    run_id: PositiveInt | None = None
    source: AutomationPreparedSource | None = None

    @model_validator(mode="after")
    def require_source_run(self):
        if self.source is not None and self.run_id is None:
            raise ValueError("An admitted run is required for a prepared source")
        return self


class AutomationManualAdmission(RunSpecModel):
    run: dict[str, JsonValue]
    snapshot: PreparedAgentRun | None = None
    remaining_seconds: float = 0.0


class AutomationManualCompletion(RunSpecModel):
    run_id: int
    reference: AgentRunReference
    outcome: Literal["project", "skipped", "rejected", "timeout"]
