# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json

import pytest
from fastapi import HTTPException

from contracts.errors.exceptions import AgentDraftEditError, ResourceBindingError
from contracts.agent.skill import SkillInstanceInfoRequest
from management.api.skill import skill as api
from management.services.skill import shared_tool
from permission.authorization.grants import GrantAction


@pytest.fixture
def skill_form(mocker):
    mocker.patch.object(api, "get_current_user_id", return_value=("editor", "tenant"))
    auth = mocker.patch.object(api, "require_agent_draft_edit")
    mocker.patch.object(api, "record_security_event")
    service = mocker.patch.object(api, "SkillService").return_value
    official = {"skill_id": 71, "name": "search-web-tavily", "config_source": "tool", "config_values": {"legacy": 1}}
    mocker.patch.object(api, "skill_access", return_value=GrantAction.VIEW)
    service.get_skill_by_id.return_value = official
    service.list_visible_skills.return_value = [official]
    service.get_skill_instance.return_value = None
    projection = mocker.patch.object(shared_tool, "project_skill_config", return_value={
        "config_source": "tool", "config_values": {"max_results": 0}, "configured_fields": ["tavily_api_key"],
    })
    return service, auth, projection


@pytest.mark.asyncio
async def test_unbound_official_skill_reads_existing_tool_configuration(skill_form):
    service, auth, projection = skill_form
    response = await api.get_skill_instance(42, 71, 0, "auth")
    payload = json.loads(response.body)
    assert payload["enabled"] is False
    assert payload["config_values"] == {"max_results": 0}
    assert payload["configured_fields"] == ["tavily_api_key"]
    assert payload["skill_name"] == "search-web-tavily"
    assert projection.call_args.kwargs["agent_id"] == 42
    assert projection.call_args.kwargs["version_no"] == 0
    auth.assert_called_once_with(agent_id=42, tenant_id="tenant", user_id="editor")
    service.create_or_update_skill_instance.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("state,status,code", [
    ("hidden", 404, None),
    ("read_only", 403, "agent_read_only"),
    ("missing_tool", 400, "official_skill_dependency_unavailable"),
    ("published_unbound", 404, None),
])
async def test_unbound_skill_does_not_expose_hidden_or_unavailable_settings(skill_form, state, status, code):
    service, auth, projection = skill_form
    if state == "hidden":
        service.list_visible_skills.return_value = [{"skill_id": 72}]
    elif state == "read_only":
        auth.side_effect = AgentDraftEditError(code)
    elif state == "missing_tool":
        projection.side_effect = ResourceBindingError(code)
    with pytest.raises(HTTPException) as error:
        await api.get_skill_instance(42, 71, 1 if state == "published_unbound" else 0, "auth")
    assert error.value.status_code == status
    if code:
        assert error.value.detail == {"code": code}
    if state != "missing_tool":
        projection.assert_not_called()
    service.create_or_update_skill_instance.assert_not_called()


@pytest.mark.asyncio
async def test_shared_save_and_list_return_tool_values_instead_of_legacy_overrides(skill_form):
    service, _, _ = skill_form
    instance = {"agent_id": 42, "skill_id": 71, "enabled": True, "version_no": 0}
    service.create_or_update_skill_instance.return_value = instance.copy()
    service.list_skill_instances.return_value = [instance.copy()]
    request = SkillInstanceInfoRequest(agent_id=42, skill_id=71, config_values={"max_results": 0})
    result = await api.update_skill_instance(request, object(), "auth")
    saved = json.loads(result.body)["instance"]
    listed, = json.loads((await api.list_skill_instances(42, 0, "auth")).body)["instances"]
    assert saved == listed
    assert saved["config_values"] == {"max_results": 0}
    assert saved["config_source"] == "tool"


@pytest.mark.asyncio
@pytest.mark.parametrize("error,status", [
    (AgentDraftEditError("agent_deleted"), 403),
    (ResourceBindingError("official_skill_dependency_unavailable"), 400),
])
async def test_shared_skill_list_exposes_stable_errors(skill_form, error, status):
    service, _, projection = skill_form
    service.list_skill_instances.return_value = [{"agent_id": 42, "skill_id": 71, "version_no": 0}]
    projection.side_effect = error
    with pytest.raises(HTTPException) as received:
        await api.list_skill_instances(42, 0, "auth")
    assert received.value.status_code == status
    assert received.value.detail == {"code": error.code}
