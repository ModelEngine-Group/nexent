# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for the shared permission data models."""

import dataclasses

import pytest

from permission.authorization.models import CurrentUser, Resource, ResourceAccess


class TestCurrentUserEffectiveRoles:
    """Role arrays are the authorization authority; single roles are compatibility."""

    def test_single_role_is_normalized(self):
        user = CurrentUser(user_id="u-1", tenant_id="t-1", role="dev")

        assert user.effective_roles == ("DEV",)

    def test_role_array_wins_over_compatibility_role(self):
        user = CurrentUser("u-1", "t-1", "SU", roles=("DEV", "OPS"))

        assert user.effective_roles == ("DEV", "OPS")

    def test_role_array_is_returned_in_contract_order(self):
        user = CurrentUser("u-1", "t-1", "USER", roles=("OPS", "DEV", "USER"))

        assert user.effective_roles == ("DEV", "USER", "OPS")

    def test_role_array_is_deduplicated(self):
        user = CurrentUser("u-1", "t-1", "USER", roles=("DEV", "dev", "DEV"))

        assert user.effective_roles == ("DEV",)

    def test_retired_role_grants_no_authority(self):
        user = CurrentUser("u-1", "t-1", "SPEED")

        assert user.effective_roles == ()

    def test_special_role_cannot_be_combined_with_ordinary_roles(self):
        user = CurrentUser("u-1", "t-1", "SU", roles=("SU", "OPS"))

        assert user.effective_roles == ()

    def test_empty_role_array_grants_no_authority(self):
        user = CurrentUser("u-1", "t-1", "ADMIN", roles=())

        assert user.effective_roles == ()

    def test_blank_role_grants_no_authority(self):
        user = CurrentUser("u-1", "t-1", "   ")

        assert user.effective_roles == ()


class TestCurrentUserFields:
    def test_normalized_role_uppercases_the_compatibility_role(self):
        user = CurrentUser("u-1", "t-1", "ops")

        assert user.normalized_role == "OPS"

    def test_normalized_role_handles_a_missing_role(self):
        user = CurrentUser("u-1", "t-1", "")

        assert user.normalized_role == ""

    def test_groups_and_roles_default_to_empty_values(self):
        user = CurrentUser("u-1", "t-1", "USER")

        assert user.groups == []
        assert user.roles is None

    def test_group_lists_are_not_shared_between_instances(self):
        first = CurrentUser("u-1", "t-1", "USER")
        second = CurrentUser("u-2", "t-1", "USER")

        first.groups.append(7)

        assert second.groups == []

    def test_current_user_is_immutable(self):
        user = CurrentUser("u-1", "t-1", "USER")

        with pytest.raises(dataclasses.FrozenInstanceError):
            user.tenant_id = "t-2"


class TestResource:
    def test_optional_fields_default_to_none(self):
        resource = Resource(resource_type="knowledge_base", resource_id="kb-1")

        assert resource.tenant_id is None
        assert resource.created_by is None
        assert resource.ingroup_permission is None
        assert resource.group_ids is None
        assert resource.knowledge_sources is None

    def test_resources_are_immutable(self):
        resource = Resource(resource_type="knowledge_base", resource_id="kb-1")

        with pytest.raises(dataclasses.FrozenInstanceError):
            resource.tenant_id = "t-2"


class TestResourceAccessFactories:
    def test_deny_grants_nothing(self):
        access = ResourceAccess.deny()

        assert access.can_read is False
        assert access.can_edit is False
        assert access.is_creator is False
        assert access.matched_groups == []
        assert access.permission_label is None

    def test_read_only_grants_read_without_edit(self):
        access = ResourceAccess.read_only(matched_groups=[3])

        assert access.can_read is True
        assert access.can_edit is False
        assert access.is_creator is False
        assert access.matched_groups == [3]
        assert access.permission_label == "READ_ONLY"

    def test_read_only_without_groups_gets_a_fresh_list(self):
        first = ResourceAccess.read_only()
        second = ResourceAccess.read_only()

        first.matched_groups.append(1)

        assert second.matched_groups == []

    def test_edit_grants_full_access_without_creator_marker(self):
        access = ResourceAccess.edit()

        assert access.can_read is True
        assert access.can_edit is True
        assert access.is_creator is False
        assert access.permission_label == "EDIT"

    def test_creator_records_creator_marker_and_matches(self):
        access = ResourceAccess.creator(matched_groups=["10"])

        assert access.can_read is True
        assert access.can_edit is True
        assert access.is_creator is True
        assert access.matched_groups == ["10"]
        assert access.permission_label == "CREATOR"
