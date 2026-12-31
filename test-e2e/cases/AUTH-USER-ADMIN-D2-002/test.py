# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D2: atomic managed-user deletion with real account and grant persistence."""

from unittest.mock import AsyncMock, Mock

import pytest

from local_auth_http import bearer, native_runtime, runtime
from managed_user_http import add_bulk_schema, create_user, user_admin

pytestmark = [pytest.mark.case_id("AUTH-USER-ADMIN-D2-002"), pytest.mark.stage("D2")]
TENANT = "tenant-native"
BATCH = "/api/users/batch-delete"


def selection(*uids):
    return {"tenant_id": TENANT, "user_ids": list(uids)}


def test_batch_rejects_invalid_selection_limit_and_busy_tenant(user_admin):
    from management.db.identity.account import get_account
    from management.services.identity.managed_deletion import bulk_user_operation

    actor, token = create_user(user_admin, "delete-su", "SU")
    admin, _ = create_user(user_admin, "last-admin", "ADMIN")
    regular, regular_token = create_user(user_admin, "delete-user")
    owner, _ = create_user(user_admin, "delete-owner", "ASSET_OWNER")
    second_su, _ = create_user(user_admin, "delete-second-su", "SU")
    headers = bearer(token)

    blocked = user_admin.post(BATCH, headers=headers, json=selection(actor, regular, owner, second_su))
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "USER_DELETION_REJECTED"
    assert {x["user_id"]: x["reason"] for x in blocked.json()["details"]["users"]} == {
        actor: "current_account", owner: "asset_owner", second_su: "super_admin",
    }
    single = user_admin.delete(f"/api/users/{actor}", headers=headers)
    assert single.status_code == 409
    assert single.json()["code"] == "USER_DELETION_REJECTED"
    assert single.json()["details"]["users"][0]["reason"] == "current_account"
    assert user_admin.delete(f"/api/users/{owner}", headers=headers).status_code == 409
    last_admin = user_admin.post(BATCH, headers=headers, json=selection(regular, admin))
    assert last_admin.status_code == 409
    assert last_admin.json()["code"] == "USER_LAST_ADMIN"
    assert user_admin.post(BATCH, headers=headers, json=selection(*([regular] * 501))).status_code == 422
    assert user_admin.post(BATCH, headers=bearer(regular_token), json=selection(actor)).status_code == 403
    with bulk_user_operation(TENANT):
        busy = user_admin.post(BATCH, headers=headers, json=selection(regular))
        assert busy.status_code == 409
        assert busy.json()["code"] == "USER_BULK_OPERATION_RUNNING"
    assert get_account(admin) is not None and get_account(regular) is not None


@pytest.mark.parametrize("use_aidp", [False, True], ids=["elasticsearch", "aidp"])
def test_batch_commits_cleanup_before_personal_kb_attempts_and_rolls_back_partial_writes(
    user_admin, monkeypatch, use_aidp,
):
    from sqlalchemy import text

    from infrastructure.rdb.client import get_db_session
    from management.db.identity.account import get_account
    from infrastructure.rdb.session_access import is_local_session_active
    from management.db.knowledge_base.repository import update_knowledge_record
    from management.services.knowledge_base import deprovision
    from management.services.knowledge_base.providers import shared_aidp
    from management.services.identity import managed_deletion
    from permission.authentication.session import extract_session_id_from_authorization

    add_bulk_schema()
    prefix = "aidp" if use_aidp else "es"
    _, token = create_user(user_admin, f"{prefix}-cleanup-admin", "ADMIN")
    first, first_access = create_user(user_admin, f"{prefix}-cleanup-first")
    second, _ = create_user(user_admin, f"{prefix}-cleanup-second")
    headers = bearer(token)
    original = managed_deletion.delete_managed_user_records

    def reject_second(user_id, actor, db):
        original(user_id, actor, db)
        if user_id == second:
            raise RuntimeError("injected database failure")

    with monkeypatch.context() as patch:
        patch.setattr(managed_deletion, "delete_managed_user_records", reject_second)
        assert user_admin.post(BATCH, headers=headers, json=selection(first, second)).status_code == 500
    assert get_account(first) is not None and get_account(second) is not None
    assert user_admin.get("/api/user/session", headers=bearer(first_access)).status_code == 200
    auth = bearer(first_access)
    session_id = extract_session_id_from_authorization(auth["Authorization"])
    assert is_local_session_active(session_id, first)

    params = {"tenant": TENANT, "first": first, "second": second, "prefix": prefix, "offset": 10 if use_aidp else 0}
    with get_db_session() as db:
        db.execute(text("""
            INSERT INTO nexent.knowledge_record_t
                (knowledge_id, tenant_id, index_name, created_by, updated_by, delete_flag, ingroup_permission, group_ids)
            VALUES (:offset + 1, :tenant, :prefix || '-kb-private', :first, :first, 'N', 'PRIVATE', '4'),
                   (:offset + 2, :tenant, :prefix || '-kb-shared', :first, :first, 'N', 'PRIVATE', ''),
                   (:offset + 3, :tenant, :prefix || '-kb-legacy-shared', :first, :first, 'N', 'EDIT', '4'),
                   (:offset + 4, :tenant, :prefix || '-kb-private-two', :second, :second, 'N', 'PRIVATE', ''),
                   (:offset + 5, :tenant, :prefix || '-kb-legacy-tenant-readable', :first, :first, 'N', 'READ_ONLY', '')
        """), params)
        db.execute(text("""
            UPDATE nexent.knowledge_record_t
            SET knowledge_name = CASE WHEN index_name = :prefix || '-kb-private'
                THEN 'Search notes' ELSE 'Search references' END
            WHERE index_name IN (:prefix || '-kb-private', :prefix || '-kb-private-two')
        """), params)
        db.execute(text("""
            UPDATE nexent.knowledge_record_t SET knowledge_sources = 'elasticsearch'
            WHERE tenant_id = :tenant AND created_by IN (:first, :second)
        """), params)
        db.execute(text("""
            INSERT INTO nexent.aidp_kb_permission_t
                (tenant_id, kb_id, owner_user_id, ingroup_permission, group_ids, resource_status, delete_flag)
            VALUES (:tenant, :prefix || '-aidp-private', :first, 'PRIVATE', '[]'::jsonb, 'ACTIVE', 'N'),
                   (:tenant, :prefix || '-aidp-private-two', :second, 'PRIVATE', '[]'::jsonb, 'ACTIVE', 'N'),
                   (:tenant, :prefix || '-aidp-legacy-shared', :second, 'READ_ONLY', '[4]'::jsonb, 'ACTIVE', 'N'),
                   (:tenant, :prefix || '-aidp-unified-shared', :first, 'PRIVATE', '[]'::jsonb, 'ACTIVE', 'N'),
                   (:tenant, :prefix || '-aidp-legacy-tenant-readable', :first, 'READ_ONLY', '[]'::jsonb, 'ACTIVE', 'N')
        """), params)
        db.execute(text("""
            INSERT INTO nexent.resource_grant_t (tenant_id, resource_type, resource_id)
            VALUES (:tenant, 'kb', :prefix || '-kb-shared'), (:tenant, 'aidp_kb', :prefix || '-aidp-unified-shared')
        """), params)
        db.execute(text("""
            INSERT INTO nexent.resource_grant_t (tenant_id, resource_type, resource_id, scope)
            VALUES (:tenant, 'kb', :prefix || '-kb-legacy-shared', 'groups')
        """), params)
        db.execute(text("""
            INSERT INTO nexent.user_token_info_t (token_id, user_id, access_key, created_by, updated_by, delete_flag)
            VALUES (:offset + 1, :first, :prefix || '-managed-fixture-key', :first, :first, 'N')
        """), params)

    if not use_aidp:
        assert update_knowledge_record({
            "index_name": f"{prefix}-kb-legacy-shared", "ingroup_permission": "PRIVATE",
            "group_ids": "", "user_id": first,
        })

    monkeypatch.setattr(managed_deletion, "ENABLE_AIDP_KNOWLEDGE", use_aidp)
    fetch_catalog = Mock(return_value={"value": [
        {"kds_id": f"{prefix}-aidp-private", "kds_name": "Catalog notes"},
        {"kds_id": f"{prefix}-aidp-private-two", "name": "Catalog references"},
        {"kds_id": f"{prefix}-aidp-legacy-shared"}, {"kds_id": f"{prefix}-aidp-unified-shared"},
        {"kds_id": f"{prefix}-aidp-legacy-tenant-readable"},
    ]})
    monkeypatch.setattr(shared_aidp.aidp_service, "fetch_all_aidp_knowledge_bases_impl", fetch_catalog)
    preview = user_admin.post(BATCH + "/preview", headers=headers, json=selection(first, second))
    source = "aidp" if use_aidp else "kb"
    title = "Catalog" if use_aidp else "Search"
    assert preview.json()["data"] == {
        "user_count": 2,
        "personal_kb_owner_count": 2,
        "personal_kb_count": 2 if use_aidp else 3,
        "personal_knowledge_bases": [
            {"owner_id": first, "knowledge_bases": [
                *([{"id": f"{prefix}-kb-legacy-shared", "name": f"{prefix}-kb-legacy-shared"}] if not use_aidp else []),
                {"id": f"{prefix}-{source}-private", "name": f"{title} notes"},
            ]},
            {"owner_id": second, "knowledge_bases": [
                {"id": f"{prefix}-{source}-private-two", "name": f"{title} references"},
            ]},
        ],
    }
    if use_aidp:
        fetch_catalog.assert_called_once()
        fetch_catalog.side_effect = RuntimeError("AIDP catalog unavailable")
        unavailable = user_admin.post(BATCH + "/preview", headers=headers, json=selection(first, second))
        assert unavailable.status_code == 200
        assert unavailable.json()["data"] == {
            "user_count": 2, "personal_kb_owner_count": None, "personal_kb_count": None,
            "personal_knowledge_bases": None,
        }
    else:
        fetch_catalog.assert_not_called()

    committed = []

    def verify_committed(resource_id):
        committed.append(get_account(first) is None and get_account(second) is None)
        if not resource_id.endswith("-two"):
            raise RuntimeError("injected individual cleanup failure")

    async def delete_es(resource_id, owner_id, actor, *, purpose):
        verify_committed(resource_id)
        return {
            "knowledge_id": 4, "index_name": resource_id, "delete_flag": "Y",
            "deletion_request": {
                "knowledge_id": 4, "index_name": resource_id, "phase": "deleted",
                "user_id": actor.user_id,
                "owner_cleanup": {"owner_user_id": owner_id, "actor_tenant_id": TENANT, "purpose": purpose},
            },
        }

    def delete_aidp(_tenant_id, resource_id, _owner_id):
        verify_committed(resource_id)
        return True

    remove_es = AsyncMock(side_effect=delete_es)
    remove_aidp = Mock(side_effect=delete_aidp)
    coordinator = Mock(admit_owner_cleanup=AsyncMock(), request_owner_cleanup=remove_es)
    monkeypatch.setattr(deprovision, "_coordinator", lambda: coordinator)
    monkeypatch.setattr(shared_aidp, "delete_personal_aidp_kb", remove_aidp)
    response = user_admin.post(BATCH, headers=headers, json=selection(first, second))
    assert response.status_code == 200, response.text
    assert response.json()["data"]["deleted_count"] == 2
    assert get_account(first) is None and get_account(second) is None
    assert committed and all(committed)
    assert not is_local_session_active(session_id, first)
    assert user_admin.get("/api/user/session", headers=bearer(first_access)).status_code == 401
    if use_aidp:
        assert [args for args, _ in remove_aidp.call_args_list] == [
            (TENANT, f"{prefix}-aidp-private", first), (TENANT, f"{prefix}-aidp-private-two", second),
        ]
        remove_es.assert_not_awaited()
        assert fetch_catalog.call_count == 2
    else:
        assert sorted((args[0], args[1]) for args, _ in remove_es.await_args_list) == [
            (f"{prefix}-kb-legacy-shared", first), (f"{prefix}-kb-private", first),
            (f"{prefix}-kb-private-two", second),
        ]
        assert coordinator.admit_owner_cleanup.await_args_list == remove_es.await_args_list
        assert all(kwargs == {"purpose": "user_deletion"} and args[2].tenant_id == TENANT
                   for args, kwargs in remove_es.await_args_list)
        remove_aidp.assert_not_called()
    with get_db_session() as db:
        assert db.scalar(text("SELECT delete_flag FROM nexent.user_token_info_t WHERE user_id = :uid"),
                         {"uid": first}) == "Y"
        assert db.scalar(text(
            "SELECT count(*) FROM nexent.resource_grant_t WHERE resource_id LIKE :prefix || '-%' AND delete_flag = 'N'",
        ), params) == (3 if use_aidp else 2)
        if not use_aidp:
            assert db.scalar(text(
                "SELECT updated_by FROM nexent.resource_grant_t WHERE resource_id = :prefix || '-kb-legacy-shared'"
                " AND delete_flag = 'Y'",
            ), params) == first
