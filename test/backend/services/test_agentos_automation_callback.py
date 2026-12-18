# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from infrastructure.rdb import conversation_admission_state
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agentos.protocol import AgentOperation, AgentRunLookup, AgentRunReference, ManagementOperation, ToolBinding
from nexent.core.agents.orchestration.builtin_tools import AUTOMATION_PROPOSAL_TOOL
from agentos.identity import AgentOSIdentityError, ServicePrincipal
from permission.identity.agentos import sign_call, verify_call
from management.services.automation import agentos_callback
from runtime.agentos.prepared import automation as prepared_automation
from runtime.agentos.prepared.automation import materialize_automation_tool


ACTOR = ServicePrincipal("actor", "tenant")
REFERENCE = AgentRunReference(conversation_id=42, run_id="a" * 32)


def test_reverse_agentos_token_is_distinct_and_body_bound(monkeypatch):
    from contracts.constants import environment

    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-agentos-secret-for-callback")
    body = REFERENCE.model_dump_json().encode()
    operation = ManagementOperation.AUTOMATION_PROPOSAL
    reverse = sign_call(operation, body, ACTOR)
    assert verify_call(reverse, operation, body) == ACTOR
    forward = sign_call(AgentOperation.RUN, body, ACTOR)
    with pytest.raises(AgentOSIdentityError):
        verify_call(forward, operation, body)
    with pytest.raises(AgentOSIdentityError):
        verify_call(reverse, AgentOperation.RUN, body)
    with pytest.raises(AgentOSIdentityError):
        verify_call(reverse, operation, body + b" ")


@pytest.mark.asyncio
@pytest.mark.parametrize("chat_confirmation", [False, True])
async def test_callback_confirms_owned_turn_and_uses_its_stored_message(mocker, chat_confirmation):
    turn = SimpleNamespace(assistant_message_id=None)
    context = agentos_callback.AutomationToolRuntimeContext(
        tenant_id="tenant", user_id="actor", conversation_id=42, agent_id=7, user_message="saved input",
        source_message_id=91, confirm_from_chat=chat_confirmation,
    )

    async def inline(_name, fn, *args, lane, owner):
        return fn(*args)

    mocker.patch.object(agentos_callback, "run_blocking", side_effect=inline)
    mocker.patch.object(conversation_admission_state, "automation_turn", return_value=turn)
    confirm = mocker.patch.object(agentos_callback.store, "confirm_turn", return_value=turn)
    mocker.patch.object(agentos_callback, "_read_context", return_value=context)
    runtime = SimpleNamespace(inspect_run=AsyncMock(return_value=SimpleNamespace(
        **REFERENCE.model_dump(), status="running", cancellation_requested=False,
    )))
    mocker.patch.object(agentos_callback, "_agentos_client", return_value=runtime)
    create = mocker.patch.object(agentos_callback.agent_loop_automation_tool_adapter, "create_proposal",
                                 return_value={"status": "proposal_ready"})
    confirm_chat = mocker.patch.object(agentos_callback, "confirm_from_chat", return_value={"status": "task_confirmed"})

    result = await agentos_callback.create_automation_proposal(REFERENCE, ACTOR)
    runtime.inspect_run.assert_awaited_once_with(AgentRunLookup(**REFERENCE.model_dump()), "actor", "tenant")
    confirm.assert_called_once_with(turn)
    if chat_confirmation:
        assert result == {"status": "task_confirmed"}
        confirm_chat.assert_awaited_once_with(context)
        create.assert_not_awaited()
    else:
        assert result == {"status": "proposal_ready"}
        create.assert_awaited_once_with(context, "")
        confirm_chat.assert_not_awaited()


def test_callback_uses_the_admitted_turns_message_boundary_for_confirmation(mocker):
    turn = SimpleNamespace(reference=REFERENCE, message_index=9, tenant_id="tenant", user_id="actor")
    mocker.patch.object(conversation_admission_state, "automation_source", return_value={
        "agent_id": 7, "user_message": "好", "source_message_id": 91, "confirm_from_chat": True,
        "confirmation_action": "confirm", "confirmation_proposal_id": 17,
    })
    context = agentos_callback._read_context(turn)
    assert context.confirmation_before_index == 8
    assert context.confirmation_proposal_id == 17
    assert context.user_message == "好"


@pytest.mark.asyncio
async def test_unbound_callback_never_reaches_runtime_or_creates_a_proposal(mocker):
    mocker.patch.object(agentos_callback, "run_blocking", return_value=None)
    client = mocker.patch.object(agentos_callback, "_agentos_client")
    create = mocker.patch.object(agentos_callback.agent_loop_automation_tool_adapter, "create_proposal")
    assert await agentos_callback.create_automation_proposal(REFERENCE, ACTOR) is None
    client.assert_not_called()
    create.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "cancellation_requested"), [("completed", False), ("running", True)])
async def test_finished_or_cancelled_run_cannot_create_a_proposal(mocker, status, cancellation_requested):
    mocker.patch.object(agentos_callback, "run_blocking", return_value=SimpleNamespace(assistant_message_id=61))
    runtime = SimpleNamespace(inspect_run=AsyncMock(return_value=SimpleNamespace(
        **REFERENCE.model_dump(), status=status, cancellation_requested=cancellation_requested,
    )))
    mocker.patch.object(agentos_callback, "_agentos_client", return_value=runtime)
    create = mocker.patch.object(agentos_callback.agent_loop_automation_tool_adapter, "create_proposal")
    assert await agentos_callback.create_automation_proposal(REFERENCE, ACTOR) is None
    create.assert_not_awaited()


@pytest.mark.asyncio
async def test_dedicated_proposal_request_runs_the_local_workflow(monkeypatch):
    result = {"status": "proposal_ready", "proposal": {"proposal_id": 1}}
    execute = AsyncMock(return_value=result)
    monkeypatch.setattr(prepared_automation, "execute_automation_proposal", execute)

    assert await prepared_automation.request_automation_proposal(REFERENCE, ACTOR) == result
    execute.assert_awaited_once_with(
        REFERENCE, ACTOR, resolve_capabilities=prepared_automation.resolve_agent_capabilities,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("result", "failure", "message"), [
    (None, None, "unavailable"),
    (None, TimeoutError("lookup timed out"), "unavailable"),
    ([], None, "invalid result"),
    ({"status": 1}, None, "invalid result"),
])
async def test_dedicated_proposal_request_rejects_unavailable_or_invalid_local_results(
    monkeypatch, result, failure, message,
):
    execute = AsyncMock(return_value=result, side_effect=failure)
    monkeypatch.setattr(prepared_automation, "execute_automation_proposal", execute)

    with pytest.raises(RuntimeError, match=message) as exc:
        await prepared_automation.request_automation_proposal(REFERENCE, ACTOR)
    assert exc.value.__cause__ is failure


def test_runtime_bound_tool_uses_the_owned_turn_instead_of_model_text(monkeypatch):
    result = {"status": "proposal_ready", "proposal": {"proposal_id": 1, "task_id": None}}
    request = AsyncMock(return_value=result)
    monkeypatch.setattr(prepared_automation, "request_automation_proposal", request)
    binding = ToolBinding(tool_id=AUTOMATION_PROPOSAL_TOOL, version="1")
    tool = materialize_automation_tool(SimpleNamespace(tools=[binding]), ACTOR, REFERENCE)[AUTOMATION_PROPOSAL_TOOL]

    assert tool.metadata["create_proposal"]("Use a different conversation") == result
    request.assert_awaited_once_with(REFERENCE, ACTOR)


@pytest.mark.asyncio
async def test_runtime_bound_tool_can_run_inside_an_sdk_event_loop(monkeypatch):
    from nexent.core.concurrency import LanePolicy, ThreadManager

    lane = "automation-proposal"
    manager = ThreadManager(service_name="test-proposal", lane_policies={lane: LanePolicy(name=lane, max_workers=1, max_queue_size=0)})
    manager.start()
    monkeypatch.setattr(prepared_automation, "runtime_thread_manager", manager)
    request = AsyncMock(return_value={"status": "proposal_ready"})
    monkeypatch.setattr(prepared_automation, "request_automation_proposal", request)
    binding = ToolBinding(tool_id=AUTOMATION_PROPOSAL_TOOL, version="1")
    try:
        tool = materialize_automation_tool(SimpleNamespace(tools=[binding]), ACTOR, REFERENCE)[AUTOMATION_PROPOSAL_TOOL]
        assert tool.metadata["create_proposal"]("ignored") == {"status": "proposal_ready"}
        request.assert_awaited_once_with(REFERENCE, ACTOR)
    finally:
        await manager.shutdown(timeout=2)


@pytest.mark.parametrize("change", [{"version": "2"}, {"parameters": {"query": "untrusted"}}, {"credential_ref": "key"}])
def test_runtime_rejects_unapproved_tool_parameters(change):
    binding = ToolBinding.model_validate({"tool_id": AUTOMATION_PROPOSAL_TOOL, "version": "1"} | change)
    with pytest.raises(ValueError, match="Unsupported"):
        materialize_automation_tool(SimpleNamespace(tools=[binding]), ACTOR, REFERENCE)


def test_runtime_rejects_proposal_tool_outside_the_public_root():
    binding = ToolBinding(tool_id=AUTOMATION_PROPOSAL_TOOL, version="1")
    with pytest.raises(ValueError, match="Unsupported"):
        materialize_automation_tool(SimpleNamespace(tools=[binding]), ACTOR, None)
