# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for the role-based permission adapters."""

import pytest

import permission.authorization.rbac as rbac
from nexent.authz import table


@pytest.fixture(autouse=True)
def reset_table():
    table.reset()
    yield
    table.reset()


def _records():
    return [
        {
            "user_role": "USER",
            "permission_category": "RESOURCE",
            "permission_type": "KB",
            "permission_subtype": "VIEW",
            "tenant_id": "",
        },
        {
            "user_role": "ADMIN",
            "permission_category": "RESOURCE",
            "permission_type": "KB",
            "permission_subtype": "EDIT",
            "tenant_id": "",
        },
    ]


def _load(records):
    table.configure(lambda: records)
    table.refresh()


def test_permissions_are_normalized_to_lowercase():
    _load(_records())
    assert rbac.has_permission("USER", "kb:view")
    assert rbac.has_permission("admin", "KB:EDIT")
    assert rbac.has_permission("User", "Kb:View")


def test_missing_permission_returns_false():
    _load(_records())
    assert not rbac.has_permission("USER", "kb:edit")
    assert not rbac.has_permission("DEV", "kb:view")
    assert not rbac.has_permission(None, "kb:view")
    assert not rbac.has_permission("USER", "")


def test_non_resource_permissions_are_not_cached():
    records = _records() + [
        {
            "user_role": "USER",
            "permission_category": "VISIBILITY",
            "permission_type": "LEFT_NAV_MENU",
            "permission_subtype": "/knowledges",
            "tenant_id": "",
        }
    ]
    _load(records)
    assert "left_nav_menu:/knowledges" not in rbac.get_role_permissions("USER")


def test_lazy_load_on_first_check_reads_once():
    calls = []

    def loader():
        calls.append(1)
        return _records()

    table.configure(loader)
    assert rbac.has_permission("USER", "kb:view")
    assert rbac.has_permission("USER", "kb:view")
    assert len(calls) == 1


def test_failed_refresh_keeps_previous_permissions():
    _load(_records())
    assert rbac.has_permission("USER", "kb:view")

    def broken():
        raise RuntimeError("db down")

    table.configure(broken)
    with pytest.raises(RuntimeError):
        table.refresh()
    assert rbac.has_permission("USER", "kb:view")


def test_three_state_check_uses_resource_full_scope():
    records = _records() + [
        {
            "user_role": "ADMIN",
            "permission_category": "RESOURCE",
            "permission_type": "KB",
            "permission_subtype": "FULL_SCOPE",
            "tenant_id": "",
        }
    ]
    _load(records)
    assert rbac.check_permission("ADMIN", "kb:edit").value == "full_scope"
    assert rbac.check_permission("USER", "kb:view").value == "has_permission"
    assert rbac.check_permission("USER", "kb:edit").value == "none"


def test_super_admin_effective_permissions_include_system_reserved_ops_points():
    """SU bypasses backend checks; the frontend payload must agree (ops.dashboard:read)."""
    from permission.authorization.rbac import get_role_permissions, permissions_for_roles

    for granted in (get_role_permissions("SU"), permissions_for_roles(["SU"])):
        assert "ops.dashboard:read" in granted
        assert "ops.dashboard:update" in granted
        assert "ops.configuration:read" in granted
        assert "ops.configuration:update" in granted
        assert "model:view" in granted
