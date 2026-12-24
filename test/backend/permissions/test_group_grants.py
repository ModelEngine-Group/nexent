# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from infrastructure.rdb.account_record import TenantGroupInfo
from infrastructure.rdb.base import SCHEMA
from infrastructure.rdb.knowledge_search_records import KnowledgeRecord
from infrastructure.rdb.resource_grants import ResourceGrant
from infrastructure.rdb.skill_execution_records import SkillInfo
from management.api.permission import grants as grant_api
from management.services.permission import group_grants
from permission.authorization.grants import GrantAction, GrantScope, ResourceType
from permission.authorization.models import CurrentUser

TENANT = "tenant"


@pytest.fixture
def database(monkeypatch):
    """In-memory rows for two resource types; the other resource tables cannot be created on SQLite."""
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {SCHEMA: None}})
    with engine.begin() as connection:
        for model in (TenantGroupInfo, KnowledgeRecord, SkillInfo, ResourceGrant):
            model.__table__.create(connection)
        # delete_flag is spelled out on every row: a shared default bind would overwrite explicit values.
        connection.execute(insert(TenantGroupInfo), [
            {"group_id": 1, "tenant_id": TENANT, "group_name": "One", "delete_flag": "N"},
            {"group_id": 2, "tenant_id": "other", "group_name": "Foreign", "delete_flag": "N"},
            {"group_id": 3, "tenant_id": TENANT, "group_name": "Deleted", "delete_flag": "Y"},
            {"group_id": 4, "tenant_id": TENANT, "group_name": "Empty", "delete_flag": "N"},
        ])
        connection.execute(insert(KnowledgeRecord), [
            {"knowledge_id": 1, "index_name": "handbook", "knowledge_name": "Handbook", "tenant_id": TENANT,
             "delete_flag": "N"},
            {"knowledge_id": 2, "index_name": "archived", "knowledge_name": "Archived", "tenant_id": TENANT,
             "delete_flag": "Y"},
            {"knowledge_id": 3, "index_name": "foreign", "knowledge_name": "Foreign", "tenant_id": "other",
             "delete_flag": "N"},
        ])
        connection.execute(insert(SkillInfo), [
            {"skill_id": 7, "skill_name": "Writer", "tenant_id": TENANT, "delete_flag": "N"},
        ])
        connection.execute(insert(ResourceGrant), [
            grant(ResourceType.KB, "handbook"),
            grant(ResourceType.SKILL, "7", action="view"),
            grant(ResourceType.KB, "archived"),
            grant(ResourceType.KB, "foreign"),
            grant(ResourceType.KB, "removed"),
            grant(ResourceType.KB, "handbook", group_id=2, tenant_id="other"),
        ])
    monkeypatch.setattr(group_grants, "get_db_session", lambda: Session(engine))
    try:
        yield engine
    finally:
        engine.dispose()


def grant(resource_type, resource_id, group_id=1, tenant_id=TENANT, action="edit"):
    return {
        "tenant_id": tenant_id, "resource_type": resource_type, "resource_id": resource_id,
        "scope": GrantScope.GROUPS, "group_id": group_id, "action": action, "delete_flag": "N",
    }


def test_lists_names_of_the_groups_active_resources(database):
    # Deleted resources, resources of another tenant and unknown resources are omitted.
    assert group_grants.list_group_resource_grants(TENANT, 1) == [
        {"resource_type": ResourceType.KB, "resource_id": "handbook", "resource_name": "Handbook",
         "action": GrantAction.EDIT},
        {"resource_type": ResourceType.SKILL, "resource_id": "7", "resource_name": "Writer",
         "action": GrantAction.VIEW},
    ]


def test_group_without_grants_returns_nothing(database):
    assert group_grants.list_group_resource_grants(TENANT, 4) == []


@pytest.mark.parametrize("group_id", [2, 3, 9])
def test_group_outside_the_tenant_is_not_found(database, group_id):
    with pytest.raises(LookupError, match="Group not found"):
        group_grants.list_group_resource_grants(TENANT, group_id)


app = FastAPI()
app.include_router(grant_api.router, prefix="/api")
app.dependency_overrides[grant_api.authenticate] = lambda: CurrentUser("admin", "a", "ADMIN")
client = TestClient(app)
GRANTS = [{"resource_type": "kb", "resource_id": "handbook", "resource_name": "Handbook", "action": "edit"}]


def act_as(user):
    app.dependency_overrides[grant_api.authenticate] = lambda: user


@patch("management.api.permission.grants.list_group_resource_grants")
def test_list_by_group_returns_the_grants_of_the_callers_tenant(mock_list):
    mock_list.return_value = GRANTS

    response = client.get("/api/grant/list_by_group", params={"group_id": 1})

    assert response.status_code == 200
    assert response.json() == {"message": "ok", "data": GRANTS}
    mock_list.assert_called_once_with("a", 1)


@patch("management.api.permission.grants.list_group_resource_grants")
@pytest.mark.parametrize("role", ["USER", "DEV", "ASSET_OWNER", "R10001"])
def test_list_by_group_requires_tenant_admin_even_in_own_group(mock_list, role):
    act_as(CurrentUser("member", "a", role, groups=[1]))
    try:
        response = client.get("/api/grant/list_by_group", params={"group_id": 1})
    finally:
        act_as(CurrentUser("admin", "a", "ADMIN"))

    assert response.status_code == 403
    mock_list.assert_not_called()


@patch("management.api.permission.grants.list_group_resource_grants")
def test_list_by_group_lets_su_choose_the_tenant(mock_list):
    mock_list.return_value = []
    act_as(CurrentUser("root", "", "SU"))
    try:
        response = client.get("/api/grant/list_by_group", params={"group_id": 1, "tenant_id": "b"})
    finally:
        act_as(CurrentUser("admin", "a", "ADMIN"))

    assert response.status_code == 200
    mock_list.assert_called_once_with("b", 1)


@patch("management.api.permission.grants.list_group_resource_grants")
def test_list_by_group_rejects_another_tenant_for_non_su(mock_list):
    response = client.get("/api/grant/list_by_group", params={"group_id": 1, "tenant_id": "b"})

    assert response.status_code == 403
    mock_list.assert_not_called()


def test_list_by_group_requires_a_tenant_for_su():
    act_as(CurrentUser("root", "", "SU"))
    try:
        response = client.get("/api/grant/list_by_group", params={"group_id": 1})
    finally:
        act_as(CurrentUser("admin", "a", "ADMIN"))

    assert response.status_code == 403
    assert response.json()["detail"] == "A tenant is required"


@patch("management.api.permission.grants.list_group_resource_grants")
def test_list_by_group_reports_unknown_group(mock_list):
    mock_list.side_effect = LookupError("Group not found")

    response = client.get("/api/grant/list_by_group", params={"group_id": 1})

    assert response.status_code == 404
    assert response.json()["detail"] == "Group not found"


@pytest.mark.parametrize("params", [{}, {"group_id": 0}, {"group_id": -1}, {"group_id": "abc"}])
def test_list_by_group_requires_a_positive_group_id(params):
    assert client.get("/api/grant/list_by_group", params=params).status_code == 422
