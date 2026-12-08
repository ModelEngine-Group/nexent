# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Tests for authenticated user-context resolution at the backend boundary."""

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from contracts.constants.constants import TENANT_NAME
from infrastructure import tool_caller_identity as tool_user_context


def _agent_config(*, tool_sources=(), has_external_a2a=False, worker_agents=()):
    return SimpleNamespace(
        tools=[SimpleNamespace(source=source) for source in tool_sources],
        external_a2a_agents=[object()] if has_external_a2a else [],
        worker_agents=list(worker_agents),
    )


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (_agent_config(tool_sources=("local",)), False),
        (_agent_config(tool_sources=("mcp",)), True),
        (_agent_config(has_external_a2a=True), True),
        (
            _agent_config(
                worker_agents=[_agent_config(tool_sources=("mcp",))],
            ),
            True,
        ),
    ],
)
def test_agent_tree_needs_user_context(config, expected):
    assert tool_user_context.agent_tree_needs_user_context(config) is expected


def test_build_tool_user_context_is_tenant_scoped(monkeypatch):
    engine = create_engine("sqlite://")
    with engine.begin() as db:
        db.execute(text("ATTACH DATABASE ':memory:' AS nexent"))
        db.execute(text("CREATE TABLE nexent.tenant_config_t (tenant_id, config_key, config_value, delete_flag)"))
        db.execute(text("CREATE TABLE nexent.user_tenant_t (user_id, tenant_id, delete_flag)"))
        db.execute(text("CREATE TABLE nexent.user_account_t (user_id, user_email, delete_flag)"))
        db.execute(text("CREATE TABLE nexent.tenant_group_user_t (user_id, group_id, delete_flag)"))
        db.execute(text("CREATE TABLE nexent.tenant_group_info_t (group_id, tenant_id, group_name, delete_flag)"))
        db.execute(text("INSERT INTO nexent.tenant_config_t VALUES "
                        "('tenant-1', :key, 'tenant-one', 'N'), ('tenant-2', :key, 'tenant-two', 'N')"),
                   {"key": TENANT_NAME})
        db.execute(text("INSERT INTO nexent.user_tenant_t VALUES ('user-1', 'tenant-1', 'N')"))
        db.execute(text("INSERT INTO nexent.user_account_t VALUES ('user-1', 'user@example.com', 'N')"))
        db.execute(text("INSERT INTO nexent.tenant_group_user_t VALUES "
                        "('user-1', 2, 'N'), ('user-1', 2, 'N'), ('user-1', 3, 'N'), ('user-1', 4, 'Y')"))
        db.execute(text("INSERT INTO nexent.tenant_group_info_t VALUES "
                        "(2, 'tenant-1', 'Readers', 'N'), (3, 'tenant-2', 'Other tenant', 'N'),"
                        "(4, 'tenant-1', 'Deleted membership', 'N')"))
    monkeypatch.setattr(tool_user_context, "get_db_session", lambda: Session(engine))

    result = tool_user_context.build_tool_user_context("user-1", "tenant-1")

    assert result == {
        "tenant_id": "tenant-1",
        "tenant_name": "tenant-one",
        "user_id": "user-1",
        "user_name": "user@example.com",
        "user_account": "user@example.com",
        "user_groups": ["Readers"],
    }
    assert tool_user_context.build_tool_user_context("user-1", "tenant-2")["user_account"] == ""


def test_build_tool_user_context_degrades_per_lookup(mocker):
    for lookup in ("_read_tenant_name", "_read_user_email", "_read_group_names"):
        mocker.patch.object(tool_user_context, lookup, side_effect=RuntimeError("lookup failed"))

    assert tool_user_context.build_tool_user_context("user-1", "tenant-1") == {
        "tenant_id": "tenant-1",
        "tenant_name": "",
        "user_id": "user-1",
        "user_name": "",
        "user_account": "",
        "user_groups": [],
    }


def test_resolve_tool_user_context_skips_local_only_tree(mocker):
    builder = mocker.patch.object(tool_user_context, "build_tool_user_context")

    result = tool_user_context.resolve_tool_user_context(
        _agent_config(tool_sources=("local",)),
        "user-1",
        "tenant-1",
    )

    assert result is None
    builder.assert_not_called()


def test_resolve_tool_user_context_builds_for_external_path(mocker):
    expected = {"user_id": "user-1"}
    builder = mocker.patch.object(
        tool_user_context,
        "build_tool_user_context",
        return_value=expected,
    )

    result = tool_user_context.resolve_tool_user_context(
        _agent_config(tool_sources=("mcp",)),
        "user-1",
        "tenant-1",
    )

    assert result == expected
    builder.assert_called_once_with("user-1", "tenant-1")
