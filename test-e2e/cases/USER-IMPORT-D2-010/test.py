# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D2: atomic user import and lifecycle of the temporary password result."""

from types import SimpleNamespace

import pytest

from managed_user_http import INITIAL_PASSWORD, create_user
from user_import_http import TENANT, commit, import_client, native_runtime, preview, request, runtime, user_admin, workbook_rows

pytestmark = [pytest.mark.case_id("USER-IMPORT-D2-010"), pytest.mark.stage("D2")]


def test_import_updates_existing_roles_and_groups_without_changing_passwords(import_client):
    from sqlalchemy import select

    from infrastructure.rdb.client import get_db_session
    from management.db.identity.account import get_account, get_account_by_email
    from management.db.identity.group import add_user_to_group, query_group_ids_by_user_in_tenant
    from management.db.identity.models import TenantGroupInfo
    from management.utils.account_passwords import verify_password

    client, _ = import_client
    _, admin = create_user(client, "importer", "ADMIN")
    preserved, _ = create_user(client, "preserved", "DEV")
    replaced, _ = create_user(client, "replaced")
    with get_db_session() as db:
        ids = dict(db.execute(select(TenantGroupInfo.group_name, TenantGroupInfo.group_id).where(
            TenantGroupInfo.tenant_id == TENANT, TenantGroupInfo.group_name.in_(("Quality", "Night")),
        )).all())
    for uid in (preserved, replaced):
        add_user_to_group(ids["Night"], uid, "fixture")

    batch = preview(client, admin, [
        ("Set password", "set-password@example.com", "普通用户,DEV", "Quality,Night", "ChosenPassword234"),
        ("Generated password", "generated-password@example.com", "", "", ""),
        ("Preserved", "preserved@example.com", "", "", "IgnoringThis456"),
        ("Replaced", "replaced@example.com", "OPS", "Quality", "NotUsed456"),
    ])
    result = commit(client, admin, batch)
    assert result.status_code == 200, result.text
    result_data = result.json()["data"]
    assert result_data["summary"] == {"create": 2, "update": 2, "problem": 0, "total": 4}
    for row in result_data["rows"][:2]:
        account = get_account_by_email(row["email"])
        assert account["must_change_password"] and account["password_hash"] != row["password"]
        assert verify_password(row["password"], account["password_hash"])
        assert account["username"] == row["name"]
    assert result_data["rows"][0]["password"] == "ChosenPassword234"
    assert get_account(preserved)["roles"] == ["DEV"]
    assert get_account(replaced)["roles"] == ["OPS"]
    assert query_group_ids_by_user_in_tenant(preserved, TENANT) == [ids["Night"]]
    assert query_group_ids_by_user_in_tenant(replaced, TENANT) == [ids["Quality"]]
    for username in ("replaced", "preserved"):
        account = get_account_by_email(username + "@example.com")
        assert verify_password(INITIAL_PASSWORD, account["password_hash"])
        assert not account["must_change_password"]
    export = request(client, "GET", batch["batch_id"] + "/result", admin)
    assert export.status_code == 200 and export.headers["cache-control"] == "no-store"
    rows = workbook_rows(export.content)
    assert rows[0] == ("邮箱", "用户名", "角色", "用户组", "密码")
    assert [row[-1] for row in rows[1:]] == [
        result_data["rows"][0]["password"], result_data["rows"][1]["password"],
        "已有用户，密码不变", "已有用户，密码不变",
    ]
    assert request(client, "GET", batch["batch_id"] + "/result", admin).status_code == 404


def test_close_and_timeout_remove_results(import_client, monkeypatch):
    from management.services.permission.identity import user_import_cache

    client, cache = import_client
    _, admin = create_user(client, "expire-import", "ADMIN")
    clock = [10000.0]
    monkeypatch.setattr(user_import_cache, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    for outcome in ("close", "expire"):
        batch = preview(client, admin, [(f"{outcome} user", f"{outcome}-result@example.com", "", "", "")])
        assert commit(client, admin, batch).status_code == 200
        batch_id = batch["batch_id"]
        if outcome == "close":
            assert request(client, "DELETE", batch_id, admin).status_code == 204
        else:
            clock[0] += 600
        assert request(client, "GET", batch_id + "/result", admin).status_code == 404
        assert batch_id not in cache.entries


@pytest.mark.parametrize("order", ["join-first", "leave-first", "over-capacity"])
def test_full_group_swap_uses_final_memberships(import_client, monkeypatch, order):
    from sqlalchemy import select

    from infrastructure.rdb.client import get_db_session
    from management.db.identity import group
    from management.db.identity.account import get_account_by_email
    from management.db.identity.models import TenantGroupInfo

    client, _ = import_client
    _, admin = create_user(client, "swap-admin", "ADMIN")
    departing, _ = create_user(client, "swap-departing")
    with get_db_session() as db:
        ids = dict(db.execute(select(TenantGroupInfo.group_name, TenantGroupInfo.group_id).where(
            TenantGroupInfo.tenant_id == TENANT, TenantGroupInfo.group_name.in_(("Quality", "Night")),
        )).all())
    monkeypatch.setattr(group, "get_config_snapshot", lambda: {"MAX_GROUP_MEMBERS": 1})
    group.add_user_to_group(ids["Quality"], departing, "fixture")

    join = ("Joining User", "swap-joining@example.com", "", "Quality", "")
    leave = ("Ignored", "swap-departing@example.com", "", "Night", "")
    rows = [leave, join] if order == "leave-first" else [join, leave]
    if order == "over-capacity":
        rows.append(("Extra User", "swap-extra@example.com", "", "Quality", ""))
    response = commit(client, admin, preview(client, admin, rows))

    if order == "over-capacity":
        assert response.status_code == 429, response.text
        assert str(response.json()["code"]) == "120104"
        assert response.json()["details"]["resource"] == "group_members"
        assert group.query_group_ids_by_user_in_tenant(departing, TENANT) == [ids["Quality"]]
        assert get_account_by_email(join[1]) is None
        assert get_account_by_email("swap-extra@example.com") is None
    else:
        assert response.status_code == 200, response.text
        joining = get_account_by_email(join[1])["user_id"]
        assert group.query_group_ids_by_user_in_tenant(joining, TENANT) == [ids["Quality"]]
        assert group.query_group_ids_by_user_in_tenant(departing, TENANT) == [ids["Night"]]


def test_tenant_lock_stale_preview_last_admin_and_rollback(import_client, monkeypatch):
    from sqlalchemy import update

    from infrastructure.rdb.client import get_db_session
    from management.db.identity.account import get_account, get_account_by_email
    from management.db.identity.models import TenantGroupInfo
    from management.services.permission.identity import user_import
    from management.services.permission.identity.managed_deletion import bulk_user_operation

    client, _ = import_client
    admin_id, admin = create_user(client, "protected-admin", "ADMIN")
    _, super_admin = create_user(client, "operator", "SU")
    stale = preview(client, admin, [("User", "stale@example.com", "USER", "Quality", "")])
    with bulk_user_operation(TENANT):
        assert commit(client, admin, stale).json()["code"] == "USER_BULK_OPERATION_RUNNING"
    with get_db_session() as db:
        db.execute(update(TenantGroupInfo).where(
            TenantGroupInfo.tenant_id == TENANT, TenantGroupInfo.group_name == "Quality",
        ).values(group_name="Renamed"))
    assert commit(client, admin, stale).json()["code"] == "preview_changed"
    assert get_account_by_email("stale@example.com") is None
    last = preview(client, super_admin, [("Admin", "protected-admin@example.com", "USER", "", "")])
    assert commit(client, super_admin, last).json()["code"] == "last_admin"
    assert get_account(admin_id)["roles"] == ["ADMIN"]
    batch = preview(client, admin, [
        ("First", "rollback-first@example.com", "DEV", "Night", ""),
        ("Second", "rollback-second@example.com", "", "", ""),
    ])
    original = user_import.insert_user_tenant
    writes = []

    def fail_after_write(*args, **kwargs):
        member = original(*args, **kwargs)
        writes.append(member["user_id"])
        if len(writes) == 2:
            raise RuntimeError("injected transaction failure")
        return member

    monkeypatch.setattr(user_import, "insert_user_tenant", fail_after_write)
    assert commit(client, admin, batch).status_code == 500
    assert len(writes) == 2
    assert all(get_account(uid) is None for uid in writes)
    assert get_account(admin_id)["roles"] == ["ADMIN"]
