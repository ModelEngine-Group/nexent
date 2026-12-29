# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Repository, scan, and migration tests for localized tool descriptions."""

import re
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from contracts.agent.tool import resolve_tool_description_pair
from contracts.constants.constants import ASSET_OWNER_TENANT_ID, SYSTEM_MANAGED_TOOL_NAMES
from management.db.models import ToolInfo
from management.db.tool import repository


class _Query:
    def __init__(self, tool):
        self.tool = tool

    def filter(self, *args):
        return self

    def first(self):
        return self.tool


class _Session:
    def __init__(self, tool=None, rows=None):
        self.tool = tool
        self.rows = rows or []
        self.flushed = False

    def query(self, model):
        return _Query(self.tool)

    def flush(self):
        self.flushed = True

    def execute(self, statement):
        return self

    def mappings(self):
        return self

    def all(self):
        return self.rows


def test_orm_description_columns_keep_2048_length_contract():
    columns = ToolInfo.__table__.columns
    for name in ("description", "description_zh", "description_en"):
        assert columns[name].type.length == 2048


def _migration_sql() -> str:
    migration = (
        Path(__file__).resolve().parents[3]
        / "deploy"
        / "sql"
        / "migrations"
        / "v2.10_022_tool_description_i18n.sql"
    )
    return migration.read_text(encoding="utf-8")


def test_migration_adds_unbounded_varchar_columns_and_drops_old_table():
    sql = _migration_sql()
    assert "ADD COLUMN IF NOT EXISTS description_zh VARCHAR" in sql
    assert "ADD COLUMN IF NOT EXISTS description_en VARCHAR" in sql
    assert "description_zh VARCHAR(" not in sql
    assert "description_en VARCHAR(" not in sql
    assert "DROP TABLE IF EXISTS nexent.ag_tool_display_text_t" in sql
    assert "INSERT INTO nexent.ag_tool_display_text_t" not in sql


def test_migration_seeds_every_builtin_tool_with_locale_columns():
    from tools.local.catalog import get_local_tools_classes

    sql = _migration_sql()
    seed_names = re.findall(r"^\s*\('([a-z0-9_]+)', '[A-Za-z0-9_]+',", sql, re.M)
    required = {getattr(cls, "name") for cls in get_local_tools_classes()}
    required |= set(SYSTEM_MANAGED_TOOL_NAMES) | {"knowledge_base_search"}

    assert len(seed_names) == len(set(seed_names))
    assert required <= set(seed_names)
    assert "description_zh, description_en" in sql
    assert "'asset_owner_tenant_id'" in sql


@pytest.mark.parametrize(("text", "expected"), [
    ("执行本地知识库检索", {"description": None, "description_zh": "执行本地知识库检索", "description_en": None}),
    ("Search the local knowledge base", {"description": None, "description_zh": None, "description_en": "Search the local knowledge base"}),
    ("12345", {"description": "12345", "description_zh": None, "description_en": None}),
    ("", {"description": None, "description_zh": None, "description_en": None}),
])
def test_set_new_mcp_descriptions_splits_locale_or_keeps_legacy(text, expected):
    values = {"description": text}
    repository._set_new_mcp_descriptions(values)
    assert values == expected


@pytest.mark.parametrize(("initial", "protocol", "expected"), [
    (
        {"description": "Old protocol", "description_zh": "旧中文", "description_en": "Old protocol"},
        "New protocol",
        {"description": "New protocol", "description_zh": "旧中文", "description_en": "Old protocol"},
    ),
    (
        {"description": None, "description_zh": None, "description_en": None},
        "新的中文协议描述",
        {"description": None, "description_zh": "新的中文协议描述", "description_en": None},
    ),
    (
        {"description": None, "description_zh": "旧中文", "description_en": None},
        "新的中文协议描述",
        {"description": "新的中文协议描述", "description_zh": "旧中文", "description_en": None},
    ),
    (
        {"description": None, "description_zh": None, "description_en": "Same text"},
        "Same text",
        {"description": None, "description_zh": None, "description_en": "Same text"},
    ),
    (
        {"description": "Same text", "description_zh": None, "description_en": None},
        "Same text",
        {"description": "Same text", "description_zh": None, "description_en": None},
    ),
    (
        {"description": None, "description_zh": "旧中文", "description_en": None},
        "   ",
        {"description": None, "description_zh": "旧中文", "description_en": None},
    ),
    (
        {"description": "   ", "description_zh": None, "description_en": None},
        "New protocol",
        {"description": None, "description_zh": None, "description_en": "New protocol"},
    ),
    (
        {"description": "   ", "description_zh": "旧中文", "description_en": None},
        "New protocol",
        {"description": None, "description_zh": "旧中文", "description_en": "New protocol"},
    ),
    (
        {"description": "   ", "description_zh": "旧中文", "description_en": "Existing English"},
        "New protocol",
        {"description": "New protocol", "description_zh": "旧中文", "description_en": "Existing English"},
    ),
])
def test_apply_mcp_scan_descriptions_tracks_protocol_drift(initial, protocol, expected):
    tool = SimpleNamespace(**initial)
    repository._apply_mcp_scan_descriptions(tool, protocol)
    assert {
        "description": tool.description,
        "description_zh": tool.description_zh,
        "description_en": tool.description_en,
    } == expected


def test_apply_local_scan_descriptions_preserves_db_values_and_fills_blanks():
    template = SimpleNamespace(description_zh="模板中文", description_en="Template English")
    existing = SimpleNamespace(description="Existing", description_zh="已有中文", description_en=None)

    repository._apply_local_scan_descriptions(existing, template)

    assert existing.description == "Existing"
    assert existing.description_zh == "已有中文"
    assert existing.description_en == "Template English"


def test_update_tool_localized_description_writes_selected_column(monkeypatch):
    tool = SimpleNamespace(
        description="legacy", description_zh="旧中文", description_en="Old English", updated_by="old",
    )
    session = _Session(tool=tool)
    monkeypatch.setattr(repository, "get_db_session", lambda: nullcontext(session))

    assert repository.update_tool_localized_description(
        tool_id=7, tenant_id="tenant", locale="zh", description="新中文", user_id="user",
    )

    assert (tool.description, tool.description_zh, tool.description_en) == ("legacy", "新中文", "Old English")
    assert tool.updated_by == "user"
    assert session.flushed is True


def test_update_tool_localized_description_rejects_unknown_locale_and_missing_row(monkeypatch):
    with pytest.raises(ValueError, match="Unsupported description locale"):
        repository.update_tool_localized_description(
            tool_id=7, tenant_id="tenant", locale="fr", description="x", user_id="user",
        )
    monkeypatch.setattr(repository, "get_db_session", lambda: nullcontext(_Session(tool=None)))
    assert repository.update_tool_localized_description(
        tool_id=7, tenant_id="tenant", locale="en", description="x", user_id="user",
    ) is False


def test_read_local_tool_descriptions_merges_tenant_over_asset_owner_fields(monkeypatch):
    rows = [
        {
            "name": "read_file", "author": ASSET_OWNER_TENANT_ID,
            "description": None, "description_zh": "读取文件", "description_en": "Read file",
        },
        {
            "name": "read_file", "author": "tenant",
            "description": None, "description_zh": "租户中文", "description_en": None,
        },
        {
            "name": "send_email", "author": ASSET_OWNER_TENANT_ID,
            "description": None, "description_zh": "发送邮件", "description_en": "Send email",
        },
        {
            "name": "send_email", "author": "tenant",
            "description": None, "description_zh": None, "description_en": None,
        },
    ]
    session = _Session(rows=rows)
    monkeypatch.setattr("infrastructure.rdb.client.get_db_session", lambda: nullcontext(session))

    from infrastructure.rdb.local_tool_records import read_local_tool_descriptions

    result = read_local_tool_descriptions("tenant", ["read_file", "send_email"])

    assert result["read_file"] == ("Read file", "租户中文")
    assert result["send_email"] == ("Send email", "发送邮件")
    assert result["send_email"] == resolve_tool_description_pair(None, "发送邮件", "Send email")


def test_read_local_tool_descriptions_empty_names_short_circuits():
    from infrastructure.rdb.local_tool_records import read_local_tool_descriptions

    assert read_local_tool_descriptions("tenant", []) == {}
