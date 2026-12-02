# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Signed authorization and state transitions for Runtime automation ingress."""

from pydantic import JsonValue

from contracts.agentos import AgentStop, RunSpecModel


class AutomationRunCancellation(RunSpecModel):
    run_id: int


class AutomationCancellationResult(RunSpecModel):
    run: dict[str, JsonValue]
    stop: AgentStop | None = None
