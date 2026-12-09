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
    from contracts.agent import AgentSkillInstanceRequest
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
    from infrastructure.agent_preparation_tools import merge_runtime_tool_records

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
