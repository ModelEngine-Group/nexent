# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Creator tools enforce the run grant before disclosing resource information."""

import json
from types import SimpleNamespace

import pytest

from runtime.agentos.nl2agent import draft_tools as draft, resource_tools as tools


SCOPE = draft.NL2AgentToolScope(7, "actor", "tenant", False, "run", "42")
RESOURCE = draft._resource_scope(SCOPE)
CHECK = {"requirement_id": "r", "accepted": []}
REQUIREMENT = {"requirement_id": "r", "query": "calendar"}


def content(result):
    assert result["agentos_tool_result"]
    return json.loads(result["content"][0]["text"])


@pytest.mark.asyncio
@pytest.mark.parametrize("failure,code", [
    (PermissionError(), "unauthorized"), (tools.AgentDraftEditError("locked"), "locked"),
    (tools.ResourceStateError("expired"), "expired"), (RuntimeError("private"), "resource_workflow_failed"),
])
async def test_authorization_failure_blocks_discovery(mocker, failure, code):
    mocker.patch.object(tools, "run_blocking", side_effect=failure)
    discover = mocker.patch.object(tools.flow, "discover")
    result = await tools.discover_requirements(RESOURCE)
    assert result == {"status": "error", "code": code, "retryable": isinstance(failure, RuntimeError)}
    discover.assert_not_called()


@pytest.mark.asyncio
async def test_resource_input_limits_are_checked_before_access(mocker):
    read = mocker.patch.object(tools, "run_blocking")
    assert (await tools.discover_requirements(RESOURCE, [{}] * (tools.MAX_REQUIREMENTS + 1)))["code"] == "requirements_limit_exceeded"
    assert (await tools.discover_requirements(RESOURCE, [{}]))["code"] == "invalid_requirements"
    assert (await tools.discover_requirements(RESOURCE, search_queries={}))["code"] == "invalid_search_queries"
    for checks in ([], [{}]):
        assert content(await tools.verify_requirements(RESOURCE, "batch", checks))["code"] == "invalid_verification"
    result = await tools.show_resource_card(SimpleNamespace(run_id=None))
    assert content(result)["code"] == "invalid_resource_context"
    read.assert_not_called()


@pytest.mark.asyncio
async def test_verify_defers_card_until_last_batch(mocker):
    mocker.patch.object(tools, "run_blocking", return_value=None)
    verify = mocker.patch.object(tools.flow, "verify", side_effect=[{"next_step": "verify_resources"}, {}, {}])
    card = mocker.patch.object(tools.flow, "show_card", side_effect=[None, {"prompt": "confirm"}])
    assert content(await tools.verify_requirements(RESOURCE, "b1", [CHECK]))["next_step"] == "verify_resources"
    card.assert_not_called()
    assert not content(await tools.verify_requirements(RESOURCE, "b2", [CHECK]))["card_required"]
    result = await tools.verify_requirements(RESOURCE, "b3", [CHECK])
    assert content(result)["card_required"]
    receipt = result["meta"][tools.NL2AGENT_RECEIPT_KEY]
    assert receipt["run_id"] == "run" and receipt["conversation_id"] == "42"
    assert receipt["payload"] == {"prompt": "confirm"}
    assert verify.await_args.args[2][0].requirement_id == "r"


@pytest.mark.asyncio
async def test_mcp_projection_groups_visible_versions_and_skips_non_mcp(mocker):
    rows = [{"market_id": 7, "version": 1}, {"market_id": 7, "version": 2}]
    read = mocker.patch.object(tools, "run_blocking", side_effect=[rows, {7: "ready"}])
    assert await tools._visible_repository_mcps(RESOURCE, []) == {}
    assert await tools._mcp_status(RESOURCE, [{"source": "LOCAL_TOOL"}]) == {}
    read.assert_not_called()
    ref = "tenant_mcp_repository:7"
    assert await tools._visible_repository_mcps(RESOURCE, [ref]) == {ref: rows}
    result = await tools._mcp_status(RESOURCE, [{"source": "TENANT_MCP_REPOSITORY", "candidate_ref": ref}])
    assert result == {7: "ready"}
    assert read.await_args.args[2:] == (7, "tenant", "actor", {7})


@pytest.mark.asyncio
async def test_installed_recommendations_preserve_shared_skill_selection(mocker):
    records = {"tools": [], "draft": {"description": "demo"}, "skills": [
        {"skill_id": 3, "uses_shared_tool_config": True, "selected_tool_ids": [2], "config_values": {"n": 1}},
    ]}
    mocker.patch.object(tools, "run_blocking", return_value=records)
    recommend = mocker.patch.object(tools, "recommend_installed_resources")
    await tools._recommend_installed(RESOURCE, [], [], [], {})
    options = recommend.await_args.kwargs
    assert options["bound_skill_params"] == {"skill:3": {"n": 1}}
    assert options["shared_bound_skill_refs"] == {"skill:3"}
    assert options["selected_skill_tools"] == {"skill:3": [2]}
    assert await options["draft_description"]() == "demo"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure,code", [
    (draft.ResourceStateError("expired"), "expired"), (draft.AgentDraftEditError("locked"), "locked"),
    (RuntimeError("private"), "resource_workflow_failed"),
])
async def test_generation_context_errors(mocker, failure, code):
    mocker.patch.object(draft, "read_generation_context", side_effect=failure)
    assert (await draft._generation_context(SCOPE, "other"))["code"] == "invalid_generation_goal"
    assert (await draft._generation_context(SimpleNamespace(run_id=""), "prompt"))["code"] == "invalid_resource_context"
    assert (await draft._generation_context(SCOPE, "prompt"))["code"] == code


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [PermissionError(), draft.AgentDraftEditError("agent_read_only"), RuntimeError("private")])
async def test_installable_search_never_returns_partial_results(mocker, error):
    mocker.patch.object(draft, "run_blocking", side_effect=error)
    result = await draft._search_uninstalled_resources(SCOPE, [REQUIREMENT])
    assert result["status"] == "error" and "private" not in str(result)
    assert result["retryable"] == isinstance(error, RuntimeError)


@pytest.mark.asyncio
async def test_search_filters_excluded_references_before_ranking(mocker):
    mocker.patch.object(draft, "run_blocking", return_value=[{"candidate_ref": "a"}, {"candidate_ref": "b"}])
    rank = mocker.patch.object(draft, "_rank_resource_catalog")
    await draft._search_uninstalled_resources(SCOPE, [REQUIREMENT], ["a"])
    assert rank.call_args.kwargs["catalog"] == [{"candidate_ref": "b"}]


@pytest.mark.parametrize("tool,args,handler", [
    ("read_generation_context", {}, "_generation_context"),
    ("search_installed_resources", {"requirements": []}, "_search_installed_resources"),
    ("search_uninstalled_resources", {"requirements": []}, "_search_uninstalled_resources"),
    ("recommend_resources", {"candidates": [], "recommended_refs": []}, "_recommend_resources"),
    ("wrapper", {"subtype": "requirement_clarification"}, "_wrapper_card"),
])
def test_sync_dispatch_requires_live_grant(mocker, tool, args, handler):
    call = SimpleNamespace(tool=tool, arguments=args)
    mocker.patch.object(draft, "run_blocking", side_effect=[None, SCOPE])
    operation = mocker.patch.object(draft, handler, return_value={"ok": True})
    with pytest.raises(RuntimeError, match="run is unavailable"):
        draft.invoke_draft_tool(call, object())
    operation.assert_not_called()
    assert draft.invoke_draft_tool(call, object()) == {"ok": True}
    assert operation.await_args.args[0] == SCOPE


@pytest.mark.asyncio
async def test_forbidden_arguments_rejected_without_loading_a_grant(mocker):
    read = mocker.patch.object(draft, "run_blocking")
    for tool in ("unsupported", "show_resource_card"):
        with pytest.raises(ValueError):
            await draft.execute_draft_tool(SimpleNamespace(tool=tool, arguments={"user_id": "other"}), object())
    read.assert_not_called()
