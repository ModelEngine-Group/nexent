# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import os
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from contracts.constants.constants import TENANT_ID
from contracts.errors.exceptions import ValidationError
from contracts.knowledge.scope import KnowledgeBaseGrantRequest
from infrastructure.rdb.account_record import RolePermission, TenantGroupInfo, TenantGroupUser, UserAccount, UserTenant
from infrastructure.rdb.base import SCHEMA
from infrastructure.rdb.client import db_client, get_db_session
from infrastructure.rdb.knowledge_search_records import (
    KnowledgeRecord,
    is_personal_knowledge,
    read_knowledge_search_actor,
    read_knowledge_search_records,
)
from infrastructure.rdb.resource_grants import ResourceGrant
from infrastructure.rdb.tenant_config_record import TenantConfig
from management.api.identity import group as group_api
from management.db.knowledge_base import repository
from management.db.identity.group import remove_group, remove_group_subtrees
from management.api.permission import grants as grant_api
from management.services.knowledge_base import permission
from permission.authorization import grant_storage, rbac
from permission.authorization.dac import resolve_knowledge_permissions
from permission.authorization.grants import ResourceType
from permission.authorization.models import CurrentUser

pytestmark = [pytest.mark.case_id("KB-GRANT-D3-001"), pytest.mark.stage("D3")]


@pytest.fixture
def knowledge_database(monkeypatch):
    dsn = os.getenv("NEXENT_GRANT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.fail("Set NEXENT_GRANT_TEST_POSTGRES_DSN to a dedicated PostgreSQL test database")
    schema = f"kb_grant_case_{uuid4().hex}"
    engine = create_engine(dsn, hide_parameters=True, execution_options={"schema_translate_map": {SCHEMA: schema}})
    try:
        with engine.begin() as conn:
            conn.execute(CreateSchema(schema))
            for model in (
                KnowledgeRecord, ResourceGrant, RolePermission, UserAccount,
                UserTenant, TenantGroupInfo, TenantGroupUser, TenantConfig,
            ):
                model.__table__.create(conn)
            conn.execute(insert(TenantConfig), {"tenant_id": "a", "config_key": TENANT_ID, "config_value": "a"})
            conn.execute(insert(RolePermission), [
                {"user_role": role, "permission_category": "RESOURCE", "permission_type": "KB", "permission_subtype": action}
                for role in ("USER", "ADMIN") for action in ("VIEW", "EDIT", "CREATE", "DELETE")
            ])
            accounts = {"owner": "USER", "member": "USER", "unrelated": "USER", "admin": "ADMIN"}
            conn.execute(insert(UserAccount), [{"user_id": user_id, "user_roles": [role]} for user_id, role in accounts.items()])
            conn.execute(insert(UserTenant), [{"user_id": user_id, "tenant_id": "a"} for user_id in accounts])
            conn.execute(insert(TenantGroupInfo), [
                {"group_id": 1, "tenant_id": "a", "group_name": "Allowed", "group_path": "/1/", "parent_group_id": None},
                {"group_id": 2, "tenant_id": "b", "group_name": "Foreign", "group_path": "/2/", "parent_group_id": None},
                {"group_id": 3, "tenant_id": "a", "group_name": "Other local group", "group_path": "/4/3/", "parent_group_id": 4},
                {"group_id": 4, "tenant_id": "a", "group_name": "Department", "group_path": "/4/", "parent_group_id": None},
            ])
            conn.execute(insert(TenantGroupUser), [{"group_id": 1, "user_id": "member"}])
        monkeypatch.setattr(db_client, "session_maker", sessionmaker(bind=engine))
        monkeypatch.setattr(rbac.authz_table, "_TABLE", None)
        monkeypatch.setattr(rbac.authz_table, "_VERSION_PROBE", None)
        monkeypatch.setattr(repository, "_enforce_knowledge_limits", lambda *_: None)
        try:
            yield
        finally:
            with engine.begin() as conn:
                conn.execute(DropSchema(schema, cascade=True))
    finally:
        engine.dispose()


def grant(*items):
    return KnowledgeBaseGrantRequest.model_validate({
        "scope": "groups", "items": [{"group_id": group_id, "action": action} for group_id, action in items],
    })


def assert_permissions(index_name, expected):
    rows = read_knowledge_search_records("a", [index_name])
    for user_id, value in expected.items():
        membership, groups = read_knowledge_search_actor(user_id, "a")
        runtime = resolve_knowledge_permissions(rows, user_id, "a", membership, groups, speed_mode=False)
        assert runtime == {index_name: value}
        assert permission.resolve_knowledge_base_permission(index_name, user_id, "a") == value
        assert permission.filter_accessible_indices([index_name], user_id, "a") == ([index_name] if value else [])


def test_knowledge_grant_lifecycle(knowledge_database):
    with get_db_session() as session:
        session.execute(insert(KnowledgeRecord), {
            "index_name": "legacy", "knowledge_name": "Legacy", "created_by": "owner",
            "tenant_id": "a", "ingroup_permission": "READ_ONLY", "group_ids": "", "delete_flag": "N",
        })
    assert_permissions("legacy", {"owner": "CREATOR", "admin": "EDIT", "member": None})
    assert permission.list_knowledge_grants("legacy", "admin", "a")["items"] == []
    assert repository.update_knowledge_record({"index_name": "legacy", "grant": grant(), "updated_by": "owner"})
    assert_permissions("legacy", {"owner": "CREATOR", "admin": None})

    row = repository.create_knowledge_record({
        "knowledge_name": "Handbook", "user_id": "owner", "tenant_id": "a", "grant": grant((1, "edit"), (3, "view")),
    })
    name = row["index_name"]
    assert_permissions(name, {"owner": "CREATOR", "member": "EDIT", "unrelated": None, "admin": "EDIT"})
    assert permission.list_knowledge_grants(name, "member", "a")["total_edit"] == 1
    assert not is_personal_knowledge(repository.get_knowledge_record({"index_name": name}))
    assert repository.update_knowledge_record({
        "index_name": name, "ingroup_permission": "READ_ONLY", "group_ids": "1,3", "updated_by": "owner",
    })
    assert_permissions(name, {"member": "EDIT"})
    with pytest.raises(PermissionError):
        permission.list_knowledge_grants(name, "unrelated", "a")

    app = FastAPI()
    app.include_router(grant_api.router, prefix="/api")
    app.include_router(group_api.router, prefix="/api")
    app.dependency_overrides[grant_api.authenticate] = lambda: CurrentUser("member", "a", "USER")
    params = {"resource_type": "kb", "resource_id": name}
    with TestClient(app) as client:
        tree = client.post("/api/groups/tree", json={"tenant_id": "a"})
        assert tree.status_code == 200
        assert {group["group_id"]: group["parent_group_id"] for group in tree.json()["data"]} == {
            1: None, 3: 4, 4: None,
        }
        response = client.get("/api/grant/list", params={**params, "page": 2, "page_size": 1})
        assert response.status_code == 200
        data = response.json()["data"]
        assert (data["total"], data["total_edit"], data["total_view"], data["total_pages"]) == (2, 1, 1, 2)
        assert data["items"] == [
            {
                "group_id": 3, "group_name": "Other local group",
                "group_path": "Department / Other local group", "action": "view",
            }
        ]
        assert client.get("/api/grant/list", params={**params, "page": 1}).status_code == 422
        app.dependency_overrides[grant_api.authenticate] = lambda: CurrentUser("unrelated", "a", "USER")
        assert client.get("/api/grant/list", params=params).status_code == 403
        assert client.get("/api/grant/list_by_group", params={"group_id": 1}).status_code == 403
        app.dependency_overrides[grant_api.authenticate] = lambda: CurrentUser("admin", "a", "ADMIN")
        result = client.get("/api/grant/list_by_group", params={"group_id": 1})
        assert result.status_code == 200
        assert result.json()["data"] == [
            {"resource_type": "kb", "resource_id": name, "resource_name": "Handbook", "action": "edit"}
        ]
        assert client.get("/api/grant/list_by_group", params={"group_id": 2}).status_code == 404
        assert client.get("/api/grant/list_by_group", params={"group_id": 2, "tenant_id": "b"}).status_code == 403

    with pytest.raises(ValidationError):
        repository.update_knowledge_record({
            "index_name": name, "knowledge_name": "Must roll back", "updated_by": "owner", "grant": grant((2, "view")),
        })
    assert repository.get_knowledge_record({"index_name": name})["knowledge_name"] == "Handbook"
    assert_permissions(name, {"member": "EDIT"})

    assert repository.update_knowledge_record({"index_name": name, "grant": grant(), "updated_by": "owner"})
    assert is_personal_knowledge(repository.get_knowledge_record({"index_name": name}))
    assert_permissions(name, {"owner": "CREATOR", "member": None, "unrelated": None, "admin": None})

    assert repository.update_knowledge_record({"index_name": name, "grant": grant((1, "view")), "updated_by": "owner"})
    assert_permissions(name, {"member": "READ_ONLY"})
    assert remove_group(group_id=1, updated_by="admin")
    assert not remove_group(group_id=1, updated_by="admin")
    with get_db_session() as session:
        assert grant_storage.list_by_group(session, tenant_id="a", group_id=1) == []
    assert_permissions(name, {"owner": "CREATOR", "member": None, "admin": None})
    assert repository.update_knowledge_record({"index_name": name, "grant": grant((4, "edit"), (3, "view")), "updated_by": "owner"})
    assert remove_group_subtrees(group_ids=[4], updated_by="admin")["deleted_group_ids"] == [4, 3]
    with get_db_session() as session:
        assert grant_storage.list_for_resource(session, tenant_id="a", resource_type=ResourceType.KB, resource_id=name) == []
    assert repository.delete_knowledge_record({"index_name": name, "user_id": "owner"})
    assert read_knowledge_search_records("a", [name]) == []
    with get_db_session() as session:
        assert grant_storage.list_for_resource(session, tenant_id="a", resource_type=ResourceType.KB, resource_id=name) == []
