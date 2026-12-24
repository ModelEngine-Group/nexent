# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for knowledge-base DAC resolution helpers."""

import pytest

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from permission.authorization.dac import ResourceAccessControl, resolve_knowledge_permissions
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope
from permission.authorization.models import Resource


@pytest.fixture(autouse=True)
def grant_permissions(monkeypatch):
    monkeypatch.setattr(
        "permission.authorization.dac.get_role_permissions",
        lambda roles, tenant_id=None: {"kb:view", "kb:edit"} if roles else set(),
    )


def _record(index_name="kb-1", **overrides):
    record = {
        "index_name": index_name,
        "tenant_id": "tenant-a",
        "created_by": "creator-1",
        "ingroup_permission": "READ_ONLY",
        "group_ids": [10],
        "knowledge_sources": "local",
    }
    record.update(overrides)
    action = GrantAction.EDIT if record["ingroup_permission"] == "EDIT" else GrantAction.VIEW
    record.setdefault("knowledge_grants", [
        GrantRecord(GrantScope.GROUPS, action, group_id) for group_id in record["group_ids"] or []
        if record["ingroup_permission"] != "PRIVATE"
    ])
    return record


def _member(role="USER", tenant_id="tenant-a"):
    return {"user_role": role, "tenant_id": tenant_id}


def _resolve(
    records,
    user_id="u-1",
    tenant_id="tenant-a",
    user_tenant=None,
    groups=None,
    speed_mode=False,
    asset_owner_tenant_id=None,
):
    extra = {}
    if asset_owner_tenant_id is not None:
        extra["asset_owner_tenant_id"] = asset_owner_tenant_id
    return resolve_knowledge_permissions(
        records,
        user_id,
        tenant_id,
        user_tenant,
        groups or [],
        speed_mode=speed_mode,
        **extra,
    )


class TestMembershipBoundary:
    def test_without_membership_every_record_reports_no_permission(self):
        records = [_record("kb-1"), _record("kb-2", created_by="u-1")]

        assert _resolve(records, user_tenant=None) == {"kb-1": None, "kb-2": None}

    def test_empty_membership_record_reports_no_permission(self):
        assert _resolve([_record()], user_tenant={}) == {"kb-1": None}

    def test_retired_membership_role_is_rejected(self):
        with pytest.raises(ValueError):
            _resolve([_record()], user_tenant={"user_role": "SPEED"})


class TestCreatorAndGroupGrants:
    def test_creator_keeps_full_access(self):
        record = _record(ingroup_permission="PRIVATE", group_ids=None)

        result = _resolve([record], user_id="creator-1", user_tenant=_member(), groups=[10])

        assert result == {"kb-1": "CREATOR"}

    def test_user_group_share_is_capped_at_read_only(self, monkeypatch):
        monkeypatch.setattr("permission.authorization.dac.get_role_permissions", lambda roles, tenant_id=None: {"kb:view"})
        record = _record(ingroup_permission="EDIT", group_ids=[10, 20])

        assert _resolve([record], user_tenant=_member("USER"), groups=[20]) == {"kb-1": "READ_ONLY"}

    def test_developer_group_share_keeps_the_edit_grant(self):
        record = _record(ingroup_permission="EDIT", group_ids=[10, 20])

        assert _resolve([record], user_tenant=_member("DEV"), groups=[20]) == {"kb-1": "EDIT"}

    def test_admin_edits_shared_non_creator_records(self):
        assert _resolve([_record()], user_tenant=_member("ADMIN")) == {"kb-1": "EDIT"}

    def test_admin_cannot_edit_private_records(self):
        record = _record(ingroup_permission="PRIVATE", group_ids=None)

        assert _resolve([record], user_tenant=_member("ADMIN")) == {"kb-1": None}

    def test_user_without_groups_is_denied_on_legacy_records(self):
        record = _record(group_ids=None)

        assert _resolve([record], user_tenant=_member("USER"), groups=[]) == {"kb-1": None}

    def test_records_without_a_grant_or_creator_are_private(self):
        record = {"index_name": "kb-1", "tenant_id": "tenant-a"}

        assert _resolve([record], user_tenant=_member("ADMIN")) == {"kb-1": None}


class TestTenantResolution:
    def test_membership_tenant_takes_precedence_over_the_argument(self):
        member = _member("ADMIN", tenant_id="tenant-b")

        result = _resolve([_record(tenant_id="tenant-b")], tenant_id="tenant-a", user_tenant=member)

        assert result == {"kb-1": "EDIT"}

    def test_argument_tenant_is_used_when_membership_has_none(self):
        member = {"user_role": "ADMIN"}

        result = _resolve([_record(tenant_id="tenant-a")], tenant_id="tenant-a", user_tenant=member)

        assert result == {"kb-1": "EDIT"}

    def test_cross_tenant_records_are_denied(self):
        assert _resolve([_record(tenant_id="tenant-b")], user_tenant=_member("ADMIN")) == {"kb-1": None}

    def test_missing_tenant_reports_no_permission(self):
        member = {"user_role": "ADMIN"}

        assert _resolve([_record()], tenant_id=None, user_tenant=member) == {"kb-1": None}


class TestSpeedModeFallback:
    def test_speed_mode_without_membership_still_reports_no_permission(self):
        records = [_record("kb-1"), _record("kb-2", created_by="u-1")]

        assert _resolve(records, user_tenant=None, speed_mode=True) == {"kb-1": None, "kb-2": None}

    def test_speed_mode_falls_back_to_the_record_tenant(self):
        member = {"user_role": "USER"}
        record = _record(tenant_id="tenant-a", created_by="u-1")

        assert _resolve([record], tenant_id=None, user_tenant=member, speed_mode=True) == {"kb-1": "CREATOR"}

    def test_record_tenant_is_ignored_outside_speed_mode(self):
        member = {"user_role": "USER"}
        record = _record(tenant_id="tenant-a", created_by="u-1")

        assert _resolve([record], tenant_id=None, user_tenant=member) == {"kb-1": None}


class TestAssetOwnerTenant:
    def test_default_asset_owner_tenant_is_read_only_for_admins(self):
        record = _record(tenant_id=ASSET_OWNER_TENANT_ID)

        assert _resolve([record], user_tenant=_member("ADMIN")) == {"kb-1": "READ_ONLY"}

    def test_asset_owner_membership_edits_asset_owner_records(self):
        record = _record(tenant_id=ASSET_OWNER_TENANT_ID)
        member = {"user_role": "ASSET_OWNER", "tenant_id": "tenant-a"}

        assert _resolve([record], user_tenant=member) == {"kb-1": "EDIT"}

    def test_injected_asset_owner_tenant_is_honoured(self):
        record = _record(tenant_id="custom-asset")

        result = _resolve([record], user_tenant=_member("ADMIN"), asset_owner_tenant_id="custom-asset")

        assert result == {"kb-1": "READ_ONLY"}

    def test_injected_asset_owner_tenant_denies_the_default_marker(self):
        record = _record(tenant_id=ASSET_OWNER_TENANT_ID)

        result = _resolve([record], user_tenant=_member("ADMIN"), asset_owner_tenant_id="custom-asset")

        assert result == {"kb-1": None}


class TestDatamateRecords:
    def test_datamate_records_stay_read_only(self):
        record = _record(knowledge_sources="datamate", ingroup_permission="EDIT")

        assert _resolve([record], user_tenant=_member("ADMIN")) == {"kb-1": "READ_ONLY"}

    def test_datamate_records_deny_other_users(self):
        record = _record(knowledge_sources="datamate", created_by="creator-1")

        assert _resolve([record], user_tenant=_member("USER")) == {"kb-1": None}

    def test_datamate_creator_is_read_only(self):
        record = _record(knowledge_sources="datamate", created_by="u-1")

        assert _resolve([record], user_tenant=_member("USER")) == {"kb-1": "READ_ONLY"}


class TestAccessControlAssetOwnerOverride:
    def _resource(self, tenant_id="tenant-a"):
        return Resource(
            resource_type="knowledge_base",
            resource_id="kb-1",
            tenant_id=tenant_id,
            ingroup_permission="READ_ONLY",
        )

    def test_injected_asset_owner_tenant_is_read_only_for_admins(self):
        access = ResourceAccessControl.check(
            self._resource("custom-asset"),
            user_id="u-1",
            role="ADMIN",
            user_tenant_id="tenant-a",
            asset_owner_tenant_id="custom-asset",
        )

        assert access.permission_label == "READ_ONLY"
        assert not access.can_edit

    def test_default_marker_is_denied_when_an_override_is_injected(self):
        access = ResourceAccessControl.check(
            self._resource(ASSET_OWNER_TENANT_ID),
            user_id="u-1",
            role="ADMIN",
            user_tenant_id="tenant-a",
            asset_owner_tenant_id="custom-asset",
        )

        assert access.permission_label is None

    @pytest.mark.parametrize("role", [None, (), []])
    def test_missing_roles_grant_nothing(self, role):
        access = ResourceAccessControl.check(
            self._resource(),
            user_id="creator-1",
            role=role,
            user_tenant_id="tenant-a",
        )

        assert not access.can_read
        assert not access.can_edit

    def test_invalid_role_combinations_grant_nothing(self):
        access = ResourceAccessControl.check(
            self._resource(),
            user_id="creator-1",
            role=("SU", "OPS"),
            user_tenant_id="tenant-a",
        )

        assert not access.can_read
        assert not access.can_edit
