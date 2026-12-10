# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D2: tenant-scoped workbook previews and isolated information access."""

import pytest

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
