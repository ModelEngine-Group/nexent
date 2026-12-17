# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit checks for focused authorization, validation and failure handling."""

from contextlib import nullcontext
from unittest.mock import MagicMock

import pytest

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, ForbiddenError, RoleAssignmentConflict
from management.services.permission.identity import managed_deletion, password_reset
from management.utils.account_passwords import validate_password_strength


def member(role, tenant_id="tenant"):
    return {"user_roles": [role], "tenant_id": tenant_id}


@pytest.mark.parametrize(("actor_role", "target_role", "tenant_id"), [
    ("ADMIN", "ADMIN", "tenant"),
    ("ADMIN", "ASSET_OWNER", "tenant"),
    ("ADMIN", "SU", "tenant"),
    ("ADMIN", "USER", "other"),
    ("SU", "SU", "tenant"),
    ("OPS", "USER", "tenant"),
])
def test_reset_rejects_out_of_scope_roles(actor_role, target_role, tenant_id):
    with pytest.raises(ForbiddenError):
        password_reset._check_scope("actor", "target", member(actor_role), member(target_role, tenant_id))


def test_reset_actor_verification_is_bound_to_target_session_and_revisions(mocker):
    mocker.patch.object(password_reset, "JWT_SECRET", "local-unit-test-signing-secret")
    mocker.patch.object(password_reset, "get_user_tenant_by_user_id",
                        side_effect=lambda uid: member("ADMIN" if uid == "actor" else "USER"))
    mocker.patch.object(password_reset, "get_account", return_value={
        "token_version": 3, "password_hash": "stored", "password_login_enabled": True,
    })
    verify = mocker.patch.object(password_reset, "verify_login_password", return_value=False)
    with pytest.raises(AppException) as error:
        password_reset.verify_reset_actor("actor", "target", "current-session", "wrong")
    assert error.value.error_code == ErrorCode.PROFILE_INVALID_CREDENTIALS

    verify.return_value = True
    proof = password_reset.verify_reset_actor("actor", "target", "current-session", "correct")
    for target, session in [("another", "current-session"), ("target", "other-session")]:
        with pytest.raises(ForbiddenError):
            password_reset.propose_reset_password("actor", target, session, proof)

    generated = password_reset.propose_reset_password("actor", "target", "current-session", proof)
    assert len(generated) == 16
    assert validate_password_strength(generated)


def test_managed_batch_rejects_all_if_last_admin_would_be_removed(mocker):
    db = MagicMock()
    db.begin.return_value = nullcontext()
    mocker.patch.object(managed_deletion, "Session", return_value=nullcontext(db))
    mocker.patch.object(managed_deletion, "lock_tenants")
    mocker.patch.object(managed_deletion, "locked_members", return_value={
        "actor": member("SU"), "administrator": member("ADMIN"), "regular": member("USER"),
    })
    mocker.patch.object(managed_deletion, "active_admin_count", return_value=1)
    delete = mocker.patch.object(managed_deletion, "delete_managed_user_records")
    with pytest.raises(RoleAssignmentConflict, match="last active tenant administrator"):
        managed_deletion._delete_records(db, "actor", "tenant", ["regular", "administrator"])
    delete.assert_not_called()


def test_managed_delete_preview_tolerates_missing_kb_counts(mocker):
    mocker.patch.object(managed_deletion, "get_user_tenant_by_user_id", return_value=member("ADMIN"))
    mocker.patch.object(managed_deletion, "list_personal_knowledge_bases", side_effect=RuntimeError)
    assert managed_deletion.preview_managed_deletion("actor", "tenant", ["one", "two"]) == {
        "user_count": 2, "personal_kb_owner_count": None, "personal_kb_count": None,
        "personal_knowledge_bases": None,
    }
    with pytest.raises(ValueError, match="1 and 500"):
        managed_deletion.preview_managed_deletion("actor", "tenant", ["one"] * 501)


def test_aidp_preview_counts_only_existing_personal_knowledge_bases(mocker):
    from management.services.knowledge_base.providers import shared_aidp

    mocker.patch.object(managed_deletion, "ENABLE_AIDP_KNOWLEDGE", True)
    mocker.patch.object(managed_deletion, "get_user_tenant_by_user_id", return_value=member("ADMIN"))
    candidates = mocker.patch.object(managed_deletion, "list_personal_knowledge_bases", return_value=[
        {"resource_id": "present", "owner_id": "one", "name": "Cached title"},
        {"resource_id": "legacy", "owner_id": "one", "name": "Legacy title"},
        {"resource_id": "missing", "owner_id": "two"},
    ])
    catalog = mocker.patch.object(
        shared_aidp.aidp_service, "fetch_all_aidp_knowledge_bases_impl",
        return_value={"value": [
            {"id": "present", "name": "Current title"}, {"kds_id": "legacy"}, {"kds_id": "other"},
        ]},
    )
    assert managed_deletion.preview_managed_deletion("actor", "tenant", ["one", "two"]) == {
        "user_count": 2, "personal_kb_owner_count": 1, "personal_kb_count": 2,
        "personal_knowledge_bases": [{
            "owner_id": "one", "knowledge_bases": [
                {"id": "present", "name": "Current title"}, {"id": "legacy", "name": "Legacy title"},
            ],
        }],
    }
    candidates.assert_called_once_with("tenant", ["one", "two"], use_aidp=True)
    catalog.assert_called_once()


def test_deletion_preview_distinguishes_empty_selection_impact_from_unavailable_details(mocker):
    mocker.patch.object(managed_deletion, "get_user_tenant_by_user_id", return_value=member("ADMIN"))
    mocker.patch.object(managed_deletion, "list_personal_knowledge_bases", return_value=[])

    assert managed_deletion.preview_managed_deletion("actor", "tenant", ["one", "one"]) == {
        "user_count": 1, "personal_kb_owner_count": 0, "personal_kb_count": 0, "personal_knowledge_bases": [],
    }


@pytest.mark.asyncio
async def test_personal_kb_failure_does_not_stop_next_cleanup(mocker):
    mocker.patch.object(managed_deletion, "_load_personal_kbs", return_value=[
        {"resource_type": "kb", "resource_id": "first", "owner_id": "one"},
        {"resource_type": "kb", "resource_id": "second", "owner_id": "two"},
    ])
    vector_db = mocker.patch.object(managed_deletion, "get_vector_db_core").return_value
    cleanup = mocker.patch.object(managed_deletion.KnowledgeBaseManagementService, "full_delete_knowledge_base",
                                  side_effect=[RuntimeError("external delete failed"), None])
    await managed_deletion._cleanup_personal_kbs("tenant", ["one", "two"])
    assert cleanup.await_count == 2
    cleanup.assert_awaited_with("second", vector_db, "two", keep_agent_references=True)
