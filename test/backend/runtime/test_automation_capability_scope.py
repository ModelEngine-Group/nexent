# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Resolve automation capabilities against current tenant and version bindings."""

import pytest

from runtime.agentos.automation import capabilities as cap


@pytest.fixture
def bindings(mocker):
    mocker.patch.object(cap, "get_config_snapshot", return_value={})
    mocker.patch.object(cap, "search_agent_info_by_agent_id", side_effect=lambda i, t, v: {"name": f"agent{i}"})
    mocker.patch.object(cap, "read_bound_skills", return_value=[{"config": {"enabled": True}}])
    mocker.patch.object(cap, "build_fixed_skill_tools", return_value=[])
    mocker.patch.object(cap, "build_parallel_executor_tool_config", return_value=object())
    mocker.patch.object(cap, "read_child_agent_relations", return_value=[])
    mocker.patch.object(cap, "resolve_child_agent_version", return_value=0)
    mocker.patch.object(cap, "read_external_agent_bindings", return_value={})
    mocker.patch.object(cap, "read_runtime_tool_records", return_value=[])
    mocker.patch.object(cap, "get_model_by_model_id", return_value=None)
    mocker.patch.object(cap, "assess_capabilities", side_effect=lambda descriptor, *a, **kw: descriptor)


def test_uses_cached_child_and_ignores_unreachable_external_agent(bindings):
    child = {"selected_agent_id": 2}
    cap.read_child_agent_relations.side_effect = [[child, child], []]
    cap.read_external_agent_bindings.side_effect = [{}, {
        3: {"agent_url": "https://example.invalid", "name": "external", "description": "remote"},
        4: {"raw_card": None},
    }]
    result = cap._load_capabilities(1, 7, "tenant", "user", "task", None)
    assert [item.name for item in result.worker_agents] == ["agent2", "agent2"]
    assert [item.name for item in result.external_a2a_agents] == ["external"]
    assert cap.search_agent_info_by_agent_id.call_count == 2
    cap.search_agent_info_by_agent_id.assert_called_with(2, "tenant", 0)


def test_circular_child_binding_stops_before_assessment(bindings):
    cap.read_child_agent_relations.return_value = [{"selected_agent_id": 1}]
    with pytest.raises(cap.ValidationError, match="circular"):
        cap._load_capabilities(1, 0, "tenant", "user", "task", None)
    cap.assess_capabilities.assert_not_called()


@pytest.mark.parametrize("record,match", [
    ({"class_name": "IndependentAidpSearchTool"}, "api_key"),
    ({"class_name": "CustomTool", "name": "lookup", "description": "lookup", "source": "local"}, "Duplicate"),
])
def test_rejects_invalid_tool_configuration(bindings, record, match):
    cap.read_runtime_tool_records.return_value = [record, record]
    with pytest.raises(cap.ValidationError, match=match):
        cap._configured_tools(1, 2, "tenant", "user", "agent")


def test_stale_model_cannot_be_used_for_automation(bindings):
    with pytest.raises(cap.ValidationError, match="model"):
        cap._load_capabilities(1, 0, "tenant", "user", "task", 5)
    cap.get_model_by_model_id.assert_called_once_with(5, "tenant")
    cap.assess_capabilities.assert_not_called()


def test_knowledge_tool_rechecks_membership_and_embedding(bindings, mocker):
    cap.read_runtime_tool_records.return_value = [
        {"class_name": "StoreMemoryTool"},
        {"class_name": "KnowledgeBaseSearchTool", "name": "search", "description": "search", "source": "local",
         "params": [{"name": "index_names", "default": ["a", "b"]}]},
    ]
    rows = mocker.patch.object(cap, "read_knowledge_search_records", return_value=[])
    role = mocker.patch.object(cap, "get_user_role_by_tenant", return_value="USER")
    mocker.patch.object(cap, "query_group_ids_by_user_in_tenant", return_value=[3])
    permissions = mocker.patch.object(cap, "resolve_knowledge_permissions", return_value={"a": "read"})
    assert cap._knowledge_metadata(["a"], "tenant", "user")["allowed_index_names"] == []
    role.assert_not_called()
    rows.return_value = [
        {"index_name": "a", "tenant_id": "tenant", "knowledge_name": "A", "embedding_model_id": 9},
        {"index_name": "b", "tenant_id": "foreign", "knowledge_name": "private"},
    ]
    with pytest.raises(cap.ValidationError, match="embedding"):
        cap._knowledge_metadata(["a"], "tenant", "user")
    cap.get_model_by_model_id.return_value = {"model_type": "embedding"}
    tool, = cap._configured_tools(1, 2, "tenant", "user", "agent")
    assert tool.metadata == {"allowed_index_names": ["a"], "index_name_to_display_map": {"a": "A"}}
    permissions.return_value = {}
    role.return_value = None
    assert cap._knowledge_metadata(["a"], "tenant", "user")["allowed_index_names"] == []


@pytest.mark.asyncio
async def test_validation_failure_is_not_ready(mocker):
    mocker.patch.object(cap, "run_blocking", side_effect=ValueError("invalid"))
    with pytest.raises(cap.AutomationCapabilityNotReadyError):
        await cap.resolve_agent_capabilities(1, "tenant", "user", "task")
