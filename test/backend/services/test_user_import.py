# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Isolated upload bounds and temporary import state contracts."""

from io import BytesIO

import pytest
from openpyxl import Workbook, load_workbook

from management.services.identity.user_import import _choices, _role_options
from management.services.identity.user_import_cache import ImportBatchError, ImportCache
from management.services.identity.user_import_workbook import (
    INPUT_HEADERS, ImportRow, ImportWorkbookError, read_import_workbook, write_import_template, write_workbook,
)


@pytest.mark.parametrize(("data", "code"), [
    (b"not an excel file", "workbook_invalid"),
    (write_workbook(("Name", "Email")), "workbook_headers"),
    (write_workbook(INPUT_HEADERS), "workbook_empty"),
    (write_workbook(INPUT_HEADERS, [("Test", "test@example.com", "", "", "")] * 501), "workbook_row_limit"),
], ids=["invalid-archive", "wrong-headers", "empty", "too-many-rows"])
def test_rejects_invalid_workbooks(data, code):
    with pytest.raises(ImportWorkbookError, match=code):
        read_import_workbook(data)


@pytest.mark.parametrize("first_header", ["用户名", "姓名", "username", "name"])
def test_import_accepts_current_and_legacy_username_headers(first_header):
    headers = (first_header, "邮箱", "角色", "用户组", "密码") if first_header in ("用户名", "姓名") else (
        first_header, "email", "roles", "groups", "password",
    )
    row, = read_import_workbook(write_workbook(headers, [("User", "test@example.com", "", "", "")]))
    assert row.name == "User" and row.roles == ""


def test_workbook_output_is_literal_and_input_formulas_are_detected():
    value = "=1+2"
    data = write_workbook(INPUT_HEADERS, [(value, "test@example.com", "", "", " PassWord123 ")])
    workbook = load_workbook(BytesIO(data))
    try:
        assert workbook.active["A2"].value == value
        assert workbook.active["A2"].data_type == "s"
    finally:
        workbook.close()
    row = read_import_workbook(data)[0]
    assert row.password == " PassWord123 " and not row.invalid_cells

    authored = Workbook()
    authored.active.append(INPUT_HEADERS)
    authored.active.append([value, "test@example.com"])
    buffer = BytesIO()
    authored.save(buffer)
    assert read_import_workbook(buffer.getvalue())[0].invalid_cells == ("name",)


def test_template_keeps_instructions_and_sample_out_of_import_rows():
    template = write_import_template()
    with pytest.raises(ImportWorkbookError, match="workbook_empty"):
        read_import_workbook(template)

    book = load_workbook(BytesIO(template))
    try:
        assert book.sheetnames == ["Users", "填写说明与示例"]
        users, guide = book.worksheets
        assert tuple(cell.value for cell in users[1]) == INPUT_HEADERS
        assert users.max_row == 1
        assert all(cell.comment and cell.comment.text for cell in users[1])
        assert [guide.cell(line, 1).value for line in range(3, 8)] == list(INPUT_HEADERS)
        assert all(guide.cell(line, 2).value for line in range(3, 8))
        assert guide.cell(guide.max_row, 2).value == "sample.user@example.com"
        users.append(("Real User", "real.user@example.com", "", "", ""))
        filled = BytesIO()
        book.save(filled)
    finally:
        book.close()

    row, = read_import_workbook(filled.getvalue())
    assert (row.line, row.name, row.email, row.roles) == (2, "Real User", "real.user@example.com", "")


def test_role_codes_and_literal_group_names_are_tenant_scoped_inputs():
    row = ImportRow(2, "Name", "account@example.com", "开发者,USER, R10001", "Team，Ambiguous,Missing", "", ())
    issues = []
    roles, groups = _choices(
        row, {"Team": [7], "Ambiguous": [9, 10]}, issues, compound_names={}, role_options=_role_options({}),
    )
    assert roles == ("DEV", "USER") and groups == [7]
    assert [issue["code"] for issue in issues] == ["role_unknown", "group_ambiguous", "group_unknown"]


def test_password_result_is_consumed_only_after_successful_export_and_expires():
    owner = ("operator", "tenant")
    cache = ImportCache(ttl=1)
    batch = cache.prepare(owner, {"password": "TemporaryPassword123"})
    assert b"TemporaryPassword123" not in cache.entries[batch].data
    with pytest.raises(ImportBatchError, match="batch_unavailable"):
        cache.preview(batch, ("other", "tenant"))
    cache.finish(batch, owner, {"password": "TemporaryPassword123"})
    with pytest.raises(ZeroDivisionError):
        cache.consume_result(batch, owner, lambda _: 1 / 0)
    assert cache.consume_result(batch, owner, lambda row: row["password"]) == "TemporaryPassword123"
    with pytest.raises(ImportBatchError, match="batch_unavailable"):
        cache.consume_result(batch, owner, lambda row: row)

    short = ImportCache(ttl=0.02)
    expired = short.prepare(owner, {"rows": []})
    entry = short.entries.get(expired)
    if entry:
        entry.timer.join(timeout=1)
    assert expired not in short.entries


def test_import_accepts_live_tenant_custom_roles():
    row = ImportRow(2, "Name", "account@example.com", "开发者,测试，r10001,R9999", "", "", ())
    issues = []
    roles, _ = _choices(row, {}, issues, compound_names={}, role_options=_role_options({"R10001": "测试"}))
    assert roles == ("DEV", "R10001")
    assert issues == [{"code": "role_unknown", "value": "R9999"}]


def test_custom_role_name_resolves_to_its_id():
    row = ImportRow(2, "Name", "account@example.com", "测试", "", "", ())
    issues = []
    roles, _ = _choices(row, {}, issues, compound_names={}, role_options=_role_options({"R10001": "测试"}))
    assert roles == ("R10001",)
    assert not issues


@pytest.mark.parametrize(("code", "label"), [("ADMIN", "Administrator"), ("DEV", "Developer")])
def test_custom_name_cannot_shadow_builtin_code_or_label(code, label):
    options = _role_options({"R10001": code})
    for value in (code, code.lower(), label):
        row = ImportRow(2, "Name", "account@example.com", value, "", "", ())
        issues = []
        roles, _ = _choices(row, {}, issues, compound_names={}, role_options=options)
        assert roles == (code,)
        assert not issues


def test_import_requires_exact_custom_role_names_and_preserves_ids():
    options = _role_options({"R10001": "TEST", "R10002": "test", "R10003": "R10001", "R10004": "SU"})
    for value, expected in (("TEST", "R10001"), ("test", "R10002"), ("r10001", "R10001"), ("R10003", "R10003")):
        row = ImportRow(2, "Name", "account@example.com", value, "", "", ())
        issues = []
        roles, _ = _choices(row, {}, issues, compound_names={}, role_options=options)
        assert roles == (expected,)
        assert not issues

    row = ImportRow(2, "Name", "account@example.com", "Test,SU", "", "", ())
    issues = []
    roles, _ = _choices(row, {}, issues, compound_names={}, role_options=options)
    assert roles == ()
    assert issues == [{"code": "role_unknown", "value": value} for value in ("Test", "SU")]


def test_ambiguous_custom_role_does_not_grant_admin():
    row = ImportRow(2, "Name", "account@example.com", "管理员,SU,R10001", "", "", ())
    issues = []
    options = _role_options({"R10001": "管理员"})
    roles, _ = _choices(row, {}, issues, compound_names={}, role_options=options)
    assert roles == ("R10001",)
    assert issues == [{"code": "role_ambiguous", "value": "管理员"}, {"code": "role_unknown", "value": "SU"}]
