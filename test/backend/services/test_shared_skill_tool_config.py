# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Focused unit checks of shared constructor options."""

import json
from contextlib import nullcontext
from unittest.mock import Mock

import pytest


TOOL = {
    "name": "tavily_search",
    "params": [
        {"name": "tavily_api_key", "type": "string", "optional": False},
        {"name": "max_results", "type": "integer", "default": 5, "constraints": {"ge": 0}},
        {"name": "image_filter", "type": "boolean", "default": True},
    ],
}


def test_shared_patch_preserves_untouched_values_and_clears_overrides():
    from management.services.skill.shared_tool import merge_shared_values

    current = {"tavily_api_key": "fixture", "max_results": 5}
    result = merge_shared_values(TOOL, current, {"max_results": 0, "image_filter": False})
    assert result == {"tavily_api_key": "fixture", "max_results": 0, "image_filter": False}
    assert merge_shared_values(TOOL, result, {"max_results": None, "tavily_api_key": "********"}) == {
        "tavily_api_key": "fixture", "image_filter": False,
    }
    assert current["max_results"] == 5


@pytest.mark.parametrize("invalid", [
    {"tavily_api_key": None}, {"observer": {}}, {"max_results": True}, {"max_results": -1},
])
def test_shared_patch_validates_the_resulting_configuration(invalid):
    from management.services.skill.shared_tool import ValidationError, merge_shared_values

    with pytest.raises(ValidationError):
        merge_shared_values(TOOL, {"tavily_api_key": "fixture"}, invalid)


@pytest.mark.parametrize("name", ["dify_search", "idata_search"])
@pytest.mark.parametrize("value", [["browser-fixture"], '["browser-fixture"]'])
def test_shared_knowledge_picker_accepts_arrays_and_existing_json_strings(name, value):
    from infrastructure.shared_tool_configuration import merge_shared_values

    tool = {"name": name, "params": [{"name": "dataset_ids", "type": "string", "optional": False}]}
    saved = merge_shared_values(tool, {}, {"dataset_ids": value})
    assert saved == {"dataset_ids": json.dumps(["browser-fixture"])}
    assert merge_shared_values(tool, saved, {}) == saved


@pytest.mark.parametrize("value", [[], [3], [""], '{"id": "browser-fixture"}'])
def test_shared_idata_rejects_invalid_dataset_selections(value):
    from contracts.errors.exceptions import ValidationError
    from infrastructure.shared_tool_configuration import merge_shared_values

    tool = {"name": "idata_search", "params": [{"name": "dataset_ids", "type": "string", "optional": False}]}
    with pytest.raises(ValidationError):
        merge_shared_values(tool, {}, {"dataset_ids": value})


@pytest.mark.parametrize("enabled, expected_fields, expected_tools", [
    (True, {"max_results": 0, "image_filter": False}, {7}),
    (False, None, set()),
])
def test_bulk_shared_selection_uses_the_draft_identity(monkeypatch, enabled, expected_fields, expected_tools):
    from contracts.agent.requests import AgentSkillInstanceRequest
    from management.services.skill import shared_tool

    session = Mock()
    session.scalars.side_effect = [[], [71]]
    monkeypatch.setattr(shared_tool, "get_db_session", lambda: nullcontext(session))
    lock = Mock()
    monkeypatch.setattr(shared_tool, "_lock", lock)
    monkeypatch.setattr(shared_tool, "_dependency", lambda *_: {"tool_id": 7})
    save = Mock()
    monkeypatch.setattr(shared_tool, "save_skill_binding", save)

    request = AgentSkillInstanceRequest(
        skill_id=71, enabled=enabled, config_values={"max_results": 0, "image_filter": False},
    )
    assert shared_tool.apply_bulk_shared_bindings(42, "tenant", "editor", [request], None, None) == (
        {71}, expected_tools,
    )
    lock.assert_called_once_with(session, 42, "tenant")
    binding, tenant_id, user_id = save.call_args.args
    assert (tenant_id, user_id) == ("tenant", "editor")
    assert save.call_args.kwargs == {"db_session": session}
    assert binding.model_dump() == {
        "agent_id": 42, "skill_id": 71, "version_no": 0, "enabled": enabled, "config_values": expected_fields,
    }


def test_runtime_does_not_derive_tool_for_a_shared_binding():
    from contracts.errors.exceptions import ValidationError
    from tools.snapshot.bindings import merge_runtime_tool_records

    paired = [({"uses_shared_tool_config": True}, {"tool_ids": [7]})]
    explicit = [{**TOOL, "tool_id": 7, "source": "local", "is_available": True,
                 "params": [{**option, "default": "fixture"} if option["name"] == "tavily_api_key" else option
                            for option in TOOL["params"]]}]

    def read_definition(_):
        pytest.fail("Shared runtime configuration must use the bound Tool")

    assert merge_runtime_tool_records(explicit, paired, read_definition) == explicit
    with pytest.raises(ValidationError, match="requires an enabled shared Tool"):
        merge_runtime_tool_records([], paired, read_definition)

    with pytest.raises(ValidationError, match="shared Tool is unavailable"):
        merge_runtime_tool_records([{**explicit[0], "is_available": False}], paired, read_definition)
    with pytest.raises(ValidationError, match="Missing required Tool configuration"):
        merge_runtime_tool_records([{**explicit[0], "params": TOOL["params"]}], paired, read_definition)


@pytest.mark.parametrize("provider,kind", [
    ("dify_search", "datasets"), ("idata_search", "spaces"), ("idata_search", "datasets"),
])
def test_saved_knowledge_options_use_only_authorized_draft(monkeypatch, provider, kind):
    from contracts.agent.tool import KnowledgeOptionsRequest
    from management.services.skill import shared_tool as shared
    from management.services.tool import knowledge_options as options

    request = KnowledgeOptionsRequest(agent_id=7, tool_id=9, provider=provider, kind=kind,
                                      server_url="https://provider.invalid", provider_user="test",
                                      knowledge_space_id="space")
    authorize = Mock()
    monkeypatch.setattr(options, "require_agent_draft_edit", authorize)
    session = Mock()
    monkeypatch.setattr(shared, "get_db_session", lambda: nullcontext(session))
    monkeypatch.setattr(shared, "_local_tool", lambda *_: {"name": provider})
    monkeypatch.setattr(shared, "require_tool_allowed", Mock())
    binding = Mock(params={"server_url": request.server_url, "user_id": "test", "api_key": "dummy"})
    lookup = Mock(return_value=binding)
    monkeypatch.setattr(shared, "_tool_instance", lookup)
    stats = {"base_info": {"doc_count": 4, "chunk_count": 0, "extra": "hidden"}}
    remote = Mock(return_value=[{"id": "1", "name": "Example", "extra": "hidden"}] if kind == "spaces"
                  else {"indices_info": [{"name": "1", "display_name": "Example", "stats": stats}]})
    target = "fetch_idata_knowledge_spaces_impl" if kind == "spaces" else (
        "fetch_idata_datasets_impl" if provider == "idata_search" else "fetch_dify_datasets_impl")
    monkeypatch.setattr(options, target, remote)
    counts = {} if kind == "spaces" else {"doc_count": 4, "chunk_count": 0}
    assert options.list_knowledge_options(request, "tenant", "editor") == [{"id": "1", "name": "Example", **counts}]
    authorize.assert_called_once_with(agent_id=7, tenant_id="tenant", user_id="editor")
    lookup.assert_called_once_with(session, "tenant", 7, 9)
    remote.assert_called_once()
    assert remote.call_args.args[:2] == (request.server_url, "dummy")
    if provider == "idata_search":
        assert remote.call_args.args[2:] == (("test", "space") if kind == "datasets" else ("test",))
    for patch in [{"server_url": "https://other.invalid"},
                  {"provider": "idata_search" if provider == "dify_search" else "dify_search"}] + (
                      [{"provider_user": "other"}] if provider == "idata_search" else []):
        with pytest.raises(shared.ResourceBindingError):
            options.list_knowledge_options(request.model_copy(update=patch), "tenant", "editor")
    session.execute.return_value.all.return_value = []
    binding.enabled = False
    with pytest.raises(shared.ResourceBindingError):
        options.list_knowledge_options(request, "tenant", "editor")
    lookup.return_value = None
    with pytest.raises(shared.ResourceBindingError):
        options.list_knowledge_options(request, "tenant", "editor")
    authorize.side_effect = shared.AgentDraftEditError("agent_read_only")
    with pytest.raises(shared.AgentDraftEditError):
        options.list_knowledge_options(request, "tenant", "viewer")
    remote.assert_called_once()


@pytest.mark.parametrize("name, change", [
    ("dify_search", {"server_url": "https://new.invalid"}),
    ("idata_search", {"user_id": "other", "api_key": "********"}),
])
def test_changing_connection_identity_cannot_reuse_hidden_key(mocker, name, change):
    from contracts.agent.tool import ToolInstanceInfoRequest
    from management.services.skill import shared_tool as shared

    current = Mock(params={"server_url": "https://old.invalid", "user_id": "owner", "api_key": "dummy"})
    mocker.patch.object(shared, "_tool_instance", return_value=current)
    mocker.patch.object(shared, "_active_shared_packages", return_value=[])
    mocker.patch.object(shared, "require_tool_allowed")
    write = mocker.patch.object(shared, "create_or_update_tool_by_tool_info")
    request = ToolInstanceInfoRequest(tool_id=9, agent_id=7, enabled=True, params=change)
    tool = {"name": name, "params": [{"name": k, "type": "string"} for k in current.params]}
    with pytest.raises(shared.ValidationError, match="API key"):
        shared._save_tool(Mock(), tool, request, "tenant", "editor")
    write.assert_not_called()
    request.params["api_key"] = "replacement"
    shared._save_tool(Mock(), tool, request, "tenant", "editor")
    assert write.call_args.args[0].params["api_key"] == "replacement"


@pytest.mark.parametrize("tool_name,field", [
    ("terminal", "ssh_host"), ("send_email", "smtp_port"), ("get_email", "username"),
])
def test_saved_password_requires_same_connection(tool_name, field):
    from contracts.errors.exceptions import ValidationError
    from management.services.skill.shared_tool import _check_connection

    tool = {"name": tool_name}
    previous = {"password": "fixture", field: "old"}
    _check_connection(tool, previous, {field: "old"})
    _check_connection(tool, previous, {field: "new", "password": "replacement"})
    with pytest.raises(ValidationError):
        _check_connection(tool, previous, {field: "new", "password": "********"})
