# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from contextlib import contextmanager
from types import SimpleNamespace

from management.services.automation import agent_identity as agent_identity_adapter


def _stub_session(monkeypatch, rows):
    class FakeResult:
        def all(self):
            return rows

    class FakeSession:
        def execute(self, statement):
            return FakeResult()

    @contextmanager
    def fake_get_db_session():
        yield FakeSession()

    monkeypatch.setattr(
        agent_identity_adapter,
        "get_db_session",
        fake_get_db_session,
    )


def test_resolve_agent_display_names_uses_user_facing_name(monkeypatch):
    rows = [
        SimpleNamespace(
            agent_id=3,
            version_no=0,
            name="weather_query_assistant",
            display_name="天气查询助手",
            tenant_id="tenant",
            delete_flag="N",
        ),
        SimpleNamespace(
            agent_id=3,
            version_no=4,
            name="weather_query_assistant",
            display_name="天气查询助手 v4",
            tenant_id="tenant",
            delete_flag="N",
        ),
    ]
    _stub_session(monkeypatch, rows)

    resolved = agent_identity_adapter.resolve_agent_display_names(
        [(3, 4), (3, 99)],
        "tenant",
    )

    assert resolved == {
        (3, 4): "天气查询助手 v4",
        (3, 99): "天气查询助手",
    }


def test_resolve_agent_identities_keeps_deleted_names_and_flags_them(monkeypatch):
    rows = [
        SimpleNamespace(
            agent_id=3,
            version_no=0,
            name="weather_query_assistant",
            display_name="天气查询助手",
            tenant_id="tenant",
            delete_flag="Y",
        ),
        SimpleNamespace(
            agent_id=4,
            version_no=0,
            name="live_assistant",
            display_name="在线助手",
            tenant_id="tenant",
            delete_flag="N",
        ),
    ]
    _stub_session(monkeypatch, rows)

    names, deleted = agent_identity_adapter.resolve_agent_identities(
        [(3, 0), (4, 0), (5, 0)],
        "tenant",
    )

    assert names == {(3, 0): "天气查询助手", (4, 0): "在线助手"}
    assert deleted == {(3, 0)}
    # The legacy names-only contract still resolves deleted Agents.
    assert agent_identity_adapter.resolve_agent_display_names([(3, 0)], "tenant") == {
        (3, 0): "天气查询助手"
    }


def test_resolve_agent_identities_unknown_id_still_falls_back(monkeypatch):
    _stub_session(monkeypatch, [])

    names, deleted = agent_identity_adapter.resolve_agent_identities([(9, 0)], "tenant")

    assert names == {}
    assert deleted == set()


def test_resolve_agent_identities_empty_references_skip_query(monkeypatch):
    def fail_session():
        raise AssertionError("empty references must not query the database")

    monkeypatch.setattr(agent_identity_adapter, "get_db_session", fail_session)

    assert agent_identity_adapter.resolve_agent_identities([], "tenant") == ({}, set())
