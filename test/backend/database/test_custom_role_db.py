# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant-scoped role reads using real SQLAlchemy queries and isolated test rows."""

from contextlib import nullcontext
from datetime import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from contracts.errors.exceptions import NotFoundException
from management.db.identity import custom_role as dao
from management.services.identity import custom_roles as service
from permission.authorization import store


@pytest.fixture
def role_db(mocker):
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("ATTACH DATABASE ':memory:' AS nexent")
        dao.Role.__table__.create(conn)
        dao.RolePermission.__table__.create(conn)
        with Session(conn) as db:
            for index, (code, name, tenant, deleted) in enumerate([
                ("SU", "Root", "", "N"), ("USER", "User", "", "N"), ("ADMIN", "Admin", "", "N"),
                ("R1", "Team B", "t", "N"), ("R2", "Team A", "t", "N"),
                ("R3", "Team C", "other", "N"), ("R4", "Team D", "t", "Y"),
            ]):
                db.add(dao.Role(role_id=code, role_name=name, tenant_id=tenant, is_builtin=tenant == "",
                                delete_flag=deleted, create_time=datetime(2026, 1, index + 1)))
            db.add(dao.RolePermission(role_permission_id=1, user_role="R1", tenant_id="t",
                                      permission_category="RESOURCE", permission_type="kb", permission_subtype="view"))
            db.flush()
            mocker.patch.object(dao, "get_db_session", side_effect=lambda: nullcontext(db))
            # PostgreSQL unnest is exercised separately from the portable queries.
            mocker.patch.object(dao, "_member_counts", return_value={"R1": 2, "R2": 7})
            yield db
    engine.dispose()


def test_visible_roles_pages_and_options(role_db):
    def rows(**kwargs):
        return service.list_roles("ADMIN", "t", "t", **kwargs)

    assert {r["role_id"] for r in rows()["roles"]} == {"ADMIN", "USER", "R1", "R2"}
    assert rows(role_type="builtin")["total"] == 2
    page = rows(role_type="custom", search="team", page=1, page_size=1, sort_by="user_count", sort_order="desc")
    assert (page["total"], page["roles"][0]["role_id"], page["roles"][0]["user_count"]) == (2, "R2", 7)
    assert [r["role_id"] for r in rows(role_type="custom", sort_by="create_time")["roles"]] == ["R1", "R2"]
    assert [r["role_id"] for r in service.get_role_options("ADMIN", "t", "t")] == ["ADMIN", "USER", "R2", "R1"]
    assert service.get_role_detail("ADMIN", "R1", "t", "t")["permissions"] == ["kb:view"]
    assert dao.role_names_for(["R1", "R4"]) == {"R1": "Team B"}
    assert dao.role_names_for([]) == {}


@pytest.mark.parametrize("code", ["R3", "R4", "SU", "R999"])
def test_hidden_roles_excluded_from_details_and_members(role_db, code):
    with pytest.raises(NotFoundException):
        service.get_role_detail("ADMIN", code, "t", "t")
    with pytest.raises(NotFoundException):
        service.list_role_members("ADMIN", code, "t", "t", 1, 10)


def test_live_role_checks_in_transaction(role_db):
    assert dao.live_custom_roles(role_db, "t") == {"R1": "Team B", "R2": "Team A"}
    assert dao.count_custom_roles_in_session(role_db, "t") == 2
    assert dao.custom_role_name_exists_in_session(role_db, "t", "Team B")
    assert not dao.custom_role_name_exists_in_session(role_db, "t", "Team B", exclude_role_id="R1")
    assert dao.custom_roles_available(role_db, "t", ["USER"])
    assert dao.custom_roles_available(role_db, "t", ["USER", "R1", "R2"])
    assert not dao.custom_roles_available(role_db, "t", ["R1", "R3", "R4"])
    assert service.is_assignable_custom_role("R1", "t")
    assert not service.is_assignable_custom_role("USER", "t")
    assert not service.is_assignable_custom_role("R3", "t")


def test_loader_keeps_tenant_on_permission_rows(role_db, mocker):
    mocker.patch("infrastructure.rdb.client.get_db_session", side_effect=lambda: nullcontext(role_db))
    grant, = store.load_role_permission_rows()
    assert (grant["tenant_id"], grant["user_role"], grant["permission_type"]) == ("t", "R1", "kb")


def test_loader_projects_only_resource_permissions(role_db, mocker):
    role_db.add(dao.RolePermission(
        role_permission_id=2, user_role="R1", tenant_id="t",
        permission_category="MENU", permission_type="kb", permission_subtype="view",
    ))
    role_db.flush()
    mocker.patch("infrastructure.rdb.client.get_db_session", side_effect=lambda: nullcontext(role_db))

    rows = store.load_role_permission_rows()

    assert rows == [{
        "user_role": "R1", "permission_category": "RESOURCE", "permission_type": "kb",
        "permission_subtype": "view", "tenant_id": "t",
    }]


def test_member_page_preserves_tenant_and_role_labels(mocker):
    db = mocker.Mock()
    mocker.patch.object(dao, "get_db_session", side_effect=lambda: nullcontext(db))
    mocker.patch.object(service, "get_role_record", return_value={"role_id": "R1"})
    count, page, names = mocker.Mock(), mocker.Mock(), mocker.Mock()
    count.scalar_one.return_value = 5
    page.scalars.return_value.all.return_value = [
        dao.UserAccount(user_id="u", user_email="a@example.org", user_roles=["USER", "R1"]),
    ]
    names.all.return_value = [("USER", "User"), ("R1", "Editor")]
    groups = mocker.Mock()
    groups.all.return_value = [("u", 2), ("u", 7)]
    display = mocker.Mock()
    display.all.return_value = [("u", "Alice")]
    db.execute.side_effect = [count, page, names, groups, display]
    data = service.list_role_members("ADMIN", "R1", "t", "t", 2, 3, "a@", [2, 5])
    assert data == {"total": 5, "users": [
        {"user_id": "u", "tenant_id": "t", "email": "a@example.org", "display_name": "Alice",
         "roles": ["USER", "R1"],
         "group_ids": [2, 7], "role_names": {"USER": "User", "R1": "Editor"}},
    ]}
    params = db.execute.call_args_list[1].args[0].compile().params.values()
    assert "t" in params and "%a@%" in params and ["R1"] in params
    for call in db.execute.call_args_list[:2]:
        assert [2, 5] in call.args[0].compile().params.values()
    membership_params = db.execute.call_args_list[3].args[0].compile().params.values()
    assert "t" in membership_params and ["u"] in membership_params and [2, 5] not in membership_params
    display_params = db.execute.call_args_list[4].args[0].compile().params.values()
    assert "t" in display_params and ["u"] in display_params

    page.scalars.return_value.all.return_value = []
    count.scalar_one.return_value = 0
    db.execute.side_effect = [count, page]
    assert service.list_role_members("ADMIN", "R1", "t", "t", 1, 10) == {"users": [], "total": 0}


def test_membership_counts_usage_and_sequence(mocker):
    db = mocker.Mock()
    db.execute.return_value.all.return_value = [("R1", 2), ("USER", 1)]
    assert dao._member_counts(db, "t") == {"R1": 2, "USER": 1}
    assert "t" in db.execute.call_args.args[0].compile().params.values()
    db.scalar.return_value = False
    assert not dao.role_is_in_use(db, "R1", "t")
    assert "t" in db.scalar.call_args.args[0].compile().params.values()
    db.execute.return_value.scalar_one.return_value = 10002
    assert dao.next_custom_role_id(db) == "R10002"


def test_tenant_role_exists_covers_builtin_custom_and_special(role_db):
    from management.db.identity.custom_role import tenant_role_exists

    # Ordinary built-ins are assignable everywhere; special identities are not.
    assert tenant_role_exists(role_db, "t", "ADMIN") is True
    assert tenant_role_exists(role_db, "t", "OPS") is True
    assert tenant_role_exists(role_db, "t", "SU") is False
    assert tenant_role_exists(role_db, "t", "ASSET_OWNER") is False
    # Live custom roles only inside their own tenant; soft-deleted ones never.
    assert tenant_role_exists(role_db, "t", "R1") is True
    assert tenant_role_exists(role_db, "other", "R1") is False
    assert tenant_role_exists(role_db, "t", "R4") is False
    assert tenant_role_exists(role_db, "t", "R999") is False
