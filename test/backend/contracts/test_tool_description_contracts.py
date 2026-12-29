# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Validation and fallback contracts for localized tool descriptions."""

import pytest
from pydantic import ValidationError

from contracts.agent.tool import (
    ToolDescriptionUpdateRequest,
    ToolInfo,
    detect_tool_description_locale,
    resolve_tool_description_pair,
)


def test_valid_update_request():
    request = ToolDescriptionUpdateRequest(tool_id=1, locale="zh", description="中文描述")
    assert request.tool_id == 1
    assert request.locale == "zh"
    assert request.description == "中文描述"


def test_description_is_optional_and_whitespace_is_accepted_by_contract():
    assert ToolDescriptionUpdateRequest(tool_id=1, locale="en").description is None
    request = ToolDescriptionUpdateRequest(tool_id=1, locale="en", description="   ")
    assert request.description == "   "


@pytest.mark.parametrize("locale", ["fr", "zh-CN", "", "ZH"])
def test_invalid_locale_rejected(locale):
    with pytest.raises(ValidationError):
        ToolDescriptionUpdateRequest(tool_id=1, locale=locale)


def test_description_length_boundary_is_2048():
    request = ToolDescriptionUpdateRequest(tool_id=1, locale="en", description="x" * 2048)
    assert len(request.description) == 2048
    with pytest.raises(ValidationError):
        ToolDescriptionUpdateRequest(tool_id=1, locale="en", description="x" * 2049)


def test_invalid_tool_id_rejected():
    with pytest.raises(ValidationError):
        ToolDescriptionUpdateRequest(tool_id=0, locale="zh")


@pytest.mark.parametrize(("description", "description_zh", "description_en", "expected"), [
    ("legacy", "中文", "English", ("English", "中文")),
    (None, "中文", "English", ("English", "中文")),
    ("legacy", None, None, ("legacy", "legacy")),
    (None, "中文", None, ("中文", "中文")),
    (None, None, "English", ("English", "English")),
    (None, None, None, (None, None)),
    ("", "", "", (None, None)),
    ("legacy", "   ", None, ("legacy", "legacy")),
    (None, "   ", "English", ("English", "English")),
    ("   ", "中文", None, ("中文", "中文")),
])
def test_resolve_tool_description_pair_fallback_order(
    description, description_zh, description_en, expected,
):
    assert resolve_tool_description_pair(description, description_zh, description_en) == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("执行本地知识库检索", "zh"),
    ("Search the local knowledge base", "en"),
    ("Search 本地知识库", "zh"),
    ("12345", None),
    ("   ", None),
    (None, None),
    ("日本語の説明", None),
    ("한국어 설명", None),
    ("搜索ツール", None),
])
def test_detect_tool_description_locale(text, expected):
    assert detect_tool_description_locale(text) == expected


def test_tool_info_exposes_all_description_columns():
    fields = ToolInfo.model_fields
    assert "description" in fields
    assert "description_zh" in fields
    assert "description_en" in fields
    assert fields["description"].annotation is not None
