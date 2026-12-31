# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Locale fallback contracts for SDK-owned tool description selection."""

from types import SimpleNamespace

import pytest

from nexent.core.agents.tool_descriptions import (
    resolve_tool_descriptions,
    select_tool_description,
    tool_description_values,
)


@pytest.mark.parametrize(("values", "expected"), [
    (("legacy", "中文", "English"), ("English", "中文")),
    ((None, "中文", "English"), ("English", "中文")),
    (("legacy", None, None), ("legacy", "legacy")),
    ((None, "中文", None), ("中文", "中文")),
    ((None, None, "English"), ("English", "English")),
    (("legacy", "   ", None), ("legacy", "legacy")),
    ((None, "   ", "English"), ("English", "English")),
    (("   ", "中文", None), ("中文", "中文")),
    ((None, None, None), (None, None)),
])
def test_resolve_tool_descriptions_fallback_order(values, expected):
    tool = SimpleNamespace(
        description=values[0], description_zh=values[1], description_en=values[2],
    )
    assert resolve_tool_descriptions(tool) == expected
    assert resolve_tool_descriptions(
        {"description": values[0], "description_zh": values[1], "description_en": values[2]}
    ) == expected


def test_tool_description_values_ignore_non_string_values():
    assert tool_description_values(
        {"description": 123, "description_zh": None, "description_en": ["x"]}
    ) == (None, None, None)


@pytest.mark.parametrize(("language", "expected"), [
    ("zh", "中文"),
    ("en", "English"),
])
def test_select_tool_description_uses_requested_language(language, expected):
    tool = {"description": "Legacy", "description_zh": "中文", "description_en": "English"}
    assert select_tool_description(tool, language) == expected


def test_select_tool_description_falls_back_and_never_returns_none():
    assert select_tool_description({"description_en": "Only English"}, "zh") == "Only English"
    assert select_tool_description({"description_zh": "只有中文"}, "en") == "只有中文"
    assert select_tool_description({}, "zh") == ""
    assert select_tool_description({"description": "   "}, "en") == ""
