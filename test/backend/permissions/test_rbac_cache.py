# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for RBAC cache loading, invalidation and union semantics."""

import permissions.rbac as rbac
import pytest


@pytest.fixture(autouse=True)
def reset_cache():
    with rbac._PERMISSION_LOCK:
        rbac._ROLE_PERMISSIONS.clear()
        rbac._INITIALIZED = False
    yield
    with rbac._PERMISSION_LOCK:
        rbac._ROLE_PERMISSIONS.clear()
        rbac._INITIALIZED = False


def _grant(role, permission_type, permission_subtype="READ", category="RESOURCE"):
    return {
        "user_role": role,
        "permission_category": category,
        "permission_type": permission_type,
        "permission_subtype": permission_subtype,
    }


def test_records_without_a_role_are_skipped(mocker):
    mocker.patch(
        "permissions.rbac.get_all_role_permissions",
        return_value=[_grant("", "KB"), _grant(None, "KB"), _grant("USER", "KB", "CREATE")],
    )

    rbac.init_rbac()

    assert rbac.get_role_permissions("USER") == {"kb:create"}


@pytest.mark.parametrize(
    "record",
    [
        _grant("USER", "", "CREATE"),
        _grant("USER", "KB", ""),
    ],
)
def test_incomplete_resource_grants_are_skipped(mocker, record):
    mocker.patch("permissions.rbac.get_all_role_permissions", return_value=[record])

    rbac.init_rbac()

    assert rbac.get_role_permissions("USER") == set()


def test_role_names_are_uppercased_and_deduplicated(mocker):
    mocker.patch(
        "permissions.rbac.get_all_role_permissions",
        return_value=[
            _grant("user", "KB", "CREATE"),
            _grant("USER", "KB", "CREATE"),
            _grant("Admin", "KB"),
        ],
    )

    rbac.init_rbac()

    assert rbac.has_permission("USER", "kb:create")
    assert rbac.has_permission("ADMIN", "kb:read")
    assert rbac._ROLE_PERMISSIONS["USER"] == {"kb:create"}


def test_reinit_replaces_the_previous_cache(mocker):
    loader = mocker.patch(
        "permissions.rbac.get_all_role_permissions",
        side_effect=[
            [_grant("USER", "KB", "CREATE")],
            [_grant("DEV", "KB")],
        ],
    )

    rbac.init_rbac()
    assert rbac.has_permission("USER", "kb:create")

    rbac.init_rbac()

    assert not rbac.has_permission("USER", "kb:create")
    assert rbac.has_permission("DEV", "kb:read")
    assert loader.call_count == 2


def test_failed_init_keeps_the_cache_uninitialized_and_retries(mocker):
    loader = mocker.patch(
        "permissions.rbac.get_all_role_permissions",
        side_effect=[RuntimeError("db down"), [_grant("USER", "KB", "CREATE")]],
    )

    rbac.init_rbac()
    assert rbac._INITIALIZED is False

    assert rbac.has_permission("USER", "kb:create") is True
    assert loader.call_count == 2
    assert rbac._INITIALIZED is True


def test_lazy_load_runs_once_for_the_first_permission_check(mocker):
    loader = mocker.patch(
        "permissions.rbac.get_all_role_permissions",
        return_value=[_grant("USER", "KB", "CREATE")],
    )

    assert rbac.has_permission("USER", "kb:create")
    assert rbac.has_permission("USER", "kb:create")

    assert loader.call_count == 1


def test_multiple_roles_union_their_grants(mocker):
    mocker.patch(
        "permissions.rbac.get_all_role_permissions",
        return_value=[_grant("USER", "KB", "CREATE"), _grant("DEV", "KB")],
    )
    rbac.init_rbac()

    assert rbac.has_permission(["USER", "DEV"], "kb:create")
    assert rbac.has_permission(("DEV", "USER"), "kb:read")
    assert not rbac.has_permission(["USER", "DEV"], "kb:delete")


def test_get_role_permissions_returns_a_detached_copy(mocker):
    mocker.patch(
        "permissions.rbac.get_all_role_permissions",
        return_value=[_grant("USER", "KB", "CREATE")],
    )
    rbac.init_rbac()

    permissions = rbac.get_role_permissions("USER")
    permissions.add("kb:delete")

    assert not rbac.has_permission("USER", "kb:delete")


def test_get_role_permissions_unions_multiple_roles(mocker):
    mocker.patch(
        "permissions.rbac.get_all_role_permissions",
        return_value=[_grant("USER", "KB", "CREATE"), _grant("DEV", "KB")],
    )
    rbac.init_rbac()

    assert rbac.get_role_permissions(("USER", "DEV")) == {"kb:create", "kb:read"}


@pytest.mark.parametrize("role", [None, "", "GUEST", ("SU", "OPS")])
def test_invalid_roles_return_no_grants(mocker, role):
    mocker.patch(
        "permissions.rbac.get_all_role_permissions",
        return_value=[_grant("USER", "KB", "CREATE")],
    )
    rbac.init_rbac()

    assert rbac.has_permission(role, "kb:create") is False
    assert rbac.get_role_permissions(role) == set()


@pytest.mark.parametrize("permission", ["", None])
def test_blank_permissions_are_rejected_even_with_grants(mocker, permission):
    mocker.patch(
        "permissions.rbac.get_all_role_permissions",
        return_value=[_grant("USER", "KB", "CREATE")],
    )
    rbac.init_rbac()

    assert rbac.has_permission("USER", permission) is False


def test_role_without_cached_grants_is_denied(mocker):
    mocker.patch(
        "permissions.rbac.get_all_role_permissions",
        return_value=[_grant("USER", "KB", "CREATE")],
    )
    rbac.init_rbac()

    assert rbac.has_permission("OPS", "kb:create") is False
    assert rbac.get_role_permissions("OPS") == set()


def test_non_resource_categories_are_not_cached(mocker):
    mocker.patch(
        "permissions.rbac.get_all_role_permissions",
        return_value=[
            _grant("USER", "LEFT_NAV_MENU", "/knowledges", category="VISIBILITY"),
            _grant("USER", "KB", "CREATE"),
        ],
    )

    rbac.init_rbac()

    assert rbac.get_role_permissions("USER") == {"kb:create"}
