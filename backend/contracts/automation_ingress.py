# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Signed authorization and state transitions for Runtime automation ingress."""

from typing import Literal

from pydantic import JsonValue, PositiveInt

from contracts.agentos import AgentRunReference, AgentStop, PreparedAgentRun, RunSpecModel


class AutomationRunCancellation(RunSpecModel):
    run_id: int


class AutomationCancellationResult(RunSpecModel):
    run: dict[str, JsonValue]
    stop: AgentStop | None = None


class AutomationManualPreparation(RunSpecModel):
    task_id: int
    run_id: PositiveInt | None = None


class AutomationManualAdmission(RunSpecModel):
    run: dict[str, JsonValue]
    snapshot: PreparedAgentRun | None = None
    remaining_seconds: float = 0.0


class AutomationManualCompletion(RunSpecModel):
    run_id: int
    reference: AgentRunReference
    outcome: Literal["project", "skipped", "rejected", "timeout"]
