# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the import plan, transaction, and result lifecycle with isolated persistence."""

from contextlib import nullcontext
from io import BytesIO
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from contracts.errors.exceptions import ForbiddenError, NotFoundException
from management.services.identity import user_import as importing
from management.services.identity.user_import_cache import ImportBatchError, ImportCache
from management.services.identity.user_import_workbook import INPUT_HEADERS, ImportRow, write_workbook

OWNER = ("owner", "tenant")


def row(line, name, email, *, roles="", groups="", password="", invalid_cells=()):
    return ImportRow(line, name, email, roles, groups, password, invalid_cells)


@pytest.fixture
def cache(mocker):
    # Use the real lifecycle with deterministic timer scheduling and explicit cleanup.
    timers = mocker.patch("management.services.identity.user_import_cache.Timer")
    cache = ImportCache(capacity=1)
    mocker.patch.object(importing, "_CACHE", cache)
    yield cache
    for key in tuple(cache.entries):
        cache.discard(key, OWNER)
    assert not cache.entries
    assert timers.return_value.cancel.called or not timers.called


@pytest.fixture
def store(mocker):
    session = mocker.Mock()
    session.begin.return_value = nullcontext()
    session.scalars.return_value = []
    mocker.patch.object(importing, "get_db_session", return_value=nullcontext(session))
    mocker.patch.object(importing, "Session", return_value=nullcontext(session))
    session.execute.side_effect = lambda query: {
        "user_account_t": session.accounts,
        "tenant_group_info_t": session.groups,
        "tenant_group_user_t": session.memberships,
    }.get(query.column_descriptions[0]["entity"].__tablename__, []) if query.is_select else []
    session.accounts = []
    session.groups = [("Team", 7), ("Old", 8)]
    session.memberships = [("owner", 8)]
    mocker.patch.object(importing, "username_keys", side_effect=lambda names, _: {name: name.lower() for name in names})
    mocker.patch.object(importing, "username_owners", return_value={})
    mocker.patch.object(importing, "tenant_exists", return_value=True)
    mocker.patch.object(importing, "get_user_tenant_by_user_id", return_value={"tenant_id": "tenant", "roles": ["ADMIN"]})
    mocker.patch.object(importing, "locked_members", return_value={"owner": {"tenant_id": "tenant", "roles": ["ADMIN"]}})
    mocker.patch.object(importing, "lock_tenants")
    mocker.patch.object(importing, "lock_username_writes")
    mocker.patch.object(importing, "lock_tenant_groups")
    mocker.patch.object(importing, "active_admin_count", return_value=2)
    mocker.patch.object(importing, "get_config_snapshot", return_value={"MAX_ADMINS_PER_TENANT": 3})
    lock = mocker.patch.object(importing, "bulk_user_operation", return_value=nullcontext(session))
    session.create = mocker.patch.object(importing, "create_account", return_value={"user_id": "new", "username": "New name"})
    session.membership = mocker.patch.object(importing, "insert_user_tenant")
    session.add_group = mocker.patch.object(importing, "add_user_to_group")
    session.write_roles = mocker.patch.object(importing, "write_roles")
    session.lock = lock
    return session


def existing(user_id, email, username, roles, tenant="tenant"):
    account = SimpleNamespace(user_id=user_id, user_email=email, username=username, user_roles=roles)
    return account, tenant


def preview(*rows):
    return importing.preview_import(OWNER, write_workbook(INPUT_HEADERS, [item.work_values() for item in rows]))


def workbook_rows(data):
    book = load_workbook(BytesIO(data), read_only=True)
    try:
        return list(book.active.values)
    finally:
        book.close()


def test_preview_reports_row_problems_without_exposing_passwords_or_other_tenant_ids(store, cache):
    store.accounts = [
        existing("owner", "owner@example.com", "Owner", ["ADMIN"]),
        existing("protected", "protected@example.com", "Protected", ["SU"]),
        existing("foreign", "foreign@example.com", "Foreign", ["USER"], "other"),
    ]
    importing.username_owners.return_value = {"taken": "foreign"}
    rows = [
        row(2, "", "not-an-email", password="weak", invalid_cells=("groups",)),
        row(3, "Taken", "foreign@example.com"),
        row(4, "Duplicate", "duplicate@example.com"),
        row(5, "duplicate", "DUPLICATE@example.com"),
        row(6, "", "owner@example.com", roles="USER"),
        row(7, "", "protected@example.com", roles=",", groups=","),
        row(8, "Clean", "new@example.com"),
        row(9, "not@a-name", "another@example.com"),
    ]
    plan = importing._plan(store, OWNER, rows)
    expected = [
        {"email_invalid", "cell_invalid", "name_invalid", "password_weak"},
        {"email_unavailable", "name_unavailable"},
        {"email_duplicate", "name_duplicate"},
        {"email_duplicate", "name_duplicate"},
        {"self_admin"},
        {"account_protected", "role_missing", "group_missing"},
        set(),
        {"name_invalid"},
    ]
    assert [{issue["code"] for issue in entry["issues"]} for entry in plan] == expected
    assert plan[1]["user_id"] is None

    result = preview(*rows)
    assert result["summary"] == {"total": 8, "create": 1, "update": 0, "problem": 7}
    assert all("password" not in entry and "user_id" not in entry for entry in result["rows"])
    exported = workbook_rows(importing.export_problems(OWNER, result["batch_id"]))
    assert exported[0] == INPUT_HEADERS
    assert len(exported) == 8
    assert "new@example.com" not in {entry[1] for entry in exported[1:]}
    with pytest.raises(ImportBatchError, match="preview_has_problems"):
        importing.execute_import(OWNER, result["batch_id"])
    store.create.assert_not_called()


@pytest.mark.parametrize("discard_after_write", [False, True])
def test_import_applies_roles_and_group_changes_without_resetting_existing_passwords(
    store, cache, mocker, discard_after_write,
):
    store.accounts = [existing("owner", "owner@example.com", "Owner", ["ADMIN"])]
    importing.username_owners.return_value = {"owner": "owner"}
    store.scalars.return_value = [8]
    passwords = mocker.patch.object(importing, "generate_temporary_password", return_value="GeneratedPass23")
    hashed = mocker.patch.object(importing, "hash_password", return_value="generated-hash")
    result = preview(
        row(2, "New name", "NEW@example.com", groups="Team"),
        row(3, "Owner", "owner@example.com", roles="ADMIN,DEV", groups="Team", password="ignored"),
    )
    batch = result["batch_id"]
    with pytest.raises(ImportBatchError, match="no_problem_rows"):
        importing.export_problems(OWNER, batch)

    if discard_after_write:
        original_finish = cache.finish

        def finish(*args):
            cache.discard(batch, OWNER)
            return original_finish(*args)

        mocker.patch.object(cache, "finish", side_effect=finish)

    response = importing.execute_import(OWNER, batch)
    assert response["summary"] == {"total": 2, "create": 1, "update": 1, "problem": 0}
    assert response["result_available"] is not discard_after_write
    assert [item["password"] for item in response["rows"]] == [
        "" if discard_after_write else "GeneratedPass23", "",
    ]
    assert [item["name"] for item in response["rows"]] == ["New name", "Owner"]
    assert importing.authorize_import(*OWNER) == OWNER
    assert [item[0][0] for item in store.add_group.call_args_list] == [7, 7]
    assert sum(not item.args[0].is_select for item in store.execute.call_args_list) == 1
    importing.lock_tenant_groups.assert_called_once_with(store, OWNER[1])
    passwords.assert_called_once_with()
    hashed.assert_called_once_with("GeneratedPass23")
    store.create.assert_called_once_with(
        "new@example.com", "generated-hash", db_session=store, created_by="owner",
        must_change_password=True, username="New name",
    )
    store.membership.assert_called_once_with("new", "tenant", created_by="owner", db_session=store, roles=["USER"])
    assert store.write_roles.call_args.args[-2:] == (["ADMIN", "DEV"], "owner")
    if not discard_after_write:
        sheet = workbook_rows(importing.export_result(OWNER, batch))
        assert sheet[1][-1] == "GeneratedPass23"
        assert sheet[2][-1] == "已有用户，密码不变"
    with pytest.raises(ImportBatchError, match="batch_unavailable"):
        importing.export_result(OWNER, batch)


def test_renamed_role_invalidates_preview_before_account_creation(store, cache, mocker):
    lookup = mocker.patch.object(importing, "live_custom_roles", return_value={"R10001": "测试"})
    batch = preview(row(2, "Reviewer", "reviewer@example.com", roles="测试"))
    assert batch["rows"][0]["issues"] == []
    lookup.return_value = {"R10001": "已改名"}
    with pytest.raises(ImportBatchError, match="preview_changed"):
        importing.execute_import(OWNER, batch["batch_id"])
    store.create.assert_not_called()
    store.membership.assert_not_called()


@pytest.mark.parametrize(("change", "code"), [
    ("account_changed", "preview_changed"),
    ("last_admin", "last_admin"),
    ("admin_limit", "admin_limit"),
])
def test_import_rechecks_preview_and_admin_limits_before_writing(store, cache, change, code):
    store.accounts = [existing("target", "target@example.com", "Target", ["ADMIN"])]
    if change == "admin_limit":
        prepared = preview(row(2, "New name", "new@example.com", roles="ADMIN", password="ChosenPass23"))
        importing.active_admin_count.return_value = 3
    else:
        prepared = preview(row(2, "Target", "target@example.com", roles="USER"))
        if change == "account_changed":
            store.accounts.clear()
        else:
            importing.active_admin_count.return_value = 1
    with pytest.raises(ImportBatchError, match=code):
        importing.execute_import(OWNER, prepared["batch_id"])
    store.create.assert_not_called()
    store.write_roles.assert_not_called()
    assert cache.preview(prepared["batch_id"], OWNER)


def test_import_batch_capacity_and_close_are_owned_and_expire(store, cache, mocker):
    batch = preview(row(2, "Name", "new@example.com"))["batch_id"]
    with pytest.raises(ImportBatchError, match="batch_capacity"):
        preview(row(2, "Another", "second@example.com"))
    importing.discard_import(("other", "tenant"), batch)
    assert cache.preview(batch, OWNER)
    importing.discard_import(OWNER, batch)
    with pytest.raises(ImportBatchError, match="batch_unavailable"):
        cache.preview(batch, OWNER)
    batch = preview(row(2, "Name", "new@example.com"))["batch_id"]
    mocker.patch("management.services.identity.user_import_cache.time.monotonic",
                 return_value=cache.entries[batch].expires_at)
    with pytest.raises(ImportBatchError, match="batch_unavailable"):
        cache.preview(batch, OWNER)


def test_import_rejects_missing_tenant_and_insufficient_scope(store):
    importing.tenant_exists.return_value = False
    with pytest.raises(NotFoundException):
        importing.authorize_import(*OWNER)
    with pytest.raises(ForbiddenError):
        importing.authorize_import("owner", "another")


@pytest.mark.parametrize(("cell", "selected_ids", "problem"), [
    ("Team，Old", [], "group_delimiter_ambiguous"),
    ('"Team"，"Old"', [7, 8], None),
    ('"Team，Old"', [9], None),
    ('"Team ""QA"""', [10], None),
    ('"Team，Old', [], "group_syntax"),
])
def test_group_preview_requires_unambiguous_workbook_syntax(store, cell, selected_ids, problem):
    store.groups.extend([("Team，Old", 9), ('Team "QA"', 10)])
    entry, = importing._plan(store, OWNER, [row(2, "New", "new@example.com", groups=cell)])
    assert entry["group_ids"] == selected_ids
    assert [issue["code"] for issue in entry["issues"]] == ([problem] if problem else [])
    if problem is None:
        assert entry["action"] == "create"
    assert all(call.args[0].column_descriptions[0]["entity"].__tablename__ != "tenant_group_user_t"
               for call in store.execute.call_args_list)


def test_update_username_does_not_participate_in_validation_or_create_collisions(store):
    store.accounts = [existing("target", "target@example.com", "Current", ["USER"])]
    entries = importing._plan(store, OWNER, [
        row(2, "Shared", "target@example.com", invalid_cells=("name",), roles="DEV"),
        row(3, "Shared", "new@example.com"),
    ])
    assert [(item["name"], item["action"], item["issues"]) for item in entries] == [
        ("Current", "update", []), ("Shared", "create", []),
    ]
    importing.username_keys.assert_called_once_with({"Shared"}, store)
