# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for custom role validation and persistence helpers."""

import logging
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from contracts.errors.exceptions import ForbiddenError, NotFoundException, ValidationError
from management.db.identity.models import Role
from management.services.identity import custom_roles


def test_split_permission_accepts_catalog_points_and_ignores_unknown(caplog):
    assert custom_roles._split_permission("kb:edit") == ("kb", "edit")
    assert custom_roles._split_permission("tenant.invite:create") == ("tenant.invite", "create")
    with caplog.at_level(logging.WARNING):
        assert custom_roles._split_permission("kb:read") is None
    assert "Ignoring unknown permission point" in caplog.text


class FakeQuery:
    def filter(self, *args, **kwargs):
        return self

    def delete(self):
        return 0


class FakeSession:
    def __init__(self):
        self.added = []

    def query(self, model):
        return FakeQuery()

    def add(self, row):
        self.added.append(row)


def test_save_permissions_skips_unknown_points_and_writes_menus(caplog):
    session = FakeSession()
    custom_roles._save_permissions(
        session,
        "R10001",
        "tenant-a",
        ["kb:view", "kb:read", " KB:VIEW "],
        ["/knowledges", "/knowledges", "/memory", "/unknown-page"],
    )
    resources = [row for row in session.added if row.permission_category == "RESOURCE"]
    menus = [row for row in session.added if row.permission_category == "VISIBILITY"]
    assert len(resources) == 1
    assert {(row.permission_type, row.permission_subtype) for row in resources} == {("kb", "view")}
    assert {row.permission_subtype for row in menus} == {"/knowledges", "/memory"}
    assert "Ignoring unknown menu route /unknown-page" in caplog.text
    assert all(row.tenant_id == "tenant-a" for row in session.added)


def test_role_detail_returns_rows_for_ordinary_builtin(monkeypatch):
    monkeypatch.setattr(
        custom_roles,
        "get_role_permission_rows",
        lambda role_id: [
            {"permission_category": "RESOURCE", "permission_type": "kb", "permission_subtype": "view"},
            {"permission_category": "VISIBILITY", "permission_type": "LEFT_NAV_MENU", "permission_subtype": "/knowledges"},
        ],
    )
    detail = custom_roles._role_detail({"role_id": "DEV", "is_builtin": True})
    assert detail["permissions"] == ["kb:view"]
    assert detail["menus"] == ["/knowledges"]


@pytest.mark.parametrize(
    "role_id,granted,expected_menus",
    [
        ("ADMIN", {"user:view", "ops.dashboard:read"}, [menu.route for menu in custom_roles.MENUS]),
        ("OPS", {"user:view", "ops.dashboard:read"}, ["/resource-manage"]),
    ],
)
def test_role_detail_reports_effective_grants_for_admin_and_ops(
    role_id, granted, expected_menus, monkeypatch
):
    monkeypatch.setattr(
        custom_roles,
        "get_role_permission_rows",
        lambda role: [
            {"permission_category": "VISIBILITY", "permission_type": "LEFT_NAV_MENU", "permission_subtype": "/resource-manage"},
            {"permission_category": "VISIBILITY", "permission_type": "LEFT_NAV_MENU", "permission_subtype": "ops-dashboard"},
        ],
    )
    monkeypatch.setattr(
        custom_roles, "permissions_for_roles", lambda roles, tenant: set(granted)
    )
    detail = custom_roles._role_detail({"role_id": role_id, "is_builtin": True})
    # Only catalog points surface; ops-only grants stay out of the matrix.
    assert detail["permissions"] == ["user:view"]
    assert detail["menus"] == sorted(expected_menus)


def test_role_manager_rules():
    custom_roles._require_role_manager(["ADMIN"], "tenant-a", "tenant-a")
    custom_roles._require_role_manager(["SU"], "tenant-b", "tenant-a")
    with pytest.raises(ForbiddenError):
        custom_roles._require_role_manager(["DEV"], "tenant-a", "tenant-a")
    with pytest.raises(ForbiddenError):
        custom_roles._require_role_manager(["R10001"], "tenant-a", "tenant-a")
    with pytest.raises(ForbiddenError):
        custom_roles._require_role_manager(["ADMIN"], "tenant-b", "tenant-a")


def test_role_record_payload_exposes_audit_fields_and_user_count():
    from management.db.identity.custom_role import _role_to_dict

    role = Role(
        role_id="R10001",
        tenant_id="tenant-a",
        role_name="内容审核员",
        description="审核内容",
        is_builtin=False,
        delete_flag="N",
    )
    payload = _role_to_dict(role, user_count=3)
    assert payload["role_id"] == "R10001"
    assert payload["user_count"] == 3
    assert "delete_flag" not in payload
    assert "create_time" in payload and "update_time" in payload

@pytest.fixture
def transaction(mocker):
    db = mocker.Mock()
    # _locked_role selects by role code and locks the row; the technical
    # primary key is never used for lookups.
    record = SimpleNamespace(role_id="R10001", tenant_id="t", description="", is_builtin=False, delete_flag="N")
    db.role_record = record
    db.execute.return_value.scalars.return_value.first.return_value = record
    mocker.patch.object(custom_roles, "get_db_session", return_value=nullcontext(db))
    mocker.patch.object(custom_roles, "refresh_permissions")
    mocker.patch.object(custom_roles, "api_only_account", return_value=False)
    mocker.patch.object(custom_roles, "write_roles")
    mocker.patch.object(custom_roles, "locked_members", return_value={
        "a": {"user_id": "a", "tenant_id": "t", "roles": ["USER"]},
        "b": {"user_id": "b", "tenant_id": "t", "roles": ["DEV", "R10001"]},
        "c": {"user_id": "c", "tenant_id": "other", "roles": ["DEV"]},
        "d": {"user_id": "d", "tenant_id": "t", "roles": ["R10001"]},
        "su": {"user_id": "su", "tenant_id": "t", "roles": ["SU"]},
    })
    return db


def test_bind_preserves_other_roles_deduplicates_and_reports_skips(transaction):
    result = custom_roles.bind_role_users("ADMIN", "R10001", "t", "actor", "t", ["a", "a", "b", "c", "su"])
    assert result["bound"] == ["a"]
    assert result["skipped"] == ["b"]
    assert [item["user_id"] for item in result["failed"]] == ["c", "su"]
    custom_roles.write_roles.assert_called_once()
    assert custom_roles.write_roles.call_args.args[2] == ("USER", "R10001")


@pytest.mark.parametrize("case,error", [("builtin", ForbiddenError), ("deleted", NotFoundException),
                                        ("foreign", NotFoundException), ("missing", NotFoundException)])
def test_only_active_local_custom_roles_are_mutable(transaction, case, error):
    record = transaction.role_record
    if case == "missing":
        transaction.execute.return_value.scalars.return_value.first.return_value = None
    elif case == "deleted":
        record.delete_flag = "Y"
    elif case == "builtin":
        record.is_builtin = True
    else:
        record.tenant_id = "elsewhere"
    for operation, arg in [(custom_roles.bind_role_users, ["a"]), (custom_roles.unbind_role_user, "b")]:
        with pytest.raises(error):
            operation("ADMIN", "R10001", "t", "actor", "t", arg)
    custom_roles.write_roles.assert_not_called()


def test_unbind_keeps_another_role_and_ignores_missing_assignment(transaction):
    for member, expected in [("b", ["DEV"]), ("a", ["USER"])]:
        result = custom_roles.unbind_role_user("ADMIN", "R10001", "t", "actor", "t", member)
        assert result == {"user_id": member, "roles": expected}
    custom_roles.write_roles.assert_called_once()
    assert custom_roles.write_roles.call_args.args[2] == ["DEV"]
    with pytest.raises(ValidationError, match="at least one"):
        custom_roles.unbind_role_user("ADMIN", "R10001", "t", "actor", "t", "d")
    with pytest.raises(NotFoundException):
        custom_roles.unbind_role_user("ADMIN", "R10001", "t", "actor", "t", "c")


def test_virtual_member_cannot_receive_an_additional_role(transaction):
    custom_roles.api_only_account.return_value = True
    result = custom_roles.bind_role_users("ADMIN", "R10001", "t", "actor", "t", ["a"])
    assert result["failed"][0]["user_id"] == "a"
    custom_roles.write_roles.assert_not_called()


def test_delete_checks_usage_in_the_write_transaction(transaction, mocker):
    used = mocker.patch.object(custom_roles, "role_is_in_use", return_value=True)
    with pytest.raises(ValidationError, match="in use"):
        custom_roles.delete_role("ADMIN", "R10001", "t", "actor", "t")
    used.assert_called_once_with(transaction, "R10001", "t")
    assert transaction.role_record.delete_flag == "N"
    custom_roles.refresh_permissions.assert_not_called()
    used.return_value = False
    custom_roles.delete_role("ADMIN", "R10001", "t", "actor", "t")
    assert transaction.role_record.delete_flag == "Y"
    transaction.query.return_value.filter.return_value.delete.assert_called_once()
    custom_roles.refresh_permissions.assert_called_once()


@pytest.mark.parametrize("name", ["  ", "x" * 51, "a<b", "a>b", "a\nb"])
def test_invalid_name_prevents_creation(transaction, name):
    with pytest.raises(ValidationError):
        custom_roles.create_role("ADMIN", "t", "actor", "t", role_name=name, description=None,
                                 permissions=[], menus=[], user_ids=[])
    transaction.add.assert_not_called()


def test_create_with_members_and_cap(transaction, mocker):
    duplicate = mocker.patch.object(custom_roles, "custom_role_name_exists_in_session", return_value=True)
    count = mocker.patch.object(custom_roles, "count_custom_roles_in_session", return_value=50)
    mocker.patch.object(custom_roles, "next_custom_role_id", return_value="R10001")
    mocker.patch.object(custom_roles, "_load_role", return_value={"role_id": "R10001"})

    def create():
        return custom_roles.create_role(
            "ADMIN", "t", "actor", "t", role_name=" " + "x" * 50, description=None,
            permissions=["model:use"], menus=[], user_ids=["a", "a"],
        )

    with pytest.raises(ValidationError, match="already exists"):
        create()
    duplicate.return_value = False
    with pytest.raises(ValidationError, match="limit"):
        create()
    transaction.add.assert_not_called()
    count.return_value = 49
    assert create()["role_id"] == "R10001"
    assert transaction.add.call_args_list[0].args[0].role_name == "x" * 50
    custom_roles.write_roles.assert_called_once()
    custom_roles.refresh_permissions.assert_called_once()


def test_partial_update_preserves_hidden_menu(transaction, mocker):
    mocker.patch.object(custom_roles, "get_role_record", return_value={
        "role_id": "R10001", "role_name": "editor", "is_builtin": False,
    })
    mocker.patch.object(custom_roles, "get_role_permission_rows", return_value=[
        {"permission_category": "VISIBILITY", "permission_type": "LEFT_NAV_MENU", "permission_subtype": "/agents"},
    ])
    mocker.patch.object(custom_roles, "custom_role_name_exists_in_session", return_value=False)
    save = mocker.patch.object(custom_roles, "_save_permissions")
    custom_roles.update_role("ADMIN", "R10001", "t", "actor", "t", role_name=None, description=None,
                             permissions=["kb:view"], menus=None)
    save.assert_called_once_with(transaction, "R10001", "t", ["kb:view"], ["/agents"], [])
    assert transaction.role_record.update_time is not None
    custom_roles.refresh_permissions.assert_called_once()


@pytest.mark.parametrize("record,error", [
    (None, NotFoundException),
    ({"is_builtin": True}, ForbiddenError),
    ({"is_builtin": False, "role_name": "Editor"}, ValidationError),
])
def test_rejected_update_never_publishes(transaction, mocker, record, error):
    mocker.patch.object(custom_roles, "get_role_record", return_value=record)
    mocker.patch.object(custom_roles, "custom_role_name_exists_in_session", return_value=True)
    with pytest.raises(error):
        custom_roles.update_role("ADMIN", "R10001", "t", "actor", "t", role_name="Taken",
                                 description=None, permissions=[], menus=[])
    transaction.add.assert_not_called()
    custom_roles.refresh_permissions.assert_not_called()


def test_menu_only_update_preserves_permission_and_allows_clear(transaction, mocker):
    mocker.patch.object(custom_roles, "get_role_record", return_value={
        "role_id": "R10001", "role_name": "Editor", "is_builtin": False,
    })
    mocker.patch.object(custom_roles, "get_role_permission_rows", return_value=[
        {"permission_category": "RESOURCE", "permission_type": "kb", "permission_subtype": "view"},
        {"permission_category": "VISIBILITY", "permission_type": "LEFT_NAV_MENU", "permission_subtype": "/agents"},
    ])
    mocker.patch.object(custom_roles, "custom_role_name_exists_in_session", return_value=False)
    save = mocker.patch.object(custom_roles, "_save_permissions")
    custom_roles.update_role("ADMIN", "R10001", "t", "actor", "t", role_name=" New ",
                             description="about", permissions=None, menus=[])
    save.assert_called_once_with(transaction, "R10001", "t", ["kb:view"], [], [])
    assert transaction.role_record.role_name == "New"
    assert transaction.role_record.description == "about"
    custom_roles.refresh_permissions.assert_called_once()

def test_hidden_tabs_round_trip_without_removing_grants(monkeypatch):
    session = FakeSession()
    custom_roles._save_permissions(
        session, "R10001", "t", ["group:view"], ["/resource-manage"],
        ["resource.groups", "resource.groups", "repository.review"],
    )
    monkeypatch.setattr(custom_roles, "get_role_permission_rows", lambda _: [vars(row) for row in session.added])
    detail = custom_roles._role_detail({"role_id": "R10001", "is_builtin": False})
    assert detail["permissions"] == ["group:view"]
    assert detail["menus"] == ["/resource-manage"]
    assert detail["hidden_tabs"] == ["resource.groups", "repository.review"]
    with pytest.raises(custom_roles.ValidationError, match="Unknown menu tab"):
        custom_roles._save_permissions(session, "R10001", "t", [], [], ["resource.roles"])


def test_role_update_preserves_omitted_hidden_tabs_and_can_clear_them(transaction, mocker):
    mocker.patch.object(custom_roles, "get_role_record", return_value={
        "role_id": "R10001", "role_name": "Editor", "is_builtin": False,
    })
    mocker.patch.object(custom_roles, "get_role_permission_rows", return_value=[
        {"permission_category": "RESOURCE", "permission_type": "user", "permission_subtype": "view"},
        {"permission_category": "VISIBILITY", "permission_type": "LEFT_NAV_MENU", "permission_subtype": "/resource-manage"},
        {"permission_category": "VISIBILITY", "permission_type": "HIDDEN_TAB", "permission_subtype": "resource.users"},
    ])
    mocker.patch.object(custom_roles, "custom_role_name_exists_in_session", return_value=False)
    save = mocker.patch.object(custom_roles, "_save_permissions")
    args = ("ADMIN", "R10001", "t", "actor", "t")
    custom_roles.update_role(*args, role_name=None, description=None, permissions=None, menus=[])
    save.assert_called_with(transaction, "R10001", "t", ["user:view"], [], ["resource.users"])
    custom_roles.update_role(*args, role_name=None, description=None, permissions=None, menus=None, hidden_tabs=[])
    save.assert_called_with(transaction, "R10001", "t", ["user:view"], ["/resource-manage"], [])


def test_tab_visibility_combines_only_matching_routes_and_permissions():
    from permission.authorization.catalog.tab_visibility import effective_hidden_tabs

    def row(role, kind, value):
        return {"user_role": role, "permission_category": "VISIBILITY" if kind.isupper() else "RESOURCE",
                "permission_type": kind, "permission_subtype": value}

    assert effective_hidden_tabs([]) == []
    rows = [row("A", "LEFT_NAV_MENU", "/resource-manage"), row("A", "group", "view"),
            row("A", "HIDDEN_TAB", "resource.groups"), row("A", "HIDDEN_TAB", "repository.review"),
            row("B", "LEFT_NAV_MENU", "/resource-manage"), row("B", "user", "view"),
            row("C", "group", "view"), row("B", "mcp_market", "audit")]
    assert effective_hidden_tabs(rows) == ["repository.review", "resource.groups"]
    rows.append(row("B", "LEFT_NAV_MENU", "/resource-space"))
    assert effective_hidden_tabs(rows) == ["resource.groups"]
    rows.append(row("B", "group", "view"))
    assert effective_hidden_tabs(rows) == []
    rows.append(row("B", "HIDDEN_TAB", "resource.groups"))
    assert effective_hidden_tabs(rows) == ["resource.groups"]


def test_save_permissions_completes_catalog_dependencies():
    """A stored grant must carry the prerequisites its operations check."""
    session = FakeSession()
    custom_roles._save_permissions(session, "R10001", "tenant-a", ["agent:edit"], [])
    resources = {
        (row.permission_type, row.permission_subtype)
        for row in session.added if row.permission_category == "RESOURCE"
    }
    assert resources == {("agent", "edit"), ("agent", "view"), ("model", "use")}


def test_save_permissions_dependency_closure_is_transitive_and_deduplicated():
    session = FakeSession()
    custom_roles._save_permissions(
        session, "R10001", "tenant-a",
        ["agent_market:create", "agent:edit", "agent:view", " AGENT:EDIT "], [],
    )
    resources = {
        (row.permission_type, row.permission_subtype)
        for row in session.added if row.permission_category == "RESOURCE"
    }
    # agent_market:create -> agent_market:view + agent:view;
    # agent:edit -> agent:view + model:use.
    assert resources == {
        ("agent_market", "create"), ("agent_market", "view"),
        ("agent", "edit"), ("agent", "view"), ("model", "use"),
    }
    assert len([row for row in session.added if row.permission_category == "RESOURCE"]) == 5


def test_save_permissions_view_only_grant_stays_unchanged():
    session = FakeSession()
    custom_roles._save_permissions(session, "R10001", "tenant-a", ["kb:view", "model:use"], [])
    resources = {
        (row.permission_type, row.permission_subtype)
        for row in session.added if row.permission_category == "RESOURCE"
    }
    assert resources == {("kb", "view"), ("model", "use")}
