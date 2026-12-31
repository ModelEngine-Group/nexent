# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify authorization, database writes, and cleanup for managed user mutations."""

from contextlib import contextmanager, nullcontext

import pytest

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, ForbiddenError, NotFoundException, UnauthorizedError
from management.db.knowledge_base import personal_cleanup
from management.services.knowledge_base.providers import shared_aidp
from management.services.identity import managed_deletion as deletion
from management.services.identity import password_reset as reset
from management.services.identity import users


def member(role, tenant="tenant"):
    return {"roles": [role], "tenant_id": tenant, "user_email": "user@example.com"}


@pytest.fixture
def reset_session(mocker):
    mocker.patch.object(reset, "JWT_SECRET", "test-key-for-managed-password-resets")
    db = mocker.Mock()
    mocker.patch.object(reset, "get_db_session", return_value=nullcontext(db))
    members = {"actor": member("SU"), "target": member("USER", "another-tenant")}
    actor = {"token_version": 1}
    target = {"token_version": 2, "password_login_enabled": True, "password_hash": "stored-hash"}
    mocker.patch.object(reset, "locked_members", return_value=members)
    mocker.patch.object(reset, "get_user_tenant_by_user_id", side_effect=members.get)
    mocker.patch.object(reset, "get_account", side_effect=lambda user, _=None: {"actor": actor, "target": target}.get(user))
    mocker.patch.object(reset, "verify_login_password", return_value=True)
    proof = reset.verify_reset_actor("actor", "target", "session", "admin-password")
    return db, proof, members, actor, target


@pytest.mark.parametrize("scenario", ["success", "weak", "same", "concurrent", "replay", "invalid_proof", "actor_changed"])
def test_password_reset_only_revokes_sessions_after_a_successful_write(reset_session, mocker, scenario):
    db, proof, _, actor, target = reset_session
    same = mocker.patch.object(reset, "verify_password", return_value=scenario == "same")
    hash_password = mocker.patch.object(reset, "hash_password", return_value="replacement-hash")
    write = mocker.patch.object(reset, "change_password", return_value=scenario != "concurrent")
    revoke = mocker.patch.object(reset, "revoke_local_sessions_by_user")
    if scenario == "replay":
        target["token_version"] += 1
    elif scenario == "actor_changed":
        actor["token_version"] += 1
    elif scenario == "invalid_proof":
        proof = "invalid-proof"
    password = "weak" if scenario == "weak" else "ReplacementPass45"
    if scenario == "success":
        reset.reset_user_password("actor", "target", "session", proof, password)
    elif scenario in {"weak", "same"}:
        with pytest.raises(AppException) as error:
            reset.reset_user_password("actor", "target", "session", proof, password)
        assert error.value.error_code == (
            ErrorCode.PROFILE_PASSWORD_WEAK if scenario == "weak" else ErrorCode.PROFILE_PASSWORD_SAME_AS_OLD
        )
    else:
        expected = UnauthorizedError if scenario == "concurrent" else ForbiddenError
        with pytest.raises(expected):
            reset.reset_user_password("actor", "target", "session", proof, password)
    if scenario in {"success", "concurrent"}:
        same.assert_called_once_with(password, "stored-hash")
        hash_password.assert_called_once_with(password)
        write.assert_called_once_with(
            "target", "stored-hash", "replacement-hash", db_session=db,
            must_change_password=True, actor_id="actor",
        )
    else:
        write.assert_not_called()
    if scenario == "success":
        revoke.assert_called_once_with("target", db_session=db)
    else:
        revoke.assert_not_called()


def test_reset_refuses_missing_or_external_accounts_and_unconfigured_signing(reset_session, mocker):
    _, _, members, _, target = reset_session
    target["password_login_enabled"] = False
    with pytest.raises(AppException) as error:
        reset.verify_reset_actor("actor", "target", "session", "admin-password")
    assert error.value.error_code == ErrorCode.PROFILE_RESET_PASSWORD_UNAVAILABLE
    with pytest.raises(NotFoundException):
        reset.verify_reset_actor("actor", "absent", "session", "admin-password")
    with pytest.raises(ForbiddenError):
        reset.verify_reset_actor("actor", "actor", "session", "admin-password")
    target["password_login_enabled"] = True
    mocker.patch.object(reset, "JWT_SECRET", "")
    with pytest.raises(RuntimeError, match="not configured"):
        reset.verify_reset_actor("actor", "target", "session", "admin-password")


@pytest.mark.parametrize("scenario", ["busy", "success", "operation_failed", "unlock_failed"])
def test_bulk_lock_handles_conflict_and_always_releases_or_invalidates(mocker, scenario):
    connection = mocker.Mock()
    mocker.patch.object(deletion, "db_client", mocker.Mock())
    deletion.db_client.engine.connect.return_value = nullcontext(connection)
    connection.scalar.return_value = scenario != "busy"
    if scenario == "unlock_failed":
        connection.execute.side_effect = RuntimeError("lost connection")
    if scenario == "busy":
        with pytest.raises(deletion.BulkUserOperationBusy):
            with deletion.bulk_user_operation("tenant"):
                pytest.fail("Competing operation acquired the lock")
        connection.execute.assert_not_called()
        return
    if scenario == "operation_failed":
        with pytest.raises(ValueError, match="operation failed"):
            with deletion.bulk_user_operation("tenant"):
                raise ValueError("operation failed")
    else:
        with deletion.bulk_user_operation("tenant") as acquired:
            assert acquired is connection
    connection.rollback.assert_called_once()
    unlock, parameters = connection.execute.call_args.args
    assert "pg_advisory_unlock" in str(unlock)
    assert parameters == {"key": "tenant-bulk-user-operation:tenant"}
    assert connection.commit.call_count == (1 if scenario == "unlock_failed" else 2)
    assert connection.invalidate.called is (scenario == "unlock_failed")


@pytest.mark.parametrize("blocked", [True, False])
@pytest.mark.asyncio
async def test_managed_deletion_validates_entire_batch_and_cleans_up_after_commit(mocker, blocked):
    events = []
    ids = ["actor", "missing", "foreign", "platform", "owner", "target"] if blocked else ["target"]
    members = {
        "actor": member("SU"), "foreign": member("USER", "other"), "platform": member("SU"),
        "owner": member("ASSET_OWNER"), "target": member("USER"),
    }
    db = mocker.Mock()

    @contextmanager
    def transaction():
        yield
        events.append("committed")

    db.begin.side_effect = transaction
    mocker.patch.object(deletion, "bulk_user_operation", return_value=nullcontext(db))
    mocker.patch.object(deletion, "Session", return_value=nullcontext(db))
    mocker.patch.object(deletion, "get_user_tenant_by_user_id", return_value=members["actor"])
    mocker.patch.object(deletion, "locked_members", return_value=members)
    mocker.patch.object(deletion, "lock_tenants")
    mocker.patch.object(deletion, "active_admin_count", return_value=1)
    delete = mocker.patch.object(deletion, "delete_managed_user_records", side_effect=lambda *_: events.append("deleted"))

    mocker.patch.object(deletion, "ENABLE_AIDP_KNOWLEDGE", False)
    mocker.patch.object(deletion, "_load_personal_kbs", return_value=[
        {"owner_id": "target", "resource_id": "private-index"},
    ])
    prepare = mocker.patch.object(deletion, "prepare_private_cleanup", return_value="plan")

    async def cleanup(plan):
        assert plan == "plan"
        events.append("cleaned")

    clean = mocker.patch.object(deletion, "execute_cleanup", side_effect=cleanup)
    if blocked:
        with pytest.raises(deletion.UserDeletionRejected) as error:
            await deletion.delete_managed_users("actor", "tenant", ids)
        reasons = {entry["user_id"]: entry["reason"] for entry in error.value.users}
        assert reasons == {
            "actor": "current_account", "missing": "user_not_found", "foreign": "outside_tenant",
            "platform": "super_admin", "owner": "asset_owner",
        }
        assert all(entry["email"] is None for entry in error.value.users if entry["user_id"] in {"foreign", "missing"})
        delete.assert_not_called()
        clean.assert_not_awaited()
        assert events == []
    else:
        assert await deletion.delete_managed_users("actor", "tenant", ids + ids) == 1
        delete.assert_called_once_with("target", "actor", db)
        prepare.assert_awaited_once_with("target", "tenant", "actor", eligible_indexes={"private-index"})
        assert events == ["committed", "deleted", "committed", "cleaned"]


@pytest.mark.asyncio
async def test_aidp_cleanup_retains_agent_references_and_leaves_metadata_on_provider_failure(mocker):
    from management.services.tag.library import TagManagementService

    db = mocker.Mock()
    mocker.patch.object(shared_aidp, "get_db_session", return_value=nullcontext(db))
    remove = mocker.patch.object(shared_aidp.aidp_service, "delete_aidp_kb_impl", side_effect=[False, True])
    agent_references = mocker.patch.object(shared_aidp, "remove_tool_knowledge_references")
    bindings = mocker.patch.object(shared_aidp, "remove_conversation_knowledge_bindings")
    permissions = mocker.patch.object(shared_aidp, "soft_delete_permission")
    catalog = mocker.patch.object(shared_aidp, "invalidate_aidp_catalog_cache")
    details = mocker.patch.object(shared_aidp, "invalidate_aidp_kb_detail_cache")
    documents = mocker.patch.object(shared_aidp, "invalidate_aidp_doc_count_cache")
    tags = mocker.patch.object(TagManagementService, "cleanup_document_assignments_for_knowledge_base")
    mocker.patch.object(deletion, "_load_personal_kbs", return_value=[
        {"resource_type": "aidp_kb", "resource_id": "retained", "owner_id": "target"},
        {"resource_type": "aidp_kb", "resource_id": "removed", "owner_id": "target"},
    ])

    await deletion._cleanup_personal_kbs("tenant", ["target"])

    root = (shared_aidp.AIDP_SERVER_URL, shared_aidp.AIDP_API_KEY)
    assert [call.args[-1] for call in remove.call_args_list] == ["retained", "removed"]
    agent_references.assert_not_called()
    bindings.assert_called_once_with(db, kds_ids=["removed"])
    permissions.assert_called_once_with(kb_id="removed", tenant_id="tenant", updated_by="target")
    catalog.assert_called_once_with(*root)
    details.assert_called_once_with(*root, "removed")
    documents.assert_called_once_with(*root, "removed")
    tags.assert_called_once_with("tenant", "aidp", "removed", "target")


@pytest.mark.parametrize("use_aidp", [True, False])
def test_personal_kb_lookup_is_tenant_scoped_and_excludes_active_grants(mocker, use_aidp):
    db = mocker.Mock()
    mocker.patch.object(personal_cleanup, "get_db_session", return_value=nullcontext(db))
    kind = "aidp_kb" if use_aidp else "kb"
    entry = {"resource_type": kind, "resource_id": "private", "owner_id": "target", "name": "Notes"}
    db.execute.return_value.mappings.return_value = [entry]
    assert personal_cleanup.list_personal_knowledge_bases("tenant", ["target"], use_aidp=use_aidp) == [entry]
    query, parameters = db.execute.call_args.args
    assert parameters == {"tenant_id": "tenant", "user_ids": ["target"]}
    assert ("aidp_kb_permission_t" if use_aidp else "knowledge_record_t") in str(query)
    sql = str(query)
    assert "WHERE UPPER(personal.record->>'ingroup_permission') = 'PRIVATE'" in sql
    assert "group_ids" not in sql
    assert "NOT EXISTS" in sql and "grant_record.delete_flag = 'N'" in sql


def test_managed_record_removal_uses_one_transaction_and_aborts_if_membership_disappears(mocker):
    db = mocker.Mock()
    mark = mocker.patch.object(users, "mark_user_membership_deleted", side_effect=[False, True])
    operations = [
        mocker.patch.object(users, name)
        for name in (
            "remove_user_from_all_groups", "soft_delete_all_configs_by_user_id",
            "soft_delete_all_conversations_by_user", "soft_delete_all_oauth_accounts_by_user_id",
            "soft_delete_tokens_by_user", "revoke_local_sessions_by_user",
            "revoke_cas_sessions_by_account_id", "delete_account",
        )
    ]
    with pytest.raises(NotFoundException):
        users.delete_managed_user_records("target", "actor", db)
    assert all(not operation.called for operation in operations)
    users.delete_managed_user_records("target", "actor", db)
    mark.assert_called_with(db, "target", "actor")
    assert all(operation.call_count == 1 and operation.call_args.kwargs["db_session"] is db for operation in operations)
