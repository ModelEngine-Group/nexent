# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest

TOOL = {
    "name": "tavily_search",
    "params": [
        {"name": "tavily_api_key", "type": "string", "optional": False},
        {"name": "max_results", "type": "integer", "default": 5, "constraints": {"ge": 0}},
        {"name": "image_filter", "type": "boolean", "default": True},
    ],
}


@pytest.mark.parametrize(
    ("explicit", "legacy", "expected", "conflicts"),
    [
        (None, {"tavily_api_key": "legacy", "max_results": 0, "image_filter": False},
         {"tavily_api_key": "legacy", "max_results": 0, "image_filter": False}, []),
        ({}, {"tavily_api_key": "legacy", "max_results": 9, "image_filter": False},
         {"tavily_api_key": "legacy"}, ["image_filter", "max_results"]),
        ({"tavily_api_key": "explicit", "image_filter": False, "max_results": 0},
         {"tavily_api_key": "legacy", "max_results": 8, "image_filter": False},
         {"tavily_api_key": "explicit", "image_filter": False, "max_results": 0}, ["max_results", "tavily_api_key"]),
        ({"tavily_api_key": "********", "max_results": -1}, {"tavily_api_key": "legacy"},
         {"tavily_api_key": "legacy"}, []),
        ({"tavily_api_key": "explicit", "max_results": 5}, {"tavily_api_key": "explicit", "max_results": 5},
         {"tavily_api_key": "explicit", "max_results": 5}, []),
    ],
)
def test_valid_explicit_and_default_values_take_precedence(explicit, legacy, expected, conflicts):
    from management.services.skill.draft_migration import choose_tool_values

    values, conflicting_fields, unresolved_fields = choose_tool_values(TOOL, explicit, legacy)
    assert values == expected
    assert conflicting_fields == conflicts
    assert unresolved_fields == []


def test_unresolved_values_only_name_the_fields():
    from management.services.skill.draft_migration import choose_tool_values

    values, conflicts, unresolved = choose_tool_values(TOOL, None, {
        "tavily_api_key": "********", "exclude_domains": ["legacy.example"],
    })
    assert values == {}
    assert conflicts == []
    assert unresolved == ["tavily_api_key"]
