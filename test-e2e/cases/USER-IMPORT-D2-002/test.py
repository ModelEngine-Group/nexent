# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D2: tenant-scoped workbook previews and isolated information access."""

from io import BytesIO

import pytest
from openpyxl import load_workbook

from managed_user_http import create_user
from user_import_http import commit, import_client, native_runtime, preview, request, runtime, user_admin, workbook, workbook_rows

pytestmark = [pytest.mark.case_id("USER-IMPORT-D2-002"), pytest.mark.stage("D2")]


def test_workbook_template_and_preview_problems(import_client):
    from management.db.identity.account import get_account_by_email

    client, _ = import_client
    _, admin = create_user(client, "import-admin", "ADMIN")
    _, viewer = create_user(client, "import-reader", "USER")
    template = request(client, "GET", "template", admin)
    assert template.status_code == 200
    assert workbook_rows(template.content) == [("用户名", "邮箱", "角色", "用户组", "密码")]
    result = preview(client, admin, [
        ("New", "preview-new@example.com", "普通用户,DEV", "Quality,Night", "TempPassword123"),
        ("Update", "import-reader@example.com", "", "", "IgnoredPassword456"),
        ("Problems", "preview-bad@example.com", "R10001", "Duplicate,External", ""),
        ("Duplicate A", "Repeated@example.com", "", "", ""),
        ("Duplicate B", "repeated@example.com", "", "", ""),
    ])
    assert result["summary"] == {"create": 1, "update": 1, "problem": 3, "total": 5}
    assert [row["action"] for row in result["rows"]] == ["create", "update", "problem", "problem", "problem"]
    assert {issue["code"] for issue in result["rows"][2]["issues"]} == {
        "role_unknown", "group_ambiguous", "group_unknown",
    }
    assert all(row["issues"] == [{"code": "email_duplicate"}] for row in result["rows"][3:])
    assert "TempPassword123" not in str(result) and "IgnoredPassword456" not in str(result)
    issues = request(client, "GET", result["batch_id"] + "/problems", admin)
    assert issues.status_code == 200
    assert [row[1] for row in workbook_rows(issues.content)[1:]] == [
        "preview-bad@example.com", "Repeated@example.com", "repeated@example.com",
    ]
    assert commit(client, admin, result).json()["code"] == "preview_has_problems"
    assert get_account_by_email("preview-new@example.com") is None
    assert request(client, "GET", "template", viewer).status_code == 403
    assert request(client, "POST", "preview", viewer, data=b"invalid").status_code == 403
    assert request(client, "GET", "template", admin, tenant="tenant-other").status_code == 403
    oversized = request(client, "POST", "preview", admin, data=workbook([
        ("User", f"large-{index}@example.com", "", "", "") for index in range(501)
    ]))
    assert oversized.json()["code"] == "workbook_row_limit"


def test_preview_and_credentials_are_bound_to_the_administrator(import_client):
    client, _ = import_client
    _, admin = create_user(client, "import-owner", "ADMIN")
    _, other = create_user(client, "other-admin", "ADMIN")
    result = preview(client, admin, [("User", "private-batch@example.com", "", "", "")])
    assert commit(client, other, result).status_code == 404
    assert request(client, "DELETE", result["batch_id"], other).status_code == 204
    assert commit(client, admin, result).status_code == 200
    assert request(client, "GET", result["batch_id"] + "/result", other).status_code == 404
    assert request(client, "GET", result["batch_id"] + "/result", admin).status_code == 200


def test_template_guidance_does_not_create_sample_account(import_client):
    from management.db.identity.account import get_account_by_email

    client, _ = import_client
    _, admin = create_user(client, "template-admin", "ADMIN")
    template = request(client, "GET", "template", admin)
    assert template.status_code == 200
    empty = request(client, "POST", "preview", admin, data=template.content)
    assert empty.status_code == 400 and empty.json()["code"] == "workbook_empty"

    book = load_workbook(BytesIO(template.content))
    try:
        users, guide = book.worksheets
        assert all(cell.comment and cell.comment.text for cell in users[1])
        assert all(guide.cell(line, 2).value for line in range(3, 8))
        headers, example = list(guide.values)[-2:]
        assert headers == tuple(cell.value for cell in users[1])
        assert example[0] == "示例用户" and example[1] == "sample.user@example.com"
        users.append(("Real User", "template-user@example.com", "", "", ""))
        filled = BytesIO()
        book.save(filled)
    finally:
        book.close()

    checked = request(client, "POST", "preview", admin, data=filled.getvalue())
    assert checked.status_code == 200
    batch = checked.json()["data"]
    assert batch["summary"] == {"create": 1, "update": 0, "problem": 0, "total": 1}
    assert [row["email"] for row in batch["rows"]] == ["template-user@example.com"]
    assert get_account_by_email("template-user@example.com") is None
    executed = commit(client, admin, batch)
    assert executed.status_code == 200
    assert [(row["email"], row["roles"]) for row in executed.json()["data"]["rows"]] == [
        ("template-user@example.com", "USER"),
    ]
    assert get_account_by_email("template-user@example.com") is not None
    assert get_account_by_email(example[1]) is None


def test_import_rechecks_globally_unique_usernames(import_client):
    from sqlalchemy import update

    from infrastructure.rdb.client import get_db_session
    from management.db.identity.account import get_account_by_email
    from infrastructure.rdb.account_record import UserTenant

    client, _ = import_client
    _, admin = create_user(client, "names-admin", "ADMIN")
    foreign_id, foreign_token = create_user(client, "names-foreign")
    named = client.put("/api/user/username", headers={"Authorization": f"Bearer {foreign_token}"},
                       json={"username": "Occupied Name"})
    assert named.status_code == 200, named.text
    with get_db_session() as session:
        session.execute(update(UserTenant).where(UserTenant.user_id == foreign_id).values(tenant_id="tenant-other"))

    batch = preview(client, admin, [
        ("Within file", "names-one@example.com", "", "", ""),
        ("within FILE", "names-two@example.com", "", "", ""),
        ("occupied name", "names-occupied@example.com", "", "", ""),
    ])
    assert [row["issues"] for row in batch["rows"]] == [
        [{"code": "name_duplicate"}], [{"code": "name_duplicate"}], [{"code": "name_unavailable"}],
    ]
    assert "names-foreign@example.com" not in str(batch)
    assert commit(client, admin, batch).json()["code"] == "preview_has_problems"

    reader_id, reader = create_user(client, "names-reader")
    assert client.put("/api/user/username", headers={"Authorization": f"Bearer {reader}"},
                      json={"username": "Existing Name"}).status_code == 200
    update_batch = preview(client, admin, [
        ("Occupied Name", "names-reader@example.com", "DEV", "", ""),
        ("Fresh Import", "names-create@example.com", "", "", ""),
    ])
    assert [row["name"] for row in update_batch["rows"]] == ["Existing Name", "Fresh Import"]
    assert not any(row["issues"] for row in update_batch["rows"])
    assert commit(client, admin, update_batch).status_code == 200
    reader_account = get_account_by_email("names-reader@example.com")
    assert reader_account["user_id"] == reader_id and reader_account["username"] == "Existing Name"

    stale = preview(client, admin, [("Available", "names-stale@example.com", "", "", "")])
    assert stale["summary"]["create"] == 1
    claimant_id, claimant = create_user(client, "names-claimant")
    assert client.put("/api/user/username", headers={"Authorization": f"Bearer {claimant}"},
                      json={"username": "available"}).status_code == 200
    assert commit(client, admin, stale).json()["code"] == "preview_changed"
    assert get_account_by_email("names-stale@example.com") is None
    assert get_account_by_email("names-claimant@example.com")["user_id"] == claimant_id


def test_workbook_group_names_with_commas_require_explicit_resolution(import_client):
    from infrastructure.rdb.client import get_db_session
    from management.db.identity.account import get_account_by_email
    from management.db.identity.group import query_group_ids_by_user_in_tenant
    from infrastructure.rdb.account_record import TenantGroupInfo
    from user_import_http import TENANT

    client, _ = import_client
    _, admin = create_user(client, "import-comma-admin", "ADMIN")
    with get_db_session() as db:
        group = TenantGroupInfo(tenant_id=TENANT, group_name="Quality,Night", created_by="fixture")
        db.add(group)
        db.flush()
        group_id = group.group_id

    row = ("Literal Group", "literal-group@example.com", "", "Quality,Night", "")
    ambiguous = preview(client, admin, [row])
    assert ambiguous["rows"][0]["issues"] == [
        {"code": "group_delimiter_ambiguous", "value": "Quality,Night"},
    ]
    assert commit(client, admin, ambiguous).json()["code"] == "preview_has_problems"
    assert get_account_by_email(row[1]) is None
    quoted = preview(client, admin, [(*row[:3], '"Quality,Night"', "")])
    assert quoted["rows"][0]["groups"] == '"Quality,Night"'
    assert commit(client, admin, quoted).status_code == 200
    assert query_group_ids_by_user_in_tenant(get_account_by_email(row[1])["user_id"], TENANT) == [group_id]


def test_import_resolves_current_tenant_role_names(import_client):
    from infrastructure.rdb.client import get_db_session
    from management.db.identity.account import get_account_by_email
    from management.db.identity.models import Role
    from user_import_http import TENANT

    client, _ = import_client
    _, admin = create_user(client, "roles-importer", "ADMIN")
    with get_db_session() as db:
        db.add_all([
            Role(role_id="R90001", role_name="测试", tenant_id=TENANT, is_builtin=False),
            Role(role_id="R90002", role_name="测试", tenant_id="tenant-other", is_builtin=False),
            Role(role_id="R90003", role_name="已删除", tenant_id=TENANT, is_builtin=False, delete_flag="Y"),
            Role(role_id="R90004", role_name="DEV", tenant_id=TENANT, is_builtin=False),
            Role(role_id="R90005", role_name="TEST", tenant_id=TENANT, is_builtin=False),
            Role(role_id="R90006", role_name="test", tenant_id=TENANT, is_builtin=False),
        ])

    row = ("Role Import", "role-import@example.com", "DEV,测试,test", "", "")
    invalid = preview(client, admin, [(*row[:2], "已删除,R90002,Test", "", "")])
    assert invalid["rows"][0]["issues"] == [
        {"code": "role_unknown", "value": value} for value in ("已删除", "R90002", "Test")
    ]
    assert commit(client, admin, invalid).json()["code"] == "preview_has_problems"
    assert get_account_by_email(row[1]) is None

    batch = preview(client, admin, [row])
    assert batch["rows"][0]["issues"] == []
    with get_db_session() as db:
        db.query(Role).filter_by(tenant_id=TENANT, role_id="R90001").one().role_name = "测试组"
    assert commit(client, admin, batch).json()["code"] == "preview_changed"
    assert get_account_by_email(row[1]) is None

    updated = preview(client, admin, [(*row[:2], "DEV,测试组,test", "", "")])
    assert commit(client, admin, updated).status_code == 200
    assert get_account_by_email(row[1])["roles"] == ["DEV", "R90001", "R90006"]
