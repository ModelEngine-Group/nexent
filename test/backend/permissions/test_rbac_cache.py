# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for RBAC cache loading, invalidation and union semantics."""

import permission.authorization.rbac as rbac
import pytest


from nexent.authz import table as authz_table


@pytest.fixture(autouse=True)
def reset_cache(_builtin_permission_snapshot):
    authz_table.reset()
    yield
    authz_table.reset()


def _install_loader(mocker, **kwargs):
    loader = mocker.Mock(**kwargs)
    authz_table.configure(loader)
    return loader


def _grant(role, permission_type, permission_subtype="READ", category="RESOURCE"):
    return {
        "user_role": role,
        "permission_category": category,
        "permission_type": permission_type,
        "permission_subtype": permission_subtype,
    }


def test_records_without_a_role_are_skipped(mocker):
    _install_loader(mocker,
        return_value=[_grant("", "KB"), _grant(None, "KB"), _grant("USER", "KB", "CREATE")],
    )

    rbac.init_rbac()

    assert rbac.has_permission("USER", "kb:create")
    assert not rbac.has_permission("USER", "kb:read")


@pytest.mark.parametrize(
    "record",
    [
        _grant("USER", "", "CREATE"),
        _grant("USER", "KB", ""),
    ],
)
def test_incomplete_resource_grants_are_skipped(mocker, record):
    _install_loader(mocker, return_value=[record])

    rbac.init_rbac()

    assert not rbac.has_permission("USER", "kb:read")
    assert not rbac.has_permission("USER", ":create")
    assert not rbac.has_permission("USER", "kb:")


def test_role_names_are_uppercased_and_deduplicated(mocker):
    _install_loader(mocker,
        return_value=[
            _grant("user", "KB", "CREATE"),
            _grant("USER", "KB", "CREATE"),
            _grant("Admin", "KB"),
        ],
    )

    rbac.init_rbac()

    assert rbac.has_permission("USER", "kb:create")
    assert rbac.has_permission("ADMIN", "kb:read")
    assert rbac.get_role_permissions("USER") == {"kb:create"}


def test_reinit_replaces_the_previous_cache(mocker):
    loader = _install_loader(mocker,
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
    loader = _install_loader(mocker,
        side_effect=[RuntimeError("db down"), [_grant("USER", "KB", "CREATE")]],
    )

    rbac.init_rbac()
    assert authz_table.is_loaded() is False

    assert rbac.has_permission("USER", "kb:create") is True
    assert loader.call_count == 2
    assert authz_table.is_loaded() is True


def test_lazy_load_runs_once_for_the_first_permission_check(mocker):
    loader = _install_loader(mocker,
        return_value=[_grant("USER", "KB", "CREATE")],
    )

    assert rbac.has_permission("USER", "kb:create")
    assert rbac.has_permission("USER", "kb:create")

    assert loader.call_count == 1


def test_multiple_roles_union_their_grants(mocker):
    _install_loader(mocker,
        return_value=[_grant("USER", "KB", "CREATE"), _grant("DEV", "KB")],
    )
    rbac.init_rbac()

    assert rbac.has_permission(["USER", "DEV"], "kb:create")
    assert rbac.has_permission(("DEV", "USER"), "kb:read")
    assert not rbac.has_permission(["USER", "DEV"], "kb:delete")


def test_get_role_permissions_returns_a_detached_copy(mocker):
    _install_loader(mocker,
        return_value=[_grant("USER", "KB", "CREATE")],
    )
    rbac.init_rbac()

    permissions = rbac.get_role_permissions("USER")
    permissions.add("kb:delete")

    assert not rbac.has_permission("USER", "kb:delete")


def test_get_role_permissions_unions_multiple_roles(mocker):
    _install_loader(mocker,
        return_value=[_grant("USER", "KB", "CREATE"), _grant("DEV", "KB")],
    )
    rbac.init_rbac()

    assert rbac.get_role_permissions(("USER", "DEV")) == {"kb:create", "kb:read"}


@pytest.mark.parametrize("role", [None, "", "GUEST", ("SU", "OPS")])
def test_invalid_roles_return_no_grants(mocker, role):
    _install_loader(mocker,
        return_value=[_grant("USER", "KB", "CREATE")],
    )
    rbac.init_rbac()

    assert rbac.has_permission(role, "kb:create") is False


@pytest.mark.parametrize("permission", ["", None])
def test_blank_permissions_are_rejected_even_with_grants(mocker, permission):
    _install_loader(mocker,
        return_value=[_grant("USER", "KB", "CREATE")],
    )
    rbac.init_rbac()

    assert rbac.has_permission("USER", permission) is False


def test_role_without_cached_grants_is_denied(mocker):
    _install_loader(mocker,
        return_value=[_grant("USER", "KB", "CREATE")],
    )
    rbac.init_rbac()

    assert rbac.has_permission("OPS", "kb:create") is False


def test_non_resource_categories_are_not_cached(mocker):
    _install_loader(mocker,
        return_value=[
            _grant("USER", "LEFT_NAV_MENU", "/knowledges", category="VISIBILITY"),
            _grant("USER", "KB", "CREATE"),
        ],
    )

    rbac.init_rbac()

    assert rbac.has_permission("USER", "kb:create")
    assert not rbac.has_permission("USER", "left_nav_menu:/knowledges")


def test_version_probe_reloads_stale_snapshot_across_processes(mocker):
    """A second process picks up a role change via the revision probe."""
    revision = {"value": 1}
    grants = [_grant("R1", "KB", "DELETE")]
    loader = mocker.Mock(side_effect=lambda: list(grants))
    authz_table.configure(loader)
    authz_table.configure_version_probe(lambda: revision["value"], interval_seconds=0)

    rbac.init_rbac()
    assert rbac.has_permission("R1", "kb:delete")

    # Another process revokes the grant and bumps the shared revision.
    grants.clear()
    revision["value"] = 2

    assert not rbac.has_permission("R1", "kb:delete")
    assert loader.call_count >= 2


def test_version_probe_failure_keeps_current_snapshot(mocker):
    loader = mocker.Mock(return_value=[_grant("R1", "KB", "DELETE")])
    authz_table.configure(loader)

    def broken_probe():
        raise RuntimeError("redis down")

    authz_table.configure_version_probe(broken_probe, interval_seconds=0)
    rbac.init_rbac()
    assert rbac.has_permission("R1", "kb:delete")


def test_version_probe_throttles_between_intervals(mocker):
    loader = mocker.Mock(return_value=[_grant("R1", "KB", "DELETE")])
    probe = mocker.Mock(return_value=1)
    authz_table.configure(loader)
    authz_table.configure_version_probe(probe, interval_seconds=3600)
    rbac.init_rbac()
    calls_after_init = probe.call_count
    for _ in range(5):
        rbac.has_permission("R1", "kb:delete")
    assert probe.call_count == calls_after_init
