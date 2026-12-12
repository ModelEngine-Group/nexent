# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest

from contracts.tool import ToolInstanceInfoRequest
from management.services.skill import shared_tool
from management.services.tool import configuration, discovery


@pytest.mark.parametrize("source,is_shared", [("local", True), ("local", False), ("langchain", False)])
def test_manual_tool_save_uses_shared_service_only_for_scoped_local_tools(mocker, source, is_shared):
    auth = mocker.patch.object(configuration, "require_agent_draft_edit")
    definition = {"tool_id": 7, "name": "tavily_search", "source": source, "is_available": True}
    mocker.patch.object(configuration, "query_all_tools", return_value=[definition])
    mocker.patch.object(configuration, "_is_aidp_search_tool", return_value=False)
    mocker.patch.object(configuration, "_validate_tool_param_ranges")
    response = {"tool_instance": {"params": {"max_results": 0}}, "config_source": "tool"}
    shared = mocker.patch.object(shared_tool, "save_scoped_tool", return_value=response if is_shared else None)
    update = mocker.patch.object(configuration, "create_or_update_tool_by_tool_info", return_value={"tool_id": 7})
    request = ToolInstanceInfoRequest(agent_id=42, tool_id=7, enabled=True, params={"max_results": 0})
    result = configuration.update_tool_info_impl(request, "tenant", "editor")
    auth.assert_called_once_with(agent_id=42, tenant_id="tenant", user_id="editor")
    if source == "local":
        shared.assert_called_once_with(request, "tenant", "editor")
    else:
        shared.assert_not_called()
    if is_shared:
        assert result == response
        update.assert_not_called()
    else:
        assert result == {"tool_instance": {"tool_id": 7}}
        update.assert_called_once()


@pytest.mark.parametrize("is_shared", [True, False])
def test_current_and_last_forms_apply_same_shared_redaction(mocker, is_shared):
    saved = {"tavily_api_key": "fixture", "max_results": 0}
    instance = {"params": saved, "enabled": True, "is_skill_dependency_only": True}
    mocker.patch.object(discovery, "query_tool_instances_by_id", return_value=instance)
    mocker.patch.object(discovery, "_is_aidp_search_tool", return_value=False)
    mocker.patch.object(configuration, "search_last_tool_instance_by_tool_id", return_value=instance)
    public = {"max_results": 0}
    project = mocker.patch.object(
        shared_tool, "project_tool_config", return_value=(public, ["tavily_api_key"]) if is_shared else None,
    )
    current = discovery.search_tool_info_impl(42, 7, "tenant", "editor")
    last = configuration.load_last_tool_config_impl(7, "tenant", "editor")
    if is_shared:
        assert current == {"params": public, "enabled": True, "config_source": "tool",
                           "configured_fields": ["tavily_api_key"], "is_skill_dependency_only": True}
        assert last == public
    else:
        assert current == {"params": saved, "enabled": True}
        assert last == saved
    assert project.call_count == 2
    assert saved["tavily_api_key"] == "fixture"
