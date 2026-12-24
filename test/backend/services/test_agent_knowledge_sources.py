# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace

import pytest

from contracts.errors.exceptions import AgentNotFoundError
from management.services.agent.preparation import resource_resolver
from management.services.knowledge_base import scope
from permission.authorization.grants import GrantAction


@pytest.mark.parametrize(
    ("root_tools", "child_tools", "expected"),
    [
        ([], [], {"local": False, "aidp": False}),
        ([{"class_name": "KnowledgeBaseSearchTool"}], [], {"local": True, "aidp": False}),
        ([], [{"class_name": "AidpSearchTool"}], {"local": False, "aidp": True}),
        ([{"class_name": "KnowledgeBaseSearchTool"}], [{"class_name": "AidpSearchTool"}],
         {"local": True, "aidp": True}),
        ([{"class_name": "OtherTool", "name": "knowledge_base_search"}], [],
         {"local": False, "aidp": False}),
    ],
)
def test_configuration_sources_use_effective_versioned_tree_without_catalogs(
    mocker, root_tools, child_tools, expected,
):
    mocker.patch.object(scope, "search_agent_info_by_agent_id", return_value={"name": "agent"})
    relations = mocker.patch.object(
        scope, "query_sub_agent_relations",
        side_effect=lambda agent_id, *_: [{"selected_agent_id": 9, "selected_agent_version_no": 2}]
        if agent_id == 7 else [],
    )
    mocker.patch.object(scope, "resolve_sub_agent_version_no", return_value=2)
    tools = mocker.patch.object(
        scope, "_resolve_runtime_tool_records", side_effect=lambda agent_id, *_: root_tools if agent_id == 7 else child_tools,
    )
    catalog = mocker.patch.object(scope, "get_knowledge_info_by_tenant_id", side_effect=AssertionError("catalog read"))
    local_access = mocker.patch.object(scope.ElasticSearchService, "filter_accessible_indices",
                                     side_effect=AssertionError("local catalog access"))
    aidp_access = mocker.patch.object(scope, "_resolve_aidp_access_snapshot", side_effect=AssertionError("AIDP catalog read"))

    assert scope.get_agent_knowledge_sources(7, "tenant", 3) == expected
    tools.assert_has_calls([mocker.call(7, "tenant", 3), mocker.call(9, "tenant", 2)])
    relations.assert_called()
    catalog.assert_not_called()
    local_access.assert_not_called()
    aidp_access.assert_not_called()


def test_published_list_projects_sources_and_keeps_agents_with_invalid_dependencies(mocker):
    from management.services.agent import versions

    draft = {"agent_id": 7, "enabled": True, "current_version_no": 99, "name": "agent"}
    snapshot = {"agent_id": 7, "name": "agent", "model_ids": [], "version_no": 3}
    invalid_draft = {**draft, "agent_id": 8, "name": "unavailable_mcp_agent"}
    invalid_snapshot = {**snapshot, "agent_id": 8, "name": "unavailable_mcp_agent", "version_no": 4}
    mocker.patch.object(versions, "get_user_tenant_by_user_id", return_value={})
    mocker.patch.object(versions, "enrich_cas_usernames")
    # Both Agents carry a grant; the published list reports them as READ_ONLY.
    mocker.patch.object(
        versions, "resolve_agent_grants",
        side_effect=lambda agents, **_kwargs: {agent["agent_id"]: GrantAction.VIEW for agent in agents},
    )
    mocker.patch.object(versions, "query_all_agent_info_by_tenant_id", return_value=[invalid_draft, draft])
    mocker.patch.object(
        versions, "query_version_lists", return_value={7: [{"version_no": 3}], 8: [{"version_no": 4}]},
    )
    mocker.patch.object(
        versions, "query_agent_snapshots", return_value={7: (snapshot, [], []), 8: (invalid_snapshot, [], [])},
    )
    mocker.patch.object(versions, "load_agent_list_context", return_value=SimpleNamespace(
        model_cache=lambda: {}, valid_model_ids=lambda _: [],
    ))
    mocker.patch.object(versions, "check_agent_availability", return_value=(True, []))
    mocker.patch.object(versions, "apply_duplicate_name_availability_rules")
    mocker.patch.object(versions, "project_authorized_resource_tags", side_effect=lambda agents, **_: agents)
    relations = mocker.patch.object(scope, "query_knowledge_source_relations", return_value={
        (7, 3): [], (8, 4): [],
    })
    mocker.patch.object(resource_resolver, "query_knowledge_source_bindings", return_value=(
        {(7, 3): [{"tool_id": 1}]},
        {(8, 4): [{"skill_id": 2}]},
    ))
    mocker.patch.object(resource_resolver.skill_db, "query_skill_tool_bindings", return_value={
        ("tenant", 2): {"skill_id": 2, "tool_ids": [3]},
    })
    mocker.patch.object(resource_resolver, "query_tools_by_ids", return_value=[
        {"tool_id": 1, "class_name": scope.LOCAL_TOOL_CLASS, "params": [], "delete_flag": "N"},
        {"tool_id": 3, "class_name": scope.AIDP_TOOL_CLASS, "is_available": False, "delete_flag": "N"},
    ])
    single = mocker.patch.object(scope, "get_agent_knowledge_sources", side_effect=AssertionError("per-Agent read"))

    result = versions._list_published_agents_sync("tenant", "user")

    agents = {agent["agent_id"]: agent for agent in result}
    assert set(agents) == {7, 8}
    assert {agent["permission"] for agent in agents.values()} == {"READ_ONLY"}
    assert agents[7]["knowledge_sources"] == {"local": True, "aidp": False}
    assert agents[7]["current_version_no"] == 3
    assert agents[8]["knowledge_sources"] == {"local": False, "aidp": False}
    relations.assert_called_once_with({(7, 3), (8, 4)}, "tenant", {(7, 3), (8, 4)})
    single.assert_not_called()


def test_published_sources_batch_shared_children_and_pinned_versions(mocker):
    versions = dict.fromkeys(range(100, 234), 1)
    roots = set(versions.items())
    child_keys = {(7, 2), (7, 4), (9, 0)}
    rows = {
        **{key: [(7, 2), (7, None), (9, None)] for key in roots},
        (7, 2): [(100, 1)],
        (7, 4): [],
        (9, 0): [],
    }
    relations = mocker.patch.object(scope, "query_knowledge_source_relations", side_effect=lambda keys, *_: {
        key: rows[key] for key in keys
    })
    current = mocker.patch.object(scope, "batch_query_current_version_nos", return_value={7: 4})
    bindings = mocker.patch.object(resource_resolver, "query_knowledge_source_bindings", return_value=(
        {(7, 2): [{"tool_id": 1}], (9, 0): [{"tool_id": 3}]},
        {(7, 4): [{"skill_id": 42, "tenant_id": "asset"}]},
    ))
    skills = mocker.patch.object(resource_resolver.skill_db, "query_skill_tool_bindings", return_value={
        ("asset", 42): {"skill_id": 42, "tool_ids": [2]},
    })
    tools = mocker.patch.object(resource_resolver, "query_tools_by_ids", return_value=[
        {"tool_id": 1, "class_name": scope.LOCAL_TOOL_CLASS, "params": [], "delete_flag": "N"},
        {"tool_id": 2, "class_name": scope.AIDP_TOOL_CLASS, "params": [], "delete_flag": "N"},
        {"tool_id": 3, "class_name": "OtherTool", "params": [], "delete_flag": "N"},
    ])
    merge = mocker.patch.object(
        resource_resolver, "merge_runtime_tool_records", wraps=resource_resolver.merge_runtime_tool_records,
    )

    assert scope.get_published_knowledge_sources(versions, "tenant") == {
        agent_id: {"local": True, "aidp": True} for agent_id in versions
    }
    assert relations.call_args_list == [
        mocker.call(roots, "tenant", roots),
        mocker.call(child_keys, "tenant", roots),
    ]
    current.assert_called_once()
    assert set(current.call_args.args[0]) == {7, 9}
    bindings.assert_called_once_with(roots | child_keys, "tenant")
    skills.assert_called_once_with({("asset", 42)})
    tools.assert_called_once_with([1, 2, 3], include_deleted=True)
    assert merge.call_count == len(roots | child_keys)


def test_published_sources_preserve_missing_child_error_and_skip_empty_batch(mocker):
    relations = mocker.patch.object(scope, "query_knowledge_source_relations", side_effect=[
        {(7, 3): [(9, 2)]}, {(9, 2): None},
    ])
    mocker.patch.object(scope, "load_versioned_tool_reader", return_value=lambda _: [])
    assert scope.get_published_knowledge_sources({}, "tenant") == {}
    relations.assert_not_called()
    with pytest.raises(AgentNotFoundError, match="agent not found"):
        scope.get_published_knowledge_sources({7: 3}, "tenant")


def test_published_sources_preserve_failure_for_missing_explicit_tool_definition(mocker):
    mocker.patch.object(scope, "query_knowledge_source_relations", return_value={(7, 3): []})
    mocker.patch.object(
        resource_resolver, "query_knowledge_source_bindings", return_value=({(7, 3): [{"tool_id": 1}]}, {}),
    )
    mocker.patch.object(resource_resolver, "query_tools_by_ids", return_value=[])

    with pytest.raises(AttributeError, match="Tool definition is missing"):
        scope.get_published_knowledge_sources({7: 3}, "tenant")


def test_published_sources_share_policy_and_keep_invalid_bindings_local(mocker):
    mocker.patch.object(scope, "query_knowledge_source_relations", return_value={
        (7, 1): [], (8, 1): [], (9, 1): [],
    })
    mocker.patch.object(resource_resolver, "query_knowledge_source_bindings", return_value=(
        {(7, 1): [{"tool_id": 1}], (9, 1): [{"tool_id": 1}]},
        {key: [{"skill_id": 2, "uses_shared_tool_config": True}] for key in [(7, 1), (8, 1), (9, 1)]},
    ))
    mocker.patch.object(resource_resolver.skill_db, "query_skill_tool_bindings", return_value={
        ("tenant", 2): {"skill_id": 2, "tenant_id": "tenant", "tool_ids": [1]},
    })
    mocker.patch.object(resource_resolver, "query_tools_by_ids", return_value=[{
        "tool_id": 1, "class_name": scope.LOCAL_TOOL_CLASS, "source": "local",
        "author": "tenant", "is_available": True, "params": [], "delete_flag": "N",
    }])
    policy = mocker.patch.object(resource_resolver, "load_tool_denylist", return_value=SimpleNamespace(
        blocks_skill=lambda *_: False, blocks=lambda *_: False,
    ))

    assert scope.get_published_knowledge_sources({7: 1, 8: 1, 9: 1}, "tenant") == {
        7: {"local": True, "aidp": False},
        8: {"local": False, "aidp": False},
        9: {"local": True, "aidp": False},
    }
    policy.assert_called_once_with("tenant")
