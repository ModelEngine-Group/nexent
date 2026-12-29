# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for MCP tool description editing and editability flags."""

import pytest

from contracts.errors.exceptions import ForbiddenError, NotFoundException
from management.services.tool import description as service
from permission.authorization.grants import GrantAction


def _mcp_record(name="svc", mcp_id=1, config_json=None):
    return {"mcp_id": mcp_id, "mcp_name": name, "config_json": config_json or {}}


def _patch_visible(monkeypatch, records, grants):
    monkeypatch.setattr(
        "management.services.mcp.service.load_visible_mcp_records",
        lambda tenant_id, user_id: (records, grants),
    )
    monkeypatch.setattr(
        "management.db.mcp.remote.get_mcp_records_by_tenant",
        lambda tenant_id: records,
    )


def test_normalize_whitespace_only_to_none():
    assert service._normalize(None) is None
    assert service._normalize("   ") is None
    assert service._normalize("  text  ") == "text"


def test_compute_editable_usages_requires_edit_grant(monkeypatch):
    records = [
        _mcp_record("editable", mcp_id=1),
        _mcp_record("read_only", mcp_id=2),
        _mcp_record("openapi", mcp_id=3, config_json={"openapi": {}}),
        _mcp_record("outer-apis", mcp_id=4),
    ]
    grants = {
        1: GrantAction.EDIT,
        2: GrantAction.VIEW,
        3: GrantAction.EDIT,
        4: GrantAction.EDIT,
    }
    _patch_visible(monkeypatch, records, grants)

    assert service.compute_editable_usages("tenant", "user") == {"editable"}


def test_compute_editable_usages_without_user_is_empty():
    assert service.compute_editable_usages("tenant", None) == set()


def test_compute_editable_usages_rejects_ambiguous_duplicate_names(monkeypatch):
    records = [
        _mcp_record("dup", mcp_id=1),
        _mcp_record("dup", mcp_id=2),
        _mcp_record("both_editable", mcp_id=3),
        _mcp_record("both_editable", mcp_id=4),
    ]
    grants = {
        1: GrantAction.EDIT,
        2: GrantAction.VIEW,
        3: GrantAction.EDIT,
        4: GrantAction.EDIT,
    }
    _patch_visible(monkeypatch, records, grants)

    assert service.compute_editable_usages("tenant", "user") == {"both_editable"}


def test_compute_editable_usages_rejects_duplicate_with_hidden_record(monkeypatch):
    visible = [_mcp_record("dup", mcp_id=1), _mcp_record("unique", mcp_id=2)]
    all_records = [*visible, _mcp_record("dup", mcp_id=3)]
    grants = {1: GrantAction.EDIT, 2: GrantAction.EDIT}
    _patch_visible(monkeypatch, visible, grants)
    monkeypatch.setattr(
        "management.db.mcp.remote.get_mcp_records_by_tenant",
        lambda tenant_id: all_records,
    )

    assert service.compute_editable_usages("tenant", "user") == {"unique"}


@pytest.mark.parametrize(("tool", "editable_usages", "expected"), [
    ({"source": "local", "usage": None}, {"svc"}, False),
    ({"source": "mcp", "usage": None}, {"svc"}, False),
    ({"source": "mcp", "usage": ""}, {"svc"}, False),
    ({"source": "mcp", "usage": "outer-apis"}, {"outer-apis"}, False),
    ({"source": "mcp", "usage": "svc"}, {"svc"}, True),
    ({"source": "mcp", "usage": "other"}, {"svc"}, False),
])
def test_is_tool_editable(tool, editable_usages, expected):
    assert service.is_tool_editable(tool, editable_usages) is expected


def test_attach_description_editable_short_circuits_without_mcp(monkeypatch):
    called = []
    monkeypatch.setattr(service, "compute_editable_usages", lambda *a: called.append(1) or set())
    tools = [{"source": "local", "usage": None}]

    service.attach_description_editable(tools, "tenant", "user")

    assert called == []
    assert tools[0]["description_editable"] is False


def test_enrich_mcp_tools_regular_match_copies_persisted_descriptions(monkeypatch):
    monkeypatch.setattr(
        service, "get_mcp_record_by_id_and_tenant",
        lambda **kwargs: {"mcp_name": "svc", "config_json": {}},
    )
    monkeypatch.setattr(
        service, "query_tools_by_source_and_usage",
        lambda tenant, source, usage: [{
            "name": "tool_a", "tool_id": 11, "description": "legacy",
            "description_zh": "中文", "description_en": "English",
        }],
    )
    _patch_visible(monkeypatch, [_mcp_record()], {1: GrantAction.EDIT})
    tools = [
        {"name": "tool_a", "description": "live description"},
        {"name": "tool_b", "description": "live description"},
    ]

    service.enrich_mcp_tools(tools, tenant_id="tenant", user_id="user", mcp_id=1)

    assert tools[0]["tool_id"] == 11
    assert tools[0]["description"] == "legacy"
    assert tools[0]["description_zh"] == "中文"
    assert tools[0]["description_en"] == "English"
    assert tools[0]["source"] == "mcp"
    assert tools[0]["usage"] == "svc"
    assert tools[0]["description_editable"] is True
    assert tools[1]["tool_id"] is None
    assert tools[1]["description"] == "live description"
    assert tools[1]["description_zh"] is None
    assert tools[1]["description_en"] is None
    assert tools[1]["description_editable"] is True


def test_enrich_mcp_tools_openapi_type_is_not_editable(monkeypatch):
    monkeypatch.setattr(
        service, "get_mcp_record_by_id_and_tenant",
        lambda **kwargs: {"mcp_name": "api_svc", "config_json": {"openapi": {}}},
    )
    calls = []
    monkeypatch.setattr(
        service, "query_tools_by_source_and_usage",
        lambda tenant, source, usage: calls.append(usage) or [{
            "name": "op", "tool_id": 12, "description": None,
            "description_zh": None, "description_en": "OpenAPI operation",
        }],
    )
    _patch_visible(monkeypatch, [_mcp_record("api_svc")], {1: GrantAction.EDIT})
    tools = [{"name": "op", "description": ""}]

    service.enrich_mcp_tools(tools, tenant_id="tenant", user_id="user", mcp_id=1)

    assert calls == ["outer-apis"]
    assert tools[0]["tool_id"] == 12
    assert tools[0]["usage"] == "outer-apis"
    assert tools[0]["description_en"] == "OpenAPI operation"
    assert tools[0]["description_editable"] is False


def test_enrich_mcp_tools_missing_record_clears_editability(monkeypatch):
    monkeypatch.setattr(service, "get_mcp_record_by_id_and_tenant", lambda **kwargs: None)
    tools = [{"name": "x", "description": "live"}]

    service.enrich_mcp_tools(tools, tenant_id="tenant", user_id="user", mcp_id=1)

    assert tools[0]["tool_id"] is None
    assert tools[0]["description"] == "live"
    assert tools[0]["description_zh"] is None
    assert tools[0]["description_en"] is None
    assert tools[0]["description_editable"] is False


def _tool_row(source="mcp", usage="svc", author="tenant", tool_id=7):
    return {
        "tool_id": tool_id, "name": "tool_a", "source": source, "usage": usage,
        "author": author, "description": None, "description_zh": None, "description_en": None,
    }


def test_update_cross_tenant_not_found(monkeypatch):
    monkeypatch.setattr(service, "query_tools_by_ids", lambda ids: [_tool_row(author="other")])
    with pytest.raises(NotFoundException):
        service.update_tool_description(
            tool_id=7, locale="zh", description="x", tenant_id="tenant", user_id="user",
        )


@pytest.mark.parametrize("tool", [
    _tool_row(source="local", usage=None),
    _tool_row(usage="outer-apis"),
])
def test_update_non_mcp_or_openapi_forbidden(monkeypatch, tool):
    monkeypatch.setattr(service, "query_tools_by_ids", lambda ids: [tool])
    with pytest.raises(ForbiddenError):
        service.update_tool_description(
            tool_id=7, locale="zh", description="x", tenant_id="tenant", user_id="user",
        )


def test_update_without_mcp_edit_grant_forbidden(monkeypatch):
    monkeypatch.setattr(service, "query_tools_by_ids", lambda ids: [_tool_row()])
    monkeypatch.setattr(service, "compute_editable_usages", lambda tenant, user: set())
    with pytest.raises(ForbiddenError):
        service.update_tool_description(
            tool_id=7, locale="zh", description="x", tenant_id="tenant", user_id="user",
        )


@pytest.mark.parametrize(("submitted", "normalized"), [
    ("  新描述  ", "新描述"),
    ("   ", None),
    (None, None),
])
def test_update_success_normalizes_and_returns_all_descriptions(monkeypatch, submitted, normalized):
    before = _tool_row()
    after = {
        **before,
        "description": "legacy",
        "description_zh": normalized if normalized is not None else "existing zh",
        "description_en": "existing en",
    }
    responses = [[before], [after]]
    captured = {}
    monkeypatch.setattr(service, "query_tools_by_ids", lambda ids: responses.pop(0))
    monkeypatch.setattr(service, "compute_editable_usages", lambda tenant, user: {"svc"})
    monkeypatch.setattr(
        service, "update_tool_localized_description",
        lambda **kwargs: captured.update(kwargs) or True,
    )

    result = service.update_tool_description(
        tool_id=7, locale="zh", description=submitted, tenant_id="tenant", user_id="user",
    )

    assert captured == {
        "tool_id": 7, "tenant_id": "tenant", "locale": "zh",
        "description": normalized, "user_id": "user",
    }
    assert result == {
        "tool_id": 7,
        "description": "legacy",
        "description_zh": after["description_zh"],
        "description_en": "existing en",
        "description_editable": True,
    }


def test_update_raises_when_repository_write_misses_row(monkeypatch):
    monkeypatch.setattr(service, "query_tools_by_ids", lambda ids: [_tool_row()])
    monkeypatch.setattr(service, "compute_editable_usages", lambda tenant, user: {"svc"})
    monkeypatch.setattr(service, "update_tool_localized_description", lambda **kwargs: False)

    with pytest.raises(NotFoundException):
        service.update_tool_description(
            tool_id=7, locale="zh", description="x", tenant_id="tenant", user_id="user",
        )


@pytest.mark.parametrize("updated_rows", [[], [_tool_row(author="other")]])
def test_update_raises_when_reloaded_row_is_missing_or_foreign(monkeypatch, updated_rows):
    responses = [[_tool_row()], updated_rows]
    monkeypatch.setattr(service, "query_tools_by_ids", lambda ids: responses.pop(0))
    monkeypatch.setattr(service, "compute_editable_usages", lambda tenant, user: {"svc"})
    monkeypatch.setattr(service, "update_tool_localized_description", lambda **kwargs: True)

    with pytest.raises(NotFoundException):
        service.update_tool_description(
            tool_id=7, locale="zh", description="x", tenant_id="tenant", user_id="user",
        )
