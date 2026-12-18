# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bind the scheduled-task tool to the local workflow for its admitted run."""

import asyncio

from agentos.protocol import AgentRunReference
from nexent.core.concurrency import ManagedTaskSpec
from runtime.agentos.automation.capabilities import resolve_agent_capabilities
from runtime.agentos.automation.proposals import execute_automation_proposal
from runtime.execution.threads import runtime_thread_manager

from nexent.core.agents.orchestration.builtin_tools import (
    AUTOMATION_PROPOSAL_TOOL,
    build_automation_proposal_tool,
)
from infrastructure.agentos_identity import ServicePrincipal

_TIMEOUT_SECONDS = 190


async def request_automation_proposal(reference: AgentRunReference, actor: ServicePrincipal) -> dict:
    try:
        result = await asyncio.wait_for(
            execute_automation_proposal(reference, actor, resolve_capabilities=resolve_agent_capabilities),
            timeout=_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        raise RuntimeError("Scheduled-task proposal service is unavailable") from exc
    if result is None:
        raise RuntimeError("Scheduled-task proposal service is unavailable")
    if not isinstance(result, dict) or not isinstance(result.get("status"), str):
        raise RuntimeError("Scheduled-task proposal service returned an invalid result")  # noqa: TRY004
    return result


def _run_proposal_tool(reference: AgentRunReference, actor: ServicePrincipal) -> dict:
    def run():
        return asyncio.run(request_automation_proposal(reference, actor))

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return run()
    # Some SDK hosts call synchronous tools on an active event loop.
    # A separate lane keeps the model and database workers available.
    return runtime_thread_manager.run_sync(
        "automation-proposal", ManagedTaskSpec(task_name="automation-proposal-tool", owner="runtime"),
        run, timeout=_TIMEOUT_SECONDS + 1,
    )


def materialize_automation_tool(resource, actor: ServicePrincipal, reference: AgentRunReference | None):
    bindings = [binding for binding in resource.tools if binding.tool_id == AUTOMATION_PROPOSAL_TOOL]
    if not bindings:
        return {}
    if (reference is None or len(bindings) != 1 or bindings[0].version != "1"
            or bindings[0].parameters or bindings[0].credential_ref is not None):
        raise ValueError("Unsupported prepared automation proposal binding")

    def create_proposal(_model_text):
        return _run_proposal_tool(reference, actor)

    return {AUTOMATION_PROPOSAL_TOOL: build_automation_proposal_tool(create_proposal)}
