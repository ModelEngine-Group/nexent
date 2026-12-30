# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""API-key management over disposable PostgreSQL and the current Management router."""

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from local_auth_http import bearer, native_runtime, runtime
from managed_user_http import INITIAL_PASSWORD, add_bulk_schema, create_user, user_admin
from user_import_http import TENANT, import_client, workbook, workbook_rows

pytestmark = [pytest.mark.case_id("NB-IDENTITY-D2-001"), pytest.mark.stage("D2")]


def test_northbound_account_lifecycle(import_client, monkeypatch):
    from infrastructure.rdb.client import get_db_session
    from management.api.northbound.gates.identity import nb_identity_router
    from management.db.identity.token import create_token, generate_access_key
    from management.services.identity import managed_deletion
    from web.server.exception_handlers import register_exception_handlers

    internal, cache = import_client
    add_bulk_schema()
    with get_db_session() as db:
        from infrastructure.rdb.account_record import RolePermission
        db.add(RolePermission(user_role="ADMIN", permission_category="RESOURCE",
                              permission_type="user", permission_subtype="view"))
        db.execute(text("""
            CREATE FUNCTION nexent.provision_unified_tag_management(text,text)
            RETURNS void LANGUAGE plpgsql AS $$ BEGIN RETURN; END; $$
        """))
    from permission.authorization.rbac import refresh
    refresh()
    monkeypatch.setattr(managed_deletion, "prepare_private_cleanup", AsyncMock())
    monkeypatch.setattr(managed_deletion, "execute_cleanup", AsyncMock())
    monkeypatch.setattr("web.server.security_audit.record_security_event", lambda *a, **kw: None)
    monkeypatch.setattr("management.api.identity.dependency.submit_api_key_usage", lambda *a: None)
    app = FastAPI()
    app.include_router(nb_identity_router)
    register_exception_handlers(app)

    def key(name, role):
        uid, _ = create_user(internal, name, role)
        value = generate_access_key()
        create_token(value, uid)
        return bearer(value)

    admin = key("manager", "ADMIN")
    ordinary = key("existing", "USER")
    su = key("platform", "SU")
    tenant = {"tenant_id": TENANT}
    users = "/nb/v1/users"
    tenants = "/nb/v1/tenants"
    initial = {"tenant_name": "Example", "initial_admin": {
        "email": "initial@example.com", "username": "InitialAdmin", "password": INITIAL_PASSWORD,
    }}
    with TestClient(app, headers=admin) as api:
        assert api.get(users, headers=ordinary).status_code == 403
        assert api.get(users, params={"tenant_id": "tenant-other"}).status_code == 403
        assert api.post(tenants, json=initial).status_code == 403
        created = api.post(tenants, headers=su, json=initial)
        assert created.status_code == 201, created.text
        assert INITIAL_PASSWORD not in created.text
        target = created.json()["data"]
        members = api.get(users, headers=su, params={"tenant_id": target["tenant_id"]}).json()["data"]["users"]
        assert len(members) == 1 and members[0]["roles"] == ["ADMIN"]
        assert members[0]["group_ids"] == [int(target["default_group_id"])]
        assert members[0]["email"] == "initial@example.com"
        duplicate = api.post(tenants, headers=su, json={**initial, "tenant_name": "Rollback"})
        assert duplicate.status_code == 409
        tenant_list = api.get(tenants, headers=su)
        assert tenant_list.status_code == 200 and "Rollback" not in tenant_list.text
        detail = tenants + "/" + target["tenant_id"]
        renamed = api.put(detail, headers=su, json={"tenant_name": "Renamed"})
        assert renamed.status_code == 200
        assert api.get(detail, headers=su).json()["data"]["tenant_name"] == "Renamed"

        path = users + "/import"
        assert api.get(path + "/template").content.startswith(b"PK")
        invalid = workbook([("NewMember", "invalid", "", "", "hidden-value")])
        bad = api.post(path + "/preview", content=invalid).json()["data"]
        assert bad["summary"]["problem"] == 1
        failed = path + "/" + bad["batch_id"]
        assert api.post(failed + "/execute").status_code == 409
        problems = api.get(failed + "/problems")
        bad_rows = workbook_rows(problems.content)
        assert bad_rows[1][1] == "invalid" and not bad_rows[1][-1]
        assert api.delete(failed).status_code == 204
        assert api.get(failed + "/problems").status_code == 404
        payload = workbook([
            ("NewMember", "new@example.com", "", "", ""),
            ("", "existing@example.com", "DEV", "", ""),
        ])
        preview = api.post(path + "/preview", content=payload)
        assert preview.status_code == 200, preview.text
        data = preview.json()["data"]
        assert data["summary"] == {"create": 1, "update": 1, "problem": 0, "total": 2}
        assert all("password" not in row for row in data["rows"])
        batch = path + "/" + data["batch_id"]
        assert data["rows"][0]["roles"] == "USER"
        assert api.post(batch + "/execute", headers=su).status_code == 404
        result = api.post(batch + "/execute")
        assert result.status_code == 200, result.text
        rows = result.json()["data"]["rows"]
        assert rows[0]["password"] and rows[0]["roles"] == "USER"
        assert not rows[1]["password"] and rows[1]["roles"] == "DEV"
        exported = api.post(batch + "/result")
        assert exported.headers["cache-control"] == "no-store"
        assert rows[0]["password"] in workbook_rows(exported.content)[1]
        assert api.post(batch + "/result").status_code == 404
        assert not cache.entries

        def lookup():
            response = api.get(users, params={"search": "NewMember"})
            assert response.status_code == 200 and response.json()["requestId"]
            return response.json()["data"]["users"]

        assert api.get("/nb/v1/groups/tree").status_code == 200
        assert api.get("/nb/v1/roles/options").status_code == 200
        uid = lookup()[0]["id"]
        assert api.get(users + "/" + uid + "/assignable-roles").status_code == 200
        user = users + "/" + uid
        with get_db_session() as db:
            from infrastructure.rdb.account_record import TenantGroupInfo
            group = db.query(TenantGroupInfo).filter_by(group_name="Quality").one().group_id
        assert api.put(user, json={"roles": ["DEV"], "group_ids": [group]}).status_code == 200
        assert api.put(user, json={"roles": ["USER"], "group_ids": [999999]}).status_code in (400, 404)
        item = lookup()[0]
        assert item["roles"] == ["DEV"] and item["group_ids"] == [group]
        assert api.post(user + "/password-reset", json={"admin_password": "incorrect"}).status_code == 400
        reset = api.post(user + "/password-reset", json={"admin_password": INITIAL_PASSWORD})
        assert reset.status_code == 200, reset.text
        assert reset.headers["cache-control"] == "no-store" and reset.json()["data"]["password"]
        selection = {**tenant, "user_ids": [uid]}
        deletion = users + "/batch-delete"
        assert api.post(deletion + "/preview", json=selection).json()["data"]["user_count"] == 1
        assert api.post(deletion, json=selection).json()["data"]["deleted_count"] == 1
        assert not lookup()
