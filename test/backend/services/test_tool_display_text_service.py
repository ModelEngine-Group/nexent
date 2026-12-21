# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for the tool display text service layer."""

from types import SimpleNamespace

import pytest

from contracts.constants.constants import SYSTEM_MANAGED_TOOL_NAMES
from contracts.errors.exceptions import ForbiddenError, NotFoundException
from management.services.tool import display_text as dt


def _row(source, name=None, desc=None, locale="zh", tool_id=7, tool_name=None):
    return {
        "tool_id": tool_id,
        "tool_name": tool_name,
        "locale": locale,
        "display_name": name,
        "display_description": desc,
        "name_source": source,
        "description_source": source,
    }


def test_resolve_manual_wins_over_seed_and_protocol():
    tenant = {"zh": _row("manual", name="人工", desc="人工描述")}
    seed = {"zh": _row("seed", name="种子", desc="种子描述", tool_id=None, tool_name="t")}
    pack = dt._resolve_pack(tenant, seed)
    assert pack["zh"]["display_name"] == "人工"
    assert pack["zh"]["display_description"] == "人工描述"


def test_resolve_seed_when_no_manual():
    seed = {"zh": _row("seed", name="种子", desc="种子描述", tool_id=None, tool_name="t")}
    pack = dt._resolve_pack({}, seed)
    assert pack["zh"]["display_name"] == "种子"


def test_resolve_protocol_when_no_manual_or_seed():
    tenant = {"en": _row("protocol", name="Title", locale="en")}
    pack = dt._resolve_pack(tenant, {})
    assert pack["en"]["display_name"] == "Title"
    assert pack["en"]["display_description"] is None


def test_resolve_description_only_manual_keeps_protocol_name():
    # Only the description was manually edited; the name stays protocol-sourced
    # so a later scan can still refresh it.
    tenant = {"zh": {
        "tool_id": 7, "locale": "zh", "display_name": "Protocol Title",
        "display_description": "人工描述", "name_source": "protocol",
        "description_source": "manual",
    }}
    pack = dt._resolve_pack(tenant, {})
    assert pack["zh"]["display_name"] == "Protocol Title"
    assert pack["zh"]["display_description"] == "人工描述"


def test_resolve_empty_and_whitespace_treated_as_absent():
    tenant = {"zh": _row("manual", name="   ", desc="")}
    seed = {"zh": _row("seed", name="种子", desc="种子描述", tool_id=None, tool_name="t")}
    pack = dt._resolve_pack(tenant, seed)
    assert pack["zh"]["display_name"] == "种子"
    assert pack["zh"]["display_description"] == "种子描述"


def test_resolve_none_when_no_sources():
    pack = dt._resolve_pack({}, {})
    assert pack["zh"] == {"display_name": None, "display_description": None}
    assert pack["en"] == {"display_name": None, "display_description": None}


def test_attach_display_text_seed_only_for_local(monkeypatch):
    tools = [
        {"tool_id": 1, "name": "read_file", "source": "local"},
        {"tool_id": 2, "name": "read_file", "source": "mcp"},
    ]
    monkeypatch.setattr(dt, "query_display_text_by_tool_ids", lambda ids: [])
    monkeypatch.setattr(
        dt, "query_seed_display_text_by_names",
        lambda names: [_row("seed", name="读取文件", desc="d", tool_id=None, tool_name="read_file")],
    )
    dt.attach_display_text(tools)
    assert tools[0]["display_text"]["zh"]["display_name"] == "读取文件"
    # Same-named MCP tool must not pick up the local seed.
    assert tools[1]["display_text"]["zh"]["display_name"] is None


def _record(name, created_by="owner", group_ids=None, ingroup="READ_ONLY"):
    return {"mcp_name": name, "created_by": created_by, "group_ids": group_ids, "ingroup_permission": ingroup}


def _patch_perms(monkeypatch, records, groups, can_edit_all=False):
    monkeypatch.setattr("management.services.mcp.service.list_visible_mcp_records", lambda t, u: (records, groups))
    monkeypatch.setattr(dt, "get_user_tenant_by_user_id", lambda u: {})
    monkeypatch.setattr(dt, "roles_from_record", lambda r: [])
    monkeypatch.setattr(dt, "has_any_role", lambda roles, allowed: can_edit_all)


def test_editable_creator(monkeypatch):
    _patch_perms(monkeypatch, [_record("svc", created_by="user1")], [])
    assert dt.compute_editable_usages("t", "user1") == {"svc"}


def test_editable_public_mcp_any_user(monkeypatch):
    _patch_perms(monkeypatch, [_record("svc", created_by="other", group_ids=None)], [])
    assert dt.compute_editable_usages("t", "user1") == {"svc"}


def test_editable_group_edit(monkeypatch):
    _patch_perms(monkeypatch, [_record("svc", created_by="other", group_ids="5", ingroup="EDIT")], ["5"])
    assert dt.compute_editable_usages("t", "user1") == {"svc"}


def test_not_editable_group_read_only(monkeypatch):
    _patch_perms(monkeypatch, [_record("svc", created_by="other", group_ids="5", ingroup="READ_ONLY")], ["5"])
    assert dt.compute_editable_usages("t", "user1") == set()


def test_not_editable_non_member(monkeypatch):
    _patch_perms(monkeypatch, [_record("svc", created_by="other", group_ids="5", ingroup="EDIT")], ["9"])
    assert dt.compute_editable_usages("t", "user1") == set()


def test_editable_can_edit_all(monkeypatch):
    _patch_perms(monkeypatch, [_record("svc", created_by="other", group_ids="5")], [], can_edit_all=True)
    assert dt.compute_editable_usages("t", "user1") == {"svc"}


def test_editable_excludes_outer_apis(monkeypatch):
    _patch_perms(monkeypatch, [_record("outer-apis", created_by="user1")], [])
    assert dt.compute_editable_usages("t", "user1") == set()


def test_editable_no_user():
    assert dt.compute_editable_usages("t", None) == set()


@pytest.mark.parametrize("tool,expected", [
    ({"source": "local", "usage": None}, False),
    ({"source": "mcp", "usage": "outer-apis"}, False),
    ({"source": "mcp", "usage": "svc"}, True),
    ({"source": "mcp", "usage": "other"}, False),
])
def test_is_tool_editable(tool, expected):
    assert dt.is_tool_editable(tool, {"svc"}) is expected


def test_attach_editable_short_circuit_without_mcp(monkeypatch):
    called = []
    monkeypatch.setattr(dt, "compute_editable_usages", lambda *a: called.append(1) or set())
    tools = [{"source": "local", "usage": None}]
    dt.attach_editable_flags(tools, "t", "user1")
    assert called == []
    assert tools[0]["display_text_editable"] is False


def test_get_managed_display_text_covers_system_tools(monkeypatch):
    rows = [
        _row("seed", name="并行执行", desc="d", tool_id=None, tool_name="parallel_executor"),
        _row("seed", name="Parallel", desc="d", locale="en", tool_id=None, tool_name="parallel_executor"),
    ]
    monkeypatch.setattr(dt, "query_seed_display_text_by_names", lambda names: rows)
    result = dt.get_managed_display_text()
    assert set(result.keys()) == set(SYSTEM_MANAGED_TOOL_NAMES)
    assert result["parallel_executor"]["zh"]["display_name"] == "并行执行"
    assert result["store_memory"]["zh"]["display_name"] is None


def test_enrich_mcp_tools_regular_match(monkeypatch):
    monkeypatch.setattr(dt, "get_mcp_record_by_id_and_tenant", lambda **k: {"mcp_name": "svc", "config_json": {}})
    monkeypatch.setattr(dt, "query_tools_by_source_and_usage", lambda t, s, u: [{"name": "tool_a", "tool_id": 11}])
    monkeypatch.setattr(dt, "compute_editable_usages", lambda t, u: {"svc"})
    monkeypatch.setattr(dt, "query_display_text_by_tool_ids", lambda ids: [])
    monkeypatch.setattr(dt, "query_seed_display_text_by_names", lambda names: [])
    tools = [{"name": "tool_a", "description": "d"}, {"name": "tool_b", "description": "d"}]
    dt.enrich_mcp_tools(tools, tenant_id="t", user_id="user1", mcp_id=1)
    assert tools[0]["tool_id"] == 11
    assert tools[0]["display_text_editable"] is True
    assert tools[1]["tool_id"] is None
    assert tools[1]["display_text_editable"] is True  # editable service, but not persisted yet


def test_enrich_mcp_tools_api_type_not_editable(monkeypatch):
    monkeypatch.setattr(dt, "get_mcp_record_by_id_and_tenant", lambda **k: {"mcp_name": "api_svc", "config_json": {"openapi": {}}})
    monkeypatch.setattr(dt, "query_tools_by_source_and_usage", lambda t, s, u: [{"name": "op", "tool_id": 12}] if u == "outer-apis" else [])
    monkeypatch.setattr(dt, "query_display_text_by_tool_ids", lambda ids: [])
    monkeypatch.setattr(dt, "query_seed_display_text_by_names", lambda names: [])
    tools = [{"name": "op", "description": ""}]
    dt.enrich_mcp_tools(tools, tenant_id="t", user_id="user1", mcp_id=1)
    assert tools[0]["tool_id"] == 12
    assert tools[0]["usage"] == "outer-apis"
    assert tools[0]["display_text_editable"] is False


def test_enrich_mcp_tools_missing_record(monkeypatch):
    monkeypatch.setattr(dt, "get_mcp_record_by_id_and_tenant", lambda **k: None)
    tools = [{"name": "x"}]
    dt.enrich_mcp_tools(tools, tenant_id="t", user_id="user1", mcp_id=1)
    assert tools[0]["tool_id"] is None
    assert tools[0]["display_text_editable"] is False


def _tool_row(source="mcp", usage="svc", author="t", tool_id=7, name="tool_a"):
    return {"tool_id": tool_id, "name": name, "source": source, "usage": usage, "author": author}


def test_update_cross_tenant_not_found(monkeypatch):
    monkeypatch.setattr(dt, "query_tools_by_ids", lambda ids: [_tool_row(author="other")])
    with pytest.raises(NotFoundException):
        dt.update_display_text(tool_id=7, locale="zh", display_name="x", display_description=None, tenant_id="t", user_id="u")


def test_update_non_mcp_forbidden(monkeypatch):
    monkeypatch.setattr(dt, "query_tools_by_ids", lambda ids: [_tool_row(source="local", usage=None)])
    with pytest.raises(ForbiddenError):
        dt.update_display_text(tool_id=7, locale="zh", display_name="x", display_description=None, tenant_id="t", user_id="u")


def test_update_outer_apis_forbidden(monkeypatch):
    monkeypatch.setattr(dt, "query_tools_by_ids", lambda ids: [_tool_row(usage="outer-apis")])
    with pytest.raises(ForbiddenError):
        dt.update_display_text(tool_id=7, locale="zh", display_name="x", display_description=None, tenant_id="t", user_id="u")


def test_update_no_permission_forbidden(monkeypatch):
    monkeypatch.setattr(dt, "query_tools_by_ids", lambda ids: [_tool_row()])
    monkeypatch.setattr(dt, "compute_editable_usages", lambda t, u: set())
    with pytest.raises(ForbiddenError):
        dt.update_display_text(tool_id=7, locale="zh", display_name="x", display_description=None, tenant_id="t", user_id="u")


def test_update_success_normalizes_and_upserts(monkeypatch):
    monkeypatch.setattr(dt, "query_tools_by_ids", lambda ids: [_tool_row()])
    monkeypatch.setattr(dt, "compute_editable_usages", lambda t, u: {"svc"})
    captured = {}
    monkeypatch.setattr(dt, "upsert_manual_display_text", lambda **k: captured.update(k))
    monkeypatch.setattr(dt, "query_display_text_by_tool_ids", lambda ids: [_row("manual", name="新名", desc="新描述")])
    monkeypatch.setattr(dt, "query_seed_display_text_by_names", lambda names: [])
    pack = dt.update_display_text(tool_id=7, locale="zh", display_name="  新名  ", display_description="   ", tenant_id="t", user_id="u")
    assert captured["display_name"] == "新名"
    assert captured["display_description"] is None  # whitespace-only cleared
    assert captured["user_id"] == "u"
    assert pack["zh"]["display_name"] == "新名"


def test_capture_protocol_titles_writes_matched(monkeypatch):
    monkeypatch.setattr(dt, "query_tools_by_source_and_usage", lambda t, s, u: [{"name": "a", "tool_id": 1}, {"name": "b", "tool_id": 2}])
    calls = []
    monkeypatch.setattr(dt, "upsert_protocol_display_name", lambda **k: calls.append(k))
    mcp_tools = [
        SimpleNamespace(name="a", usage="svc", protocol_title="Title A"),
        SimpleNamespace(name="b", usage="svc", protocol_title=None),
    ]
    dt.capture_protocol_titles(mcp_tools, "t", "system")
    assert calls == [{"tool_id": 1, "display_name": "Title A", "user_id": "system"}]


def test_update_success_none_values_normalize_to_none(monkeypatch):
    monkeypatch.setattr(dt, "query_tools_by_ids", lambda ids: [_tool_row()])
    monkeypatch.setattr(dt, "compute_editable_usages", lambda t, u: {"svc"})
    captured = {}
    monkeypatch.setattr(dt, "upsert_manual_display_text", lambda **k: captured.update(k))
    monkeypatch.setattr(dt, "query_display_text_by_tool_ids", lambda ids: [_row("manual", name=None, desc=None)])
    monkeypatch.setattr(dt, "query_seed_display_text_by_names", lambda names: [])
    pack = dt.update_display_text(tool_id=7, locale="zh", display_name=None, display_description=None, tenant_id="t", user_id="u")
    assert captured["display_name"] is None
    assert captured["display_description"] is None
    assert pack["zh"]["display_name"] is None


def test_update_description_only_leaves_name_unset(monkeypatch):
    monkeypatch.setattr(dt, "query_tools_by_ids", lambda ids: [_tool_row()])
    monkeypatch.setattr(dt, "compute_editable_usages", lambda t, u: {"svc"})
    captured = {}
    monkeypatch.setattr(dt, "upsert_manual_display_text", lambda **k: captured.update(k))
    monkeypatch.setattr(dt, "query_display_text_by_tool_ids", lambda ids: [])
    monkeypatch.setattr(dt, "query_seed_display_text_by_names", lambda names: [])
    dt.update_display_text(tool_id=7, locale="zh", display_description="新描述", tenant_id="t", user_id="u")
    assert captured["display_name"] is dt.UNSET
    assert captured["display_description"] == "新描述"


def test_capture_protocol_titles_skips_empty_usage(monkeypatch):
    monkeypatch.setattr(dt, "query_tools_by_source_and_usage", lambda t, s, u: [{"name": "a", "tool_id": 1}])
    calls = []
    monkeypatch.setattr(dt, "upsert_protocol_display_name", lambda **k: calls.append(k))
    mcp_tools = [SimpleNamespace(name="a", usage=None, protocol_title="Title A")]
    dt.capture_protocol_titles(mcp_tools, "t", "system")
    assert calls == []
