# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorize automation proposals against the running local Agent execution."""

from fastapi import HTTPException

from agentos.protocol import AgentRunLookup, AgentRunReference
from contracts.errors.exceptions import AppException
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.automation_proposal_tool import AutomationToolRuntimeContext, read_proposal_context
from infrastructure.rdb import conversation_admission_state as store
from infrastructure.rdb.agent_admission import AdmissionScopeError
from nexent.core.concurrency import run_blocking
from runtime.agentos.lifecycle.commands import inspect_run


async def _read(name, function, *args):
    return await run_blocking(name, function, *args, lane="control-io", owner="runtime")


async def load_automation_context(
    reference: AgentRunReference, actor: ServicePrincipal,
) -> AutomationToolRuntimeContext | None:
    turn = await _read("agentos-automation-turn", store.automation_turn, reference, actor.user_id, actor.tenant_id)
    if turn is None:
        return None
    try:
        state = await inspect_run(AgentRunLookup(**reference.model_dump()), actor)
    except HTTPException as exc:
        if exc.status_code == 404:
            return None
        raise
    if (state.run_id != reference.run_id or state.conversation_id != reference.conversation_id
            or state.status != "running" or state.cancellation_requested):
        return None
    if turn.assistant_message_id is None:
        try:
            turn = await _read(
                "agentos-automation-confirm", store.confirm_admitted_turn, reference, actor.user_id, actor.tenant_id,
            )
        except (AdmissionScopeError, AppException, store.PreparedTurnConflict):
            return None
        if turn is None:
            return None
    return await _read("agentos-automation-source", read_proposal_context, turn, store.automation_source)
