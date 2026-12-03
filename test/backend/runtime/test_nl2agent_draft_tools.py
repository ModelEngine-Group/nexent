# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Cover Runtime ownership, confirmation guards and trusted Creator receipts."""

import json
from unittest.mock import AsyncMock

import pytest
from contracts.agentos import NL2AgentToolCall
from runtime.agentos import nl2agent_draft_tools as tools
from runtime.agentos import prepared_agent_creator

from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.nl2agent_tool_config import NL2AGENT_RECEIPT_KEY
from infrastructure.nl2agent_tool_scope import NL2AgentToolScope
from infrastructure.redis.nl2agent_state import ResourceStateError

ACTOR = ServicePrincipal("owner", "tenant")
RUN_ID = "a" * 32


@pytest.fixture
def draft_io(mocker):
    async def inline(_name, fn, *args):
        return fn(*args)

    mocker.patch.object(tools, "_draft_io", side_effect=inline)
    return mocker.patch.object(
        tools, "load_nl2agent_tool_grant",
        return_value=NL2AgentToolScope(7, "owner", "tenant", False, RUN_ID, "42"),
    )


@pytest.mark.asyncio
async def test_save_uses_grant_actor_and_emits_trusted_receipt(mocker, draft_io):
    store = mocker.patch.object(tools, "save_creator_draft_fields", return_value={
        "status": "success", "agent_id": 7, "created": False, "updated_fields": ["description"],
    })
    call = NL2AgentToolCall(
        run_id=RUN_ID, agent_id=7, tool="save_agent_draft_fields", arguments={"fields": {"description": " Updated "}},
    )

    result = await tools.execute_draft_tool(call, ACTOR)
    draft_io.assert_called_once_with(call, ACTOR)
    assert json.loads(result["content"][0]["text"])["updated_fields"] == ["description"]
    agent, fields, tenant, user = store.call_args.args
    assert (agent, tenant, user, fields.description) == (7, "tenant", "owner", "Updated")
    receipt = result["meta"][NL2AGENT_RECEIPT_KEY]
    assert (receipt["run_id"], receipt["conversation_id"]) == (RUN_ID, "42")
    assert receipt["payload"] == {"event": "agent_draft_fields_saved", "agent_id": 7, "updated_fields": ["description"]}


@pytest.mark.asyncio
async def test_completion_respects_pending_prompt_and_revoked_grant(mocker, draft_io):
    check = mocker.patch.object(tools, "validate_creator_draft_completion")
    prompt_guard = AsyncMock(side_effect=ResourceStateError("prompt_confirmation_required"))
    mocker.patch.object(tools, "require_no_pending", prompt_guard)
    call = NL2AgentToolCall(run_id=RUN_ID, agent_id=7, tool="validate_agent_generation_complete", arguments={})
    assert json.loads(await tools.execute_draft_tool(call, ACTOR))["code"] == "prompt_confirmation_required"
    check.assert_not_called()
    draft_io.return_value = None
    assert await tools.execute_draft_tool(call, ACTOR) is None
    assert prompt_guard.await_count == 1
    check.assert_not_called()


def test_bound_save_dispatches_locally_without_http(mocker):
    local = mocker.patch.object(prepared_agent_creator, "invoke_draft_tool", return_value="local")
    network = mocker.patch.object(prepared_agent_creator.httpx, "Client")
    assert prepared_agent_creator._invoke_tool(RUN_ID, ACTOR, "save_agent_draft_fields", 7, fields={"name": "draft"}) == "local"
    assert local.call_args.args[0].arguments == {"fields": {"name": "draft"}}
    network.assert_not_called()


@pytest.mark.asyncio
async def test_read_and_propose_use_the_same_authorized_creator_scope(mocker, draft_io):
    read_context = mocker.patch.object(tools, "read_generation_context", return_value={
        "status": "success", "type": "nl2agent_verified_state",
    })
    propose = mocker.patch.object(tools, "propose_creator_prompt", return_value={
        "subtype": "prompt_generation", "card_id": "card", "status": "pending",
    })
    context_call = NL2AgentToolCall(
        run_id=RUN_ID, agent_id=7, tool="read_generation_context", arguments={"goal": "complete"},
    )
    save_call = NL2AgentToolCall(
        run_id=RUN_ID, agent_id=7, tool="save_agent_draft_fields", arguments={"fields": {"prompt": " New prompt "}},
    )
    assert await tools.execute_draft_tool(context_call, ACTOR) == {
        "status": "success", "type": "nl2agent_verified_state",
    }
    receipt = (await tools.execute_draft_tool(save_call, ACTOR))["meta"][NL2AGENT_RECEIPT_KEY]
    scope = read_context.await_args.args[0]
    assert (scope.tenant_id, scope.user_id, scope.conversation_id) == ("tenant", "owner", "42")
    propose.assert_awaited_once_with(scope, " New prompt ")
    assert (receipt["run_id"], receipt["payload"]["card_id"]) == (RUN_ID, "card")


@pytest.mark.asyncio
async def test_local_configuration_preserves_grant_policy_and_saved_receipt(mocker, draft_io):
    save = mocker.patch.object(tools, "save_draft_configuration", return_value=["max_steps"])
    call = NL2AgentToolCall(
        run_id=RUN_ID, agent_id=7, tool="save_agent_configuration",
        arguments={"section": "advanced", "changes": {"max_steps": 20}},
    )
    assert tools.handles_draft_tool(call)
    result = await tools.execute_draft_tool(call, ACTOR)
    assert result["meta"][NL2AGENT_RECEIPT_KEY]["payload"]["updated_fields"] == ["max_steps"]
    save.assert_called_once_with(7, "tenant", "owner", "advanced", {"max_steps": 20})
    save.reset_mock()

    draft_io.return_value = NL2AgentToolScope(7, "owner", "tenant", True, RUN_ID, "42")
    call.arguments["changes"] = {"enable_protocol_repair_retry": True}
    result = await tools.execute_draft_tool(call, ACTOR)
    assert json.loads(result["content"][0]["text"])["code"] == "policy_clarification_required"
    assert result["meta"] is None
    save.assert_not_called()


@pytest.mark.asyncio
async def test_collaborator_patch_dispatches_to_local_relationship_transaction(mocker, draft_io):
    save = mocker.patch.object(tools, "save_draft_configuration", return_value=["related_agents"])
    patch = {"add": [{"agent_id": 8, "version_no": 0}]}
    call = NL2AgentToolCall(
        run_id=RUN_ID, agent_id=7, tool="save_agent_configuration",
        arguments={"section": "collaborators", "changes": patch},
    )
    assert tools.handles_draft_tool(call)
    result = await tools.execute_draft_tool(call, ACTOR)
    save.assert_called_once_with(7, "tenant", "owner", "collaborators", patch)
    assert result["meta"][NL2AGENT_RECEIPT_KEY]["payload"]["updated_fields"] == ["related_agents"]


@pytest.mark.asyncio
async def test_tag_configuration_reads_and_writes_in_the_authorized_scope(mocker, draft_io):
    read = mocker.patch.object(tools, "read_draft_configuration", return_value={"options": [], "assignments": []})
    save = mocker.patch.object(tools, "save_draft_configuration", return_value=["tags"])
    identity = {"run_id": RUN_ID, "agent_id": 7}
    lookup = NL2AgentToolCall(**identity, tool="read_agent_configuration", arguments={"section": "tags"})
    patch = {"add": [11], "remove": [10]}
    update = NL2AgentToolCall(
        **identity, tool="save_agent_configuration", arguments={"section": "tags", "changes": patch},
    )
    assert tools.handles_draft_tool(lookup) and tools.handles_draft_tool(update)
    result = await tools.execute_draft_tool(lookup, ACTOR)
    assert result["configuration"]["assignments"] == []
    read.assert_called_once_with(7, "tenant", "owner", "tags")
    receipt = (await tools.execute_draft_tool(update, ACTOR))["meta"][NL2AGENT_RECEIPT_KEY]
    assert receipt["payload"]["updated_fields"] == ["tags"]
    save.assert_called_once_with(7, "tenant", "owner", "tags", patch)
