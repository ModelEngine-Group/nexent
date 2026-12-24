# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for the pure role-management authorization policy."""

import pytest

from contracts.errors.exceptions import ForbiddenError
from permission.authorization.role_assignment import check_managed_target


def _actor(**overrides):
    record = {"user_role": "ADMIN", "tenant_id": "tenant-a"}
    record.update(overrides)
    return record


def _target(**overrides):
    record = {"user_role": "USER", "tenant_id": "tenant-a"}
    record.update(overrides)
    return record


class TestSpecialTargets:
    @pytest.mark.parametrize("target_role", ["SU", "ASSET_OWNER"])
    @pytest.mark.parametrize("actor_role", ["SU", "ADMIN"])
    def test_special_identities_are_never_editable(self, target_role, actor_role):
        with pytest.raises(ForbiddenError) as error:
            check_managed_target(_actor(user_role=actor_role), _target(user_role=target_role))

        assert "Special identities" in str(error.value)

    def test_target_role_array_overrides_the_legacy_single_role(self):
        target = _target(roles=["ASSET_OWNER"], user_role="USER")

        with pytest.raises(ForbiddenError) as error:
            check_managed_target(_actor(user_role="SU"), target)

        assert "Special identities" in str(error.value)

    def test_retired_target_role_is_rejected_instead_of_ignored(self):
        target = _target(user_role="SPEED")

        with pytest.raises(ValueError):
            check_managed_target(_actor(user_role="SU"), target)


class TestSuperUser:
    def test_super_user_manages_ordinary_targets_in_any_tenant(self):
        assert check_managed_target(_actor(user_role="SU"), _target(tenant_id="tenant-b")) is None

    def test_super_user_keeps_special_identity_protection(self):
        with pytest.raises(ForbiddenError):
            check_managed_target(_actor(user_role="SU"), _target(user_role="ASSET_OWNER"))

    def test_stale_legacy_role_does_not_override_the_role_array(self):
        # A legacy ``user_role`` of SU must not outvote the authoritative array.
        actor = _actor(user_role="SU", roles=["ADMIN"], tenant_id="tenant-b")

        with pytest.raises(ForbiddenError) as error:
            check_managed_target(actor, _target(tenant_id="tenant-a"))

        assert "Not authorized" in str(error.value)


class TestTenantAdmins:
    def test_admin_manages_same_tenant_members(self):
        assert check_managed_target(_actor(), _target()) is None

    def test_admin_cannot_manage_another_tenant(self):
        with pytest.raises(ForbiddenError) as error:
            check_managed_target(_actor(), _target(tenant_id="tenant-b"))

        assert "Not authorized" in str(error.value)

    def test_admin_can_manage_targets_who_share_the_role_array(self):
        actor = _actor(roles=["ADMIN"])
        target = _target(roles=["USER", "OPS"], user_role="USER")

        assert check_managed_target(actor, target) is None

    def test_admin_tenant_comparison_uses_the_target_record(self):
        actor = _actor(tenant_id="tenant-a")
        target = _target(tenant_id="tenant-a", roles=["DEV"])

        assert check_managed_target(actor, target) is None


class TestOrdinaryActors:
    @pytest.mark.parametrize("actor_role", ["DEV", "USER", "OPS"])
    def test_ordinary_roles_cannot_manage_members(self, actor_role):
        with pytest.raises(ForbiddenError) as error:
            check_managed_target(_actor(user_role=actor_role), _target())

        assert "Not authorized" in str(error.value)

    def test_actor_without_any_role_is_rejected(self):
        with pytest.raises(ForbiddenError):
            check_managed_target({}, _target())

    def test_retired_actor_role_is_rejected_instead_of_ignored(self):
        with pytest.raises(ValueError):
            check_managed_target(_actor(user_role="SPEED"), _target())

    def test_ordinary_actor_never_outranks_a_special_target(self):
        with pytest.raises(ForbiddenError):
            check_managed_target(_actor(user_role="DEV"), _target(user_role="SU"))
