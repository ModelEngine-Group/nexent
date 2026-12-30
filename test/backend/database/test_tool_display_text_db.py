# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Isolated unit tests for the tool display text repository and model."""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.sql import Insert, Select, Update
from sqlalchemy.sql.elements import TextClause

from management.db.models import ToolDisplayText
from management.db.tool import display_text_repository as repo


def _migration_sql(path):
    """Read the original SQL section from the v2.10 release bundle."""
    text = path.with_name("v2.10.0_merged_migrations.sql").read_text(encoding="utf-8")
    marker = f"-- Source migration: {path.name}\n"
    section = text.split(marker, 1)[1].split("-- Source migration: ", 1)[0]
    return section.split("\n", 1)[1]


class FakeResult:
    def __init__(self, rows=None, inserted_id=None):
        self._rows = list(rows or [])
        self.inserted_primary_key = [inserted_id] if inserted_id is not None else None

    def scalars(self):
        return self

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return list(self._rows)


class FakeSession:
    """Records Core statements in order and serves programmed select results."""

    def __init__(self, select_results=None, inserted_id=100):
        self.calls = []
        self.select_results = list(select_results or [])
        self.inserted_id = inserted_id

    def execute(self, stmt, params=None):
        if isinstance(stmt, TextClause):
            self.calls.append(("lock", params))
            return FakeResult()
        if isinstance(stmt, Select):
            self.calls.append(("select", stmt))
            return self.select_results.pop(0) if self.select_results else FakeResult()
        if isinstance(stmt, Insert):
            self.calls.append(("insert", stmt))
            return FakeResult(inserted_id=self.inserted_id)
        if isinstance(stmt, Update):
            self.calls.append(("update", stmt))
            return FakeResult()
        self.calls.append(("other", stmt))
        return FakeResult()


def _patch_session(monkeypatch, session):
    class _Ctx:
        def __enter__(self):
            return session

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(repo, "get_db_session", lambda: _Ctx())


def _row(**overrides):
    base = dict(
        tool_display_text_id=1,
        tool_id=7,
        tool_name=None,
        locale="zh",
        display_name="名称",
        display_description="描述",
        name_source="manual",
        description_source="manual",
        created_by="user1",
        updated_by="user1",
        delete_flag="N",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _kinds(session):
    return [kind for kind, _ in session.calls]


def test_ensure_single_key_rejects_both_empty_or_both_set():
    with pytest.raises(ValueError):
        repo._ensure_single_key(None, None)
    with pytest.raises(ValueError):
        repo._ensure_single_key(7, "tool")
    repo._ensure_single_key(7, None)
    repo._ensure_single_key(None, "tool")


def test_manual_upsert_inserts_and_locks_first(monkeypatch):
    session = FakeSession(select_results=[FakeResult([]), FakeResult([_row()])])
    _patch_session(monkeypatch, session)

    result = repo.upsert_manual_display_text(
        tool_id=7, locale="zh", display_name="名称", display_description="描述", user_id="user1"
    )

    assert _kinds(session) == ["lock", "select", "insert", "select"]
    assert session.calls[0][1] == {"key": "tool_display_text:7:zh"}
    params = session.calls[2][1].compile().params
    assert params["tool_id"] == 7
    assert params["tool_name"] is None
    assert params["locale"] == "zh"
    assert params["name_source"] == "manual"
    assert params["description_source"] == "manual"
    assert params["created_by"] == "user1"
    assert params["updated_by"] == "user1"
    assert result["tool_id"] == 7


def test_manual_upsert_updates_existing_active_row(monkeypatch):
    existing = _row(tool_display_text_id=5, display_name="旧")
    session = FakeSession(select_results=[FakeResult([existing]), FakeResult([_row(tool_display_text_id=5)])])
    _patch_session(monkeypatch, session)

    repo.upsert_manual_display_text(
        tool_id=7, locale="zh", display_name="新", display_description=None, user_id="user2"
    )

    assert _kinds(session) == ["lock", "select", "update", "select"]
    params = session.calls[2][1].compile().params
    assert params["display_name"] == "新"
    assert params["display_description"] is None
    assert params["name_source"] == "manual"
    assert params["description_source"] == "manual"
    assert params["updated_by"] == "user2"


def test_manual_upsert_clears_fields_with_none(monkeypatch):
    session = FakeSession(select_results=[FakeResult([]), FakeResult([_row(display_name=None, display_description=None)])])
    _patch_session(monkeypatch, session)

    repo.upsert_manual_display_text(
        tool_id=7, locale="en", display_name=None, display_description=None, user_id="user1"
    )

    params = session.calls[2][1].compile().params
    assert params["display_name"] is None
    assert params["display_description"] is None


def test_manual_upsert_description_only_leaves_name_untouched(monkeypatch):
    existing = _row(tool_display_text_id=5, display_name="Protocol", name_source="protocol")
    session = FakeSession(select_results=[FakeResult([existing]), FakeResult([_row(tool_display_text_id=5)])])
    _patch_session(monkeypatch, session)

    repo.upsert_manual_display_text(
        tool_id=7, locale="zh", display_description="新描述", user_id="user2"
    )

    params = session.calls[2][1].compile().params
    assert params["display_description"] == "新描述"
    assert params["description_source"] == "manual"
    assert "display_name" not in params
    assert "name_source" not in params


def test_manual_upsert_after_soft_delete_inserts_new_active_row(monkeypatch):
    # Only a soft-deleted row exists: the active-row select returns nothing, so insert.
    session = FakeSession(select_results=[FakeResult([]), FakeResult([_row(tool_display_text_id=9)])])
    _patch_session(monkeypatch, session)

    repo.upsert_manual_display_text(
        tool_id=7, locale="zh", display_name="名称", display_description=None, user_id="user1"
    )

    assert _kinds(session) == ["lock", "select", "insert", "select"]


def test_protocol_upsert_skips_manual_locale(monkeypatch):
    manual_zh = _row(locale="zh", name_source="manual")
    session = FakeSession(select_results=[FakeResult([manual_zh]), FakeResult([])])
    _patch_session(monkeypatch, session)

    repo.upsert_protocol_display_name(tool_id=7, display_name="Title", user_id="system")

    # zh has a manual row -> skipped; en has none -> inserted.
    assert _kinds(session) == ["lock", "select", "lock", "select", "insert"]
    params = session.calls[4][1].compile().params
    assert params["locale"] == "en"
    assert params["name_source"] == "protocol"
    assert params["display_name"] == "Title"


def test_protocol_upsert_updates_existing_protocol_row(monkeypatch):
    proto_zh = _row(locale="zh", name_source="protocol")
    proto_en = _row(locale="en", name_source="protocol")
    session = FakeSession(select_results=[FakeResult([proto_zh]), FakeResult([proto_en])])
    _patch_session(monkeypatch, session)

    repo.upsert_protocol_display_name(tool_id=7, display_name="New Title", user_id="system")

    assert _kinds(session) == ["lock", "select", "update", "lock", "select", "update"]


def test_protocol_upsert_refreshes_name_when_only_description_manual(monkeypatch):
    row = _row(locale="zh", name_source="protocol", description_source="manual")
    session = FakeSession(select_results=[FakeResult([row]), FakeResult([row])])
    _patch_session(monkeypatch, session)

    repo.upsert_protocol_display_name(tool_id=7, display_name="New Title", user_id="system")

    assert _kinds(session) == ["lock", "select", "update", "lock", "select", "update"]
    params = session.calls[2][1].compile().params
    assert params["display_name"] == "New Title"
    assert params["name_source"] == "protocol"


def test_query_by_tool_ids_single_query_and_empty_short_circuit(monkeypatch):
    rows = [_row(tool_id=7, locale="zh"), _row(tool_id=8, locale="en")]
    session = FakeSession(select_results=[FakeResult(rows)])
    _patch_session(monkeypatch, session)

    result = repo.query_display_text_by_tool_ids([7, 8])

    assert _kinds(session) == ["select"]
    assert {r["tool_id"] for r in result} == {7, 8}
    assert repo.query_display_text_by_tool_ids([]) == []


def test_query_seed_by_names_filters_seed_and_empty(monkeypatch):
    rows = [_row(tool_id=None, tool_name="read_file", name_source="seed", locale="zh")]
    session = FakeSession(select_results=[FakeResult(rows)])
    _patch_session(monkeypatch, session)

    result = repo.query_seed_display_text_by_names(["read_file"])

    assert _kinds(session) == ["select"]
    assert result[0]["tool_name"] == "read_file"
    assert result[0]["name_source"] == "seed"
    assert repo.query_seed_display_text_by_names([]) == []


def test_model_inherits_audit_fields_and_delete_flag_default():
    columns = ToolDisplayText.__table__.columns
    for audit in ("created_by", "create_time", "updated_by", "update_time", "delete_flag"):
        assert audit in columns
    assert columns["delete_flag"].default.arg == "N"
    assert columns["locale"].nullable is False
    assert columns["name_source"].nullable is True
    assert columns["description_source"].nullable is True


def _migration_seed_pairs():
    migration = (
        Path(__file__).resolve().parents[3]
        / "deploy"
        / "sql"
        / "migrations"
        / "v2.10_021_tool_display_text.sql"
    )
    sql = _migration_sql(migration)
    return set(re.findall(r"\(\s*'([^']+)'\s*,\s*'(zh|en)'", sql))


def test_migration_seeds_cover_all_builtin_and_system_managed_tools():
    from contracts.constants.constants import SYSTEM_MANAGED_TOOL_NAMES
    from tools.local.catalog import get_local_tools_classes

    required_names = {getattr(cls, "name") for cls in get_local_tools_classes()}
    required_names |= set(SYSTEM_MANAGED_TOOL_NAMES)

    seed_pairs = _migration_seed_pairs()
    seeded_names = {name for name, _ in seed_pairs}
    missing = required_names - seeded_names
    assert not missing, f"built-in tools missing display seeds: {sorted(missing)}"

    for name in required_names:
        assert (name, "zh") in seed_pairs, f"{name} missing zh seed"
        assert (name, "en") in seed_pairs, f"{name} missing en seed"


def test_migration_seed_insert_is_idempotent_guard():
    migration = (
        Path(__file__).resolve().parents[3]
        / "deploy"
        / "sql"
        / "migrations"
        / "v2.10_021_tool_display_text.sql"
    )
    sql = _migration_sql(migration)
    assert "WHERE NOT EXISTS" in sql
    assert "ON CONFLICT" not in sql
    assert "'seed'" in sql
