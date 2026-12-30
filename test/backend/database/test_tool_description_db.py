# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Repository, scan, and migration tests for localized tool descriptions."""

import re
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from contracts.agent.tool import resolve_tool_description_pair
from contracts.constants.constants import ASSET_OWNER_TENANT_ID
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


class _ScanQuery:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *args):
        return self

    def all(self):
        return self.rows


class _ScanSession:
    def __init__(self, existing, templates):
        self._queries = [_ScanQuery(existing), _ScanQuery(templates)]
        self.added = []

    def query(self, model):
        return self._queries.pop(0)

    def add(self, obj):
        self.added.append(obj)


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
        / "v2.10.0_merged_migrations.sql"
    )
    source = migration.read_text(encoding="utf-8")
    marker = "-- Source migration: v2.10_022_tool_description_i18n.sql\n"
    return source.split(marker, 1)[1].split("-- Source migration: ", 1)[0]


def test_migration_adds_unbounded_varchar_columns_and_drops_old_table():
    sql = _migration_sql()
    assert "ADD COLUMN IF NOT EXISTS description_zh VARCHAR" in sql
    assert "ADD COLUMN IF NOT EXISTS description_en VARCHAR" in sql
    assert "description_zh VARCHAR(" not in sql
    assert "description_en VARCHAR(" not in sql
    assert "DROP TABLE IF EXISTS nexent.ag_tool_display_text_t" in sql
    assert "INSERT INTO nexent.ag_tool_display_text_t" not in sql


MIGRATION_022_TOOLS = {
    "aidp_search", "analyze_audio", "analyze_image", "analyze_text_file", "analyze_video",
    "create_directory", "create_file", "datamate_search", "deepseek_search", "delete_directory",
    "delete_file", "dify_search", "download_from_s3", "exa_search", "get_email",
    "haotian_search", "idata_search", "ind_aidp_search", "knowledge_base_search", "linkup_search",
    "list_directory", "move_item", "mssql_database", "mysql_database", "parallel_executor",
    "postgres_database", "ragflow_search", "read_file", "search_memory", "send_email",
    "store_memory", "tavily_search", "terminal", "upload_to_s3",
}


def test_migration_022_seeds_fixed_builtin_tools_with_locale_columns():
    sql = _migration_sql()
    seed_names = re.findall(r"^\s*\('([a-z0-9_]+)', '[A-Za-z0-9_]+',", sql, re.MULTILINE)

    assert len(seed_names) == len(set(seed_names)) == len(MIGRATION_022_TOOLS)
    assert set(seed_names) == MIGRATION_022_TOOLS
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


def test_apply_local_scan_descriptions_handles_missing_template_and_blank_zh():
    existing = SimpleNamespace(description="Existing", description_zh=None, description_en="Existing English")

    repository._apply_local_scan_descriptions(existing, None)
    assert (existing.description, existing.description_zh, existing.description_en) == (
        "Existing", None, "Existing English",
    )

    template = SimpleNamespace(description_zh="模板中文", description_en="Template English")
    repository._apply_local_scan_descriptions(existing, template)
    assert existing.description_zh == "模板中文"
    assert existing.description_en == "Existing English"


def test_update_tool_table_updates_other_source_and_applies_builtin_labels(monkeypatch):
    existing = SimpleNamespace(
        name="lc_tool", source="langchain", usage=None, description="Old", description_zh=None,
        description_en=None, labels=["keep"], is_available=True, updated_by="old",
        delete_flag="N", class_name="LcTool", inputs=None, output_type="string", params=[],
        category=None, origin_name=None, tool_id=1, author="tenant",
    )
    scan_existing = SimpleNamespace(
        name="lc_tool", source="langchain", usage=None, description="New protocol", labels=None,
        class_name="LcTool", inputs=None, output_type="string", params=[],
        category=None, origin_name=None, delete_flag="N",
    )
    scan_new = SimpleNamespace(
        name="new_local", source="local", usage=None, description="ignored", labels=None,
        class_name="NewLocalTool", inputs=None, output_type="string", params=[],
        category=None, origin_name=None, delete_flag="N",
    )
    template = SimpleNamespace(name="new_local", description_zh="新工具", description_en="New tool")
    session = _ScanSession([existing], [template])
    created = []

    class _FakeToolInfo:
        delete_flag = "delete_flag"
        author = "author"
        source = "source"

        def __new__(cls, **kwargs):
            created.append(kwargs)
            return SimpleNamespace(**kwargs)

    monkeypatch.setattr(repository, "get_db_session", lambda: nullcontext(session))
    monkeypatch.setattr(repository, "filter_property", lambda data, model: dict(data))
    monkeypatch.setattr(repository, "BUILTIN_LABEL_MAP", {"new_local": ["search"]})
    monkeypatch.setattr(repository, "ToolInfo", _FakeToolInfo)

    repository.update_tool_table_from_scan_tool_list("tenant", "actor", [scan_existing, scan_new])

    assert existing.description == "New protocol"
    assert existing.labels == ["keep"]
    assert existing.is_available is True
    assert existing.updated_by == "actor"
    assert created == [{
        "name": "new_local", "source": "local", "usage": None, "description": None, "labels": ["search"],
        "class_name": "NewLocalTool", "inputs": None, "output_type": "string", "params": [],
        "category": None, "origin_name": None, "delete_flag": "N", "description_zh": "新工具",
        "description_en": "New tool", "created_by": "actor", "updated_by": "actor", "author": "tenant",
        "is_available": True,
    }]


def test_create_or_update_tool_rejects_system_agent(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "management.db.agent.repository", SimpleNamespace(is_system_agent=lambda *_: True),
    )

    with pytest.raises(ValueError, match="System Agent is managed by the platform"):
        repository.create_or_update_tool_by_tool_info(SimpleNamespace(agent_id=1), "tenant", "user")


def test_create_or_update_tool_sets_skill_dependency_flag(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "management.db.agent.repository", SimpleNamespace(is_system_agent=lambda *_: False),
    )
    existing = SimpleNamespace(tool_id=1, is_skill_dependency_only=False, enabled=False)

    class _UpdateSession:
        def query(self, model):
            return _Query(existing)

    monkeypatch.setattr(repository, "get_db_session", lambda *args: nullcontext(_UpdateSession()))
    monkeypatch.setattr(
        repository, "as_dict", lambda obj: {"is_skill_dependency_only": obj.is_skill_dependency_only},
    )

    result = repository.create_or_update_tool_by_tool_info(
        SimpleNamespace(agent_id=1, tool_id=1, enabled=False, params=None), "tenant", "user",
        version_no=1, allow_system=True, is_skill_dependency_only=True,
    )

    assert existing.is_skill_dependency_only is True
    assert result == {"is_skill_dependency_only": True}


def test_query_agent_tools_for_list_empty_short_circuits():
    assert repository.query_agent_tools_for_list([], "tenant") == ([], {})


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
