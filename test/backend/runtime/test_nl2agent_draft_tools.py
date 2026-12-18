# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Cover Runtime ownership, confirmation guards and trusted Creator receipts."""

import json
from types import SimpleNamespace
from management.services.agent.creator import draft_commands as commands
from unittest.mock import AsyncMock

import pytest
from agentos.protocol import NL2AgentToolCall
from contracts.errors.exceptions import AgentDraftEditError
from contracts.nl2agent.resources import MAX_REQUIREMENTS
from runtime.agentos.nl2agent import draft_tools as tools
from runtime.agentos.prepared import agent_creator as prepared_agent_creator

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
    grant = mocker.patch.object(
        tools, "load_nl2agent_tool_grant",
        return_value=NL2AgentToolScope(7, "owner", "tenant", False, RUN_ID, "42"),
    )
    mocker.patch.object(commands, "_draft_io", side_effect=inline)
    mocker.patch.object(commands, "load_nl2agent_tool_grant", grant)

    async def forward(payload, user_id, tenant_id):
        return await commands.execute_draft_command(payload, ServicePrincipal(user_id, tenant_id))

    mocker.patch.object(tools, "management_client", return_value=SimpleNamespace(creator_draft_command=forward))
    return grant


@pytest.mark.asyncio
async def test_save_uses_grant_actor_and_emits_trusted_receipt(mocker, draft_io):
    store = mocker.patch.object(commands, "save_creator_draft_fields", return_value={
        "status": "success", "agent_id": 7, "created": False, "updated_fields": ["description"],
    })
    call = NL2AgentToolCall(
        run_id=RUN_ID, agent_id=7, tool="save_agent_draft_fields", arguments={"fields": {"description": " Updated "}},
    )

    result = await tools.execute_draft_tool(call, ACTOR)
    draft_io.assert_called_once()
    assert draft_io.call_args.args[0].model_dump() == call.model_dump()
    assert draft_io.call_args.args[1] == ACTOR
    assert json.loads(result["content"][0]["text"])["updated_fields"] == ["description"]
    agent, fields, tenant, user = store.call_args.args
    assert (agent, tenant, user, fields.description) == (7, "tenant", "owner", "Updated")
    receipt = result["meta"][NL2AGENT_RECEIPT_KEY]
    assert (receipt["run_id"], receipt["conversation_id"]) == (RUN_ID, "42")
    assert receipt["payload"] == {"event": "agent_draft_fields_saved", "agent_id": 7, "updated_fields": ["description"]}


@pytest.mark.asyncio
async def test_completion_respects_pending_prompt_and_revoked_grant(mocker, draft_io):
    check = mocker.patch.object(commands, "validate_creator_draft_completion")
    prompt_guard = AsyncMock(side_effect=ResourceStateError("prompt_confirmation_required"))
    mocker.patch.object(commands, "require_no_pending", prompt_guard)
    call = NL2AgentToolCall(run_id=RUN_ID, agent_id=7, tool="validate_agent_generation_complete", arguments={})
    assert json.loads(await tools.execute_draft_tool(call, ACTOR))["code"] == "prompt_confirmation_required"
    check.assert_not_called()
    draft_io.return_value = None
    assert await tools.execute_draft_tool(call, ACTOR) is None
    assert prompt_guard.await_count == 1
    check.assert_not_called()


def test_bound_save_dispatches_to_owner(mocker):
    local = mocker.patch.object(prepared_agent_creator, "invoke_draft_tool", return_value="local")
    assert prepared_agent_creator._invoke_tool(RUN_ID, ACTOR, "save_agent_draft_fields", 7, fields={"name": "draft"}) == "local"
    assert local.call_args.args[0].arguments == {"fields": {"name": "draft"}}


@pytest.mark.asyncio
async def test_clarification_card_uses_local_draft_permission_and_scoped_receipt(mocker, draft_io):
    authorize = mocker.patch.object(tools, "authorize_creator_draft")
    arguments = {
        "subtype": "requirement_clarification",
        "questions": [{"question_id": "scope", "question_type": "text", "title": "What should it cover?"}],
    }
    call = NL2AgentToolCall(run_id=RUN_ID, agent_id=7, tool="wrapper", arguments=arguments)
    assert tools.handles_draft_tool(call)

    result = await tools.execute_draft_tool(call, ACTOR)
    authorize.assert_called_once_with(7, "tenant", "owner")
    receipt = result["meta"][NL2AGENT_RECEIPT_KEY]
    assert (receipt["run_id"], receipt["conversation_id"]) == (RUN_ID, "42")
    assert receipt["payload"]["agent_id"] == 7
    assert receipt["payload"]["questions"][0]["allow_other"] is False

    authorize.side_effect = AgentDraftEditError("agent_read_only")
    assert json.loads(await tools.execute_draft_tool(call, ACTOR))["code"] == "agent_read_only"


def test_clarification_wrapper_routes_locally_without_http(mocker):
    local = mocker.patch.object(prepared_agent_creator, "invoke_draft_tool", return_value="local")
    result = prepared_agent_creator._invoke_tool(
        RUN_ID, ACTOR, "wrapper", 7, subtype="requirement_clarification", questions=[],
    )
    assert result == "local"
    assert local.call_args.args[0].arguments["subtype"] == "requirement_clarification"


@pytest.mark.asyncio
async def test_clarification_wrapper_normalizes_model_choice_labels(mocker, draft_io):
    mocker.patch.object(tools, "authorize_creator_draft")
    question = {
        "question_id": "format", "question_type": "single_choice", "title": "Output format",
        "options": ["Outline", {"option_id": "option-1", "label": "Table"}, "Summary"],
    }
    call = NL2AgentToolCall(run_id=RUN_ID, agent_id=7, tool="wrapper", arguments={
        "subtype": "requirement_clarification", "questions": [question],
    })

    result = await tools.execute_draft_tool(call, ACTOR)
    receipt = result["meta"][NL2AGENT_RECEIPT_KEY]
    assert receipt["payload"]["questions"][0]["options"] == [
        {"option_id": "option-2", "label": "Outline"},
        {"option_id": "option-1", "label": "Table"},
        {"option_id": "option-3", "label": "Summary"},
    ]
    assert question["options"][0] == "Outline"

    call.arguments["questions"][0]["options"] = [10]
    failure = await tools.execute_draft_tool(call, ACTOR)
    assert json.loads(failure) == {"status": "error", "code": "invalid_clarification_questions", "retryable": False}


@pytest.mark.parametrize(("tool", "arguments"), [
    ("discover_requirements", {"requirements": []}),
    ("verify_requirements", {"verification_batch_id": "verification", "checks": []}),
    ("show_resource_card", {}),
    ("search_uninstalled_resources", {"requirements": [{"requirement_id": "r1", "query": "release notes"}]}),
    ("recommend_resources", {"candidates": [{"source": "NEXENT_OFFICIAL_SKILL"}], "recommended_refs": []}),
    ("wrapper", {"subtype": "suggested_resource_installation"}),
    ("recommend_resources", {"candidates": [{"source": "LOCAL_TOOL"}], "recommended_refs": []}),
    ("wrapper", {"subtype": "installed_resource_binding"}),
])
def test_resource_tools_dispatch_locally_without_http(mocker, tool, arguments):
    local = mocker.patch.object(prepared_agent_creator, "invoke_draft_tool", return_value="local")
    assert prepared_agent_creator._invoke_tool(RUN_ID, ACTOR, tool, 7, **arguments) == "local"
    assert local.call_args.args[0].arguments == arguments


def test_oversized_creator_call_is_rejected_before_runtime_dispatch(mocker):
    local = mocker.patch.object(prepared_agent_creator, "invoke_draft_tool")
    with pytest.raises(ValueError, match="too large"):
        prepared_agent_creator._invoke_tool(
            RUN_ID, ACTOR, "discover_requirements", 7, requirements=[
                {"query": "x" * prepared_agent_creator.MAX_REQUEST_BYTES},
            ],
        )
    local.assert_not_called()


@pytest.mark.asyncio
async def test_unknown_configuration_section_is_rejected_locally(mocker, draft_io):
    read = mocker.patch.object(commands, "read_draft_configuration")
    save = mocker.patch.object(commands, "save_draft_configuration")
    identity = {"run_id": RUN_ID, "agent_id": 7}
    lookup = NL2AgentToolCall(**identity, tool="read_agent_configuration", arguments={"section": "unknown"})
    saving = NL2AgentToolCall(**identity, tool="save_agent_configuration",
                              arguments={"section": "unknown", "changes": {}})
    assert (await tools.execute_draft_tool(lookup, ACTOR))["code"] == "invalid_configuration"
    saved = await tools.execute_draft_tool(saving, ACTOR)
    assert json.loads(saved["content"][0]["text"])["code"] == "invalid_configuration"
    read.assert_not_called()
    save.assert_not_called()


@pytest.mark.asyncio
async def test_installed_knowledge_recommendation_preserves_binding_and_revalidates_card(mocker, draft_io):
    authorize = mocker.patch.object(tools, "authorize_creator_draft")
    read = mocker.patch.object(tools, "read_creator_binding_records", return_value={
        "draft": {"description": "Expense policy"},
        "tools": [{"tool_id": 7, "params": {"index_names": ["bound"], "top_k": 8}}],
    })
    catalog = mocker.patch.object(tools, "project_creator_catalog", return_value=[{
        "candidate_ref": "tool:7", "resource_type": "tool", "source": "LOCAL_TOOL",
        "name": "knowledge_base_search", "description": "Knowledge search",
        "config": [{"name": "top_k", "type": "number", "value": 3}],
    }])
    knowledge = mocker.patch.object(tools, "load_visible_knowledge", return_value=[
        {"id": "11", "binding_value": "bound", "name": "Travel expense policy", "embedding_model_id": 5},
        {"id": "12", "binding_value": "matching", "name": "Expense policy", "embedding_model_id": 5},
        {"id": "13", "binding_value": "wrong_model", "name": "Expense policy", "embedding_model_id": 6},
    ])
    candidate = {
        "candidate_ref": "tool:7", "resource_type": "tool", "source": "LOCAL_TOOL",
        "name": "untrusted", "requirement_ids": ["r1"], "score": 0.9,
    }
    identity = {"run_id": RUN_ID, "agent_id": 7}
    result = await tools.execute_draft_tool(NL2AgentToolCall(
        **identity, tool="recommend_resources", arguments={"candidates": [candidate], "recommended_refs": ["tool:7"]},
    ), ACTOR)
    read.assert_called_once_with(7, "tenant", "owner", include_unbound=True)
    knowledge.assert_called_once_with("knowledge_base_search", "owner", "tenant")
    resource = result["resources"][0]
    assert resource["candidate"]["name"] == "knowledge_base_search"
    assert resource["knowledge_bound_values"] == ["bound"]
    assert [item["binding_value"] for item in resource["knowledge_recommendations"]] == ["matching"]
    assert {item["name"]: item["value"] for item in resource["config"]} == {
        "index_names": ["bound", "matching"], "top_k": 8,
    }

    catalog.return_value = []
    with pytest.raises(tools.Nl2AgentResourceError, match="resource_not_visible"):
        await tools.execute_draft_tool(NL2AgentToolCall(
            **identity, tool="wrapper", arguments={"subtype": "installed_resource_binding", "resource_result": result},
        ), ACTOR)
    authorize.assert_called_once_with(7, "tenant", "owner")
    assert read.call_count == 2


@pytest.mark.asyncio
async def test_installable_recommendation_rejects_mixed_sources_before_reading(mocker, draft_io):
    catalog = mocker.patch.object(tools, "load_installable_catalog")
    call = NL2AgentToolCall(run_id=RUN_ID, agent_id=7, tool="recommend_resources", arguments={
        "candidates": [
            {"candidate_ref": "nexent_official_skill:official", "resource_type": "skill",
             "source": "NEXENT_OFFICIAL_SKILL", "name": "official", "requirement_ids": ["r1"], "score": 1},
            {"candidate_ref": "tool:1", "resource_type": "tool", "source": "LOCAL_TOOL",
             "name": "installed", "requirement_ids": ["r1"], "score": 1},
        ],
        "recommended_refs": [],
    })
    result = await tools.execute_draft_tool(call, ACTOR)
    assert result["code"] == "invalid_candidates"
    catalog.assert_not_called()


@pytest.mark.asyncio
async def test_read_and_propose_use_the_same_authorized_creator_scope(mocker, draft_io):
    read_context = mocker.patch.object(tools, "read_generation_context", return_value={
        "status": "success", "type": "nl2agent_verified_state",
    })
    propose = mocker.patch.object(commands, "propose_creator_prompt", return_value={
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
async def test_owned_configuration_preserves_grant_policy_and_saved_receipt(mocker, draft_io):
    save = mocker.patch.object(commands, "save_draft_configuration", return_value=["max_steps"])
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
    save = mocker.patch.object(commands, "save_draft_configuration", return_value=["related_agents"])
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
    read = mocker.patch.object(commands, "read_draft_configuration", return_value={"options": [], "assignments": []})
    save = mocker.patch.object(commands, "save_draft_configuration", return_value=["tags"])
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


def test_installed_search_dispatches_locally_without_http(mocker):
    local = mocker.patch.object(prepared_agent_creator, "invoke_draft_tool", return_value={"status": "success"})
    requirements = [{"requirement_id": "weather", "query": "weather forecast"}]
    assert prepared_agent_creator._invoke_tool(
        RUN_ID, ACTOR, "search_installed_resources", 7, requirements=requirements,
    ) == {"status": "success"}
    assert local.call_args.args[0].arguments == {"requirements": requirements}


@pytest.mark.asyncio
async def test_installed_search_ranks_only_the_authorized_catalog(mocker, draft_io):
    records = {
        "tool_catalog": [
            {"name": "weather_forecast", "source": "mcp", "tool_id": 12,
             "usage": "tenant_weather", "description": "Weather forecast", "is_available": True},
            {"name": "weather_forecast", "source": "mcp", "tool_id": 13,
             "usage": "private_weather", "description": "Weather forecast", "is_available": True},
        ],
        "skill_catalog": [], "policy": None, "mcp_names": {"tenant_weather"},
    }
    read = mocker.patch.object(tools, "read_creator_catalog_records", return_value=records)
    call = NL2AgentToolCall(run_id=RUN_ID, agent_id=7, tool="search_installed_resources", arguments={
        "requirements": [{"requirement_id": "weather", "query": "weather forecast"}],
    })
    result = await tools.execute_draft_tool(call, ACTOR)

    assert result["status"] == "success"
    assert result["uncovered_requirement_ids"] == []
    assert [(item["candidate_ref"], item["requirement_ids"]) for item in result["candidates"]] == [
        ("tool:12", ["weather"]),
    ]
    read.assert_called_once_with(7, "tenant", "owner")
    draft_io.assert_called_once()
    assert draft_io.call_args.args[0].model_dump() == call.model_dump()
    assert draft_io.call_args.args[1] == ACTOR


@pytest.mark.asyncio
@pytest.mark.parametrize("requirements,code", [
    ([], "invalid_requirements"),
    ([{"requirement_id": "r", "query": "weather"}] * 2, "invalid_requirements"),
    ([{"requirement_id": "r", "query": "weather"}] * (MAX_REQUIREMENTS + 1), "requirements_limit_exceeded"),
])
async def test_invalid_installed_search_does_not_read_the_database(mocker, draft_io, requirements, code):
    read = mocker.patch.object(tools, "read_creator_catalog_records")
    call = NL2AgentToolCall(
        run_id=RUN_ID, agent_id=7, tool="search_installed_resources", arguments={"requirements": requirements},
    )
    result = await tools.execute_draft_tool(call, ACTOR)

    assert result == {
        "status": "error", "code": code, "retryable": False,
        "candidates": [], "resources": [], "uncovered_requirement_ids": [],
        **({"max_requirements": MAX_REQUIREMENTS} if code == "requirements_limit_exceeded" else {}),
    }
    read.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure,code,retryable", [
    (AgentDraftEditError("agent_read_only"), "agent_read_only", False),
    (PermissionError(), "unauthorized", False),
    (RuntimeError("storage unavailable"), "resource_search_failed", True),
])
async def test_installed_search_preserves_error_contract(mocker, draft_io, failure, code, retryable):
    read = mocker.patch.object(tools, "read_creator_catalog_records", side_effect=failure)
    call = NL2AgentToolCall(run_id=RUN_ID, agent_id=7, tool="search_installed_resources", arguments={
        "requirements": [{"requirement_id": "r", "query": "weather"}],
    })
    result = await tools.execute_draft_tool(call, ACTOR)

    assert result == {"status": "error", "code": code, "retryable": retryable,
                      "candidates": [], "resources": [], "uncovered_requirement_ids": []}
    read.reset_mock()
    draft_io.return_value = None
    assert await tools.execute_draft_tool(call, ACTOR) is None
    read.assert_not_called()
