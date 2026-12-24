# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from unittest.mock import ANY

import pytest

from contracts.errors.exceptions import AgentDraftEditError
from management.services.agent.authorization import require_agent_draft_edit
from permission.authorization import grant_storage
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope


def test_require_agent_draft_edit_treats_missing_role_as_non_admin(mocker):
    draft = {
        "agent_id": 42,
        "version_no": 0,
        "delete_flag": "N",
        "created_by": "user-a",
    }
    mocker.patch(
        "management.services.agent.authorization.query_agent_records_for_nl2agent",
        return_value=[draft],
    )
    mocker.patch(
        "management.services.agent.authorization.get_user_role_by_tenant",
        return_value=None,
    )

    assert require_agent_draft_edit(
        agent_id=42,
        tenant_id="tenant-a",
        user_id="user-a",
    ) is draft


@pytest.mark.parametrize(
    ("records", "permission", "expected_code"),
    [
        ([], "EDIT", "agent_not_found"),
        ([{"version_no": 1, "delete_flag": "N"}], "EDIT", "agent_not_draft"),
        ([{"version_no": 0, "delete_flag": "Y"}], "EDIT", "agent_deleted"),
        ([{"version_no": 0, "delete_flag": "N"}], "READ_ONLY", "agent_read_only"),
    ],
)
def test_require_agent_draft_edit_rejects_invalid_records(
    mocker,
    records,
    permission,
    expected_code,
):
    mocker.patch(
        "management.services.agent.authorization.query_agent_records_for_nl2agent",
        return_value=records,
    )
    mocker.patch(
        "management.services.agent.authorization.get_user_role_by_tenant",
        return_value="MEMBER",
    )
    mocker.patch(
        "management.services.agent.authorization.resolve_agent_list_permission",
        return_value=permission,
    )

    with pytest.raises(AgentDraftEditError) as exc_info:
        require_agent_draft_edit(
            agent_id=42,
            tenant_id="tenant-a",
            user_id="user-a",
        )

    assert exc_info.value.code == expected_code


@pytest.mark.parametrize("group_ids", [(8,), (12,)])
def test_require_agent_draft_edit_checks_membership_for_group_edit(mocker, group_ids):
    draft = {
        "version_no": 0, "delete_flag": "N", "created_by": "other-user",
        "tenant_id": "tenant-a", "agent_id": 42,
    }
    mocker.patch("management.services.agent.authorization.query_agent_records_for_nl2agent", return_value=[draft])
    mocker.patch("management.services.agent.authorization.get_user_role_by_tenant", return_value=("USER",))
    mocker.patch.object(
        grant_storage, "list_for_resource", return_value=[GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 8)],
    )
    mocker.patch("permission.authorization.full_scope.has_permission", return_value=False)
    groups = mocker.patch.object(grant_storage, "groups_of_user", return_value=group_ids)
    arguments = {"agent_id": 42, "tenant_id": "tenant-a", "user_id": "user-a"}

    if 8 in group_ids:
        assert require_agent_draft_edit(**arguments) is draft
    else:
        with pytest.raises(AgentDraftEditError) as exc_info:
            require_agent_draft_edit(**arguments)
        assert exc_info.value.code == "agent_read_only"
    groups.assert_called_once_with(ANY, tenant_id="tenant-a", user_id="user-a")



def test_full_scope_role_cannot_edit_another_users_private_draft(mocker):
    """agent:full_scope widens the group range but never unlocks PRIVATE drafts."""
    draft = {
        "version_no": 0, "delete_flag": "N", "created_by": "other-user",
        "tenant_id": "tenant-a", "agent_id": 42,
    }
    mocker.patch("management.services.agent.authorization.query_agent_records_for_nl2agent", return_value=[draft])
    mocker.patch("management.services.agent.authorization.get_user_role_by_tenant", return_value=("R1",))
    mocker.patch(
        "permission.authorization.full_scope.has_permission",
        side_effect=lambda roles, permission, tenant_id=None: permission == "agent:full_scope",
    )
    mocker.patch.object(grant_storage, "list_for_resources", return_value={})

    with pytest.raises(AgentDraftEditError) as exc_info:
        require_agent_draft_edit(agent_id=42, tenant_id="tenant-a", user_id="user-a")
    assert exc_info.value.code == "agent_read_only"


def test_full_scope_role_edits_other_group_shared_draft(mocker):
    """The same full-scope role edits a non-private draft outside its groups."""
    draft = {
        "version_no": 0, "delete_flag": "N", "created_by": "other-user",
        "tenant_id": "tenant-a", "agent_id": 42,
    }
    mocker.patch("management.services.agent.authorization.query_agent_records_for_nl2agent", return_value=[draft])
    mocker.patch("management.services.agent.authorization.get_user_role_by_tenant", return_value=("R1",))
    mocker.patch(
        "permission.authorization.full_scope.has_permission",
        side_effect=lambda roles, permission, tenant_id=None: permission == "agent:full_scope",
    )

    mocker.patch.object(grant_storage, "list_for_resources", return_value={"42": [GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 8)]})
    assert require_agent_draft_edit(agent_id=42, tenant_id="tenant-a", user_id="user-a") is draft


def test_builtin_admin_keeps_legacy_edit_on_another_users_private_draft(mocker):
    """ADMIN/SU keep the legacy whole-catalog reach over PRIVATE drafts."""
    draft = {
        "version_no": 0, "delete_flag": "N", "created_by": "other-user",
        "tenant_id": "tenant-a", "agent_id": 42,
    }
    mocker.patch("management.services.agent.authorization.query_agent_records_for_nl2agent", return_value=[draft])
    mocker.patch("management.services.agent.authorization.get_user_role_by_tenant", return_value=("ADMIN",))
    mocker.patch("permission.authorization.full_scope.has_permission", return_value=False)

    assert require_agent_draft_edit(agent_id=42, tenant_id="tenant-a", user_id="user-a") is draft
