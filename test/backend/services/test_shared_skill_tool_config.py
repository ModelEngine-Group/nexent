# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Focused unit checks of shared constructor options."""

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
