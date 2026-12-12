# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Role mutation policy uses the locked actor and target, never request claims."""

from contextlib import contextmanager
from copy import deepcopy

import pytest
from contracts.errors.exceptions import ForbiddenError, RoleAssignmentConflict
from management.db.identity import membership
from management.db.identity import roles as repository
from management.services.permission.identity import roles as service


@pytest.fixture
def state(mocker):
    members = {
        "actor": {"user_id": "actor", "tenant_id": "a", "roles": ["ADMIN"]},
        "target": {"user_id": "target", "tenant_id": "a", "roles": ["DEV"]},
    }

    @contextmanager
    def session():
        yield object()

    mocker.patch.object(service, "get_db_session", session)
    mocker.patch.object(service, "get_user_tenant_by_user_id", side_effect=lambda uid: deepcopy(members.get(uid)))
    mocker.patch.object(repository, "get_db_session", session)
    mocker.patch.object(repository, "get_user_tenant_by_user_id", side_effect=lambda uid: deepcopy(members.get(uid)))
    mocker.patch.object(repository, "lock_tenants")
    mocker.patch.object(repository, "locked_members", side_effect=lambda db, ids: deepcopy(members))
    mocker.patch.object(service, "api_only_account", return_value=False)
    mocker.patch.object(repository, "active_admin_count", return_value=2)
    mocker.patch.object(membership, "active_admin_count", return_value=2)
    mocker.patch.object(repository, "api_only_account", return_value=False)
    mocker.patch.object(
        repository, "get_config_snapshot"
    ).return_value.get.return_value = 1000
    write = mocker.patch.object(
        repository,
        "set_account_profile",
        side_effect=lambda uid, role, email, actor, db, *, roles: members[uid].update(roles=list(roles)),
    )
    return members, write


@pytest.mark.parametrize("values", [["ADMIN", "OPS"], ["DEV", "OPS"], ["USER"], ["OPS"]])
def test_admin_can_grant_every_ordinary_set(state, values):
    members, write = state
    result = service.replace_roles("actor", "target", values)
    assert set(result["roles"]) == set(values)
    write.assert_called_once()


def test_admin_can_remove_another_admin(state):
    members, write = state
    members["target"]["roles"] = ["ADMIN"]
    assert service.replace_roles("actor", "target", ["USER"])["roles"] == ["USER"]


@pytest.mark.parametrize("special", ["SU", "ASSET_OWNER"])
def test_special_identity_is_immutable_even_for_su(state, special):
    members, write = state
    members["actor"]["roles"] = ["SU"]
    members["target"]["roles"] = [special]
    with pytest.raises(ForbiddenError):
        service.replace_roles("actor", "target", ["OPS"])
    write.assert_not_called()


def test_cross_tenant_requires_su(state):
    members, write = state
    members["target"]["tenant_id"] = "b"
    with pytest.raises(ForbiddenError):
        service.replace_roles("actor", "target", ["OPS"])
    write.assert_not_called()
    members["actor"]["roles"] = ["SU"]
    assert service.replace_roles("actor", "target", ["OPS"])["roles"] == ["OPS"]


def test_actor_revocation_during_wait_is_enforced(state, mocker):
    members, write = state
    locked = deepcopy(members)
    locked["actor"]["roles"] = ["USER"]
    mocker.patch.object(repository, "locked_members", return_value=locked)
    with pytest.raises(ForbiddenError):
        service.replace_roles("actor", "target", ["ADMIN"])
    write.assert_not_called()


@pytest.mark.parametrize("actor", ["actor", "target"])
def test_self_and_last_admin_protection(state, mocker, actor):
    members, write = state
    members["target"]["roles"] = ["ADMIN"]
    mocker.patch.object(membership, "active_admin_count", return_value=1)
    with pytest.raises(RoleAssignmentConflict):
        service.replace_roles(actor, "target", ["OPS"])
    write.assert_not_called()


def test_legacy_write_cannot_truncate_multirole(state):
    members, write = state
    members["target"]["roles"] = ["DEV", "OPS"]
    with pytest.raises(RoleAssignmentConflict):
        service.replace_roles("actor", "target", "USER", legacy=True)
    write.assert_not_called()


def test_api_only_custom_role_is_validated_after_normalization(state, mocker):
    _, write = state
    mocker.patch.object(repository, "api_only_account", return_value=True)
    check = mocker.patch.object(repository, "custom_roles_available", return_value=True)
    assert service.replace_roles("actor", "target", [" r10001 "])["roles"] == ["R10001"]
    assert check.call_args.args[1:] == ("a", ("R10001",))
    with pytest.raises(ForbiddenError):
        service.replace_roles("actor", "target", ["DEV", "R10001"])
    check.return_value = False
    with pytest.raises(ValueError, match="does not exist"):
        service.replace_roles("actor", "target", ["R10002"])
    write.assert_called_once()


def test_api_only_roles_stay_restricted(state, mocker):
    _, write = state
    mocker.patch.object(repository, "api_only_account", return_value=True)
    with pytest.raises(ForbiddenError):
        service.replace_roles("actor", "target", ["USER", "OPS"])
    write.assert_not_called()


def test_api_only_assignable_roles_match_the_write_policy(state, mocker):
    mocker.patch.object(service, "api_only_account", return_value=True)
    mocker.patch.object(service, "role_options", return_value=[])
    result = service.assignable_roles("actor", "target")
    assert set(result["grantable_roles"]) == {"DEV", "USER"}
    assert set(result["revocable_roles"]) == {"DEV", "USER"}


@pytest.mark.parametrize("values", [[], ["SPEED"], ["SU"], ["DEV", "ASSET_OWNER"]])
def test_invalid_grant_has_no_write(state, values):
    _, write = state
    with pytest.raises(ValueError):
        service.replace_roles("actor", "target", values)
    write.assert_not_called()



def test_role_write_updates_authoritative_array_and_legacy_display_role(state):
    _, write = state

    service.replace_roles("actor", "target", ["OPS", "DEV"])

    user_id, primary, email, actor_id, session = write.call_args.args
    assert (user_id, primary, email, actor_id) == ("target", "DEV", None, "actor")
    assert session is not None
    assert write.call_args.kwargs["roles"] == ("DEV", "OPS")


def test_membership_move_after_lock_requires_retry(state, mocker):
    members, write = state
    locked = deepcopy(members)
    locked["target"]["tenant_id"] = "b"
    mocker.patch.object(repository, "locked_members", return_value=locked)

    with pytest.raises(RoleAssignmentConflict, match="Membership changed"):
        service.replace_roles("actor", "target", ["USER"])

    write.assert_not_called()


def test_admin_limit_applies_only_to_new_admin_grants(state, mocker):
    members, write = state
    mocker.patch.object(repository, "get_config_snapshot").return_value.get.return_value = 2
    mocker.patch.object(repository, "active_admin_count", return_value=2)

    with pytest.raises(RoleAssignmentConflict, match="administrator limit"):
        service.replace_roles("actor", "target", ["ADMIN", "OPS"])

    write.assert_not_called()
    members["target"]["roles"] = ["ADMIN"]
    assert service.replace_roles("actor", "target", ["ADMIN", "OPS"])["roles"] == ["ADMIN", "OPS"]
    write.assert_called_once()


def test_admin_limit_follows_refreshed_configuration(state, mocker):
    _members, write = state
    config = mocker.patch.object(repository, "get_config_snapshot").return_value
    config.get.side_effect = [2, 3]
    mocker.patch.object(repository, "active_admin_count", return_value=2)

    with pytest.raises(RoleAssignmentConflict, match="administrator limit"):
        service.replace_roles("actor", "target", ["ADMIN"])

    write.assert_not_called()
    assert service.replace_roles("actor", "target", ["ADMIN"])["roles"] == [
        "ADMIN"
    ]
    write.assert_called_once()
    assert config.get.call_count == 2
    config.get.assert_called_with("MAX_ADMINS_PER_TENANT")


def test_reapplying_same_roles_does_not_write_account(state):
    _, write = state

    assert service.replace_roles("actor", "target", ["DEV"])["roles"] == ["DEV"]

    write.assert_not_called()
