# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Validation boundaries for tool display text request/response contracts."""

import pytest
from pydantic import ValidationError

from contracts.agent.tool import ToolDisplayTextEntry, ToolDisplayTextUpdateRequest


def test_valid_update_request():
    request = ToolDisplayTextUpdateRequest(
        tool_id=1, locale="zh", display_name="名称", display_description="描述"
    )
    assert request.locale == "zh"
    assert request.display_name == "名称"


@pytest.mark.parametrize("locale", ["fr", "zh-CN", "", "ZH"])
def test_invalid_locale_rejected(locale):
    with pytest.raises(ValidationError):
        ToolDisplayTextUpdateRequest(tool_id=1, locale=locale)


def test_overlong_display_name_rejected():
    with pytest.raises(ValidationError):
        ToolDisplayTextUpdateRequest(tool_id=1, locale="en", display_name="x" * 101)


def test_overlong_display_description_rejected():
    with pytest.raises(ValidationError):
        ToolDisplayTextUpdateRequest(tool_id=1, locale="en", display_description="x" * 501)


def test_boundary_lengths_accepted():
    request = ToolDisplayTextUpdateRequest(
        tool_id=1, locale="en", display_name="x" * 100, display_description="y" * 500
    )
    assert len(request.display_name) == 100
    assert len(request.display_description) == 500


def test_whitespace_only_allowed_at_contract_layer():
    # The service layer normalizes whitespace-only values to a clear; the contract accepts them.
    request = ToolDisplayTextUpdateRequest(tool_id=1, locale="zh", display_name="   ")
    assert request.display_name == "   "


def test_invalid_tool_id_rejected():
    with pytest.raises(ValidationError):
        ToolDisplayTextUpdateRequest(tool_id=0, locale="zh")


def test_entry_enforces_lengths():
    with pytest.raises(ValidationError):
        ToolDisplayTextEntry(display_name="x" * 101)
    entry = ToolDisplayTextEntry(display_name=None, display_description=None)
    assert entry.display_name is None
