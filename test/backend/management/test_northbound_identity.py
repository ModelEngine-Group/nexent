# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""API-key gates for login users and tenant management."""

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError
from contracts.access.authentication import AuthenticatedIdentity, CredentialKind
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import (
    AccountConflictError, AppException, RoleAssignmentConflict, TenantResourceLimitError,
)
from management.api.northbound.gates import identity as gate
from management.services.identity import northbound as service
from management.services.identity.user_import_cache import ImportBatchError
from management.services.identity.user_import_workbook import ImportWorkbookError


@pytest.fixture
def api(mocker):
    app = FastAPI()
    app.include_router(gate.nb_identity_router)
    principal = AuthenticatedIdentity("actor", "home", kind=CredentialKind.API_KEY, token_id=7)
    app.dependency_overrides[gate.unified_identity] = lambda: principal
    with TestClient(app, base_url="http://testserver/nb/v1/") as client:
        client.roles = mocker.patch.object(service, "get_user_role_by_tenant", return_value=("DEV", "ADMIN"))
        client.audit = mocker.patch("web.server.security_audit.record_security_event")
        client.overrides = app.dependency_overrides
        yield client


def test_list_search_and_options(api, mocker):
    listing = mocker.patch.object(service.users, "get_users_for_requester", return_value={
        "users": [{"username": "name@example.com", "display_name": "Ada"}, {"username": "old@example.com"}],
        "total": 2,
    })
    args = {"search": "Ada", "roles": ["DEV", "USER"], "group_ids": [2, 3]}
    response = api.get("users", params=args)
    assert response.status_code == 200
    body = response.json()
    assert body["requestId"] and body["message"] == "success"
    assert body["data"]["users"] == [
        {"username": "Ada", "email": "name@example.com"}, {"username": None, "email": "old@example.com"},
    ]
    listing.assert_called_once_with(
        "home", page=1, page_size=20, **args, sort_by="created_at", sort_order="desc",
        requester_tenant_id="home", requester_role=("DEV", "ADMIN"), search_cas_username=True,
    )
    roles = mocker.patch.object(gate, "get_role_options", return_value=["USER"])
    assert api.get("roles/options").json()["data"] == ["USER"]
    roles.assert_called_once_with(("DEV", "ADMIN"), "home", "home")
    grantable = mocker.patch.object(gate, "assignable_roles", return_value={"locked_roles": ["ADMIN"]})
    assert api.get("users/actor/assignable-roles").json()["data"]["locked_roles"] == ["ADMIN"]
    grantable.assert_called_once_with("actor", "actor")
    groups = mocker.patch.object(gate, "get_group_tree", return_value=[{"group_id": 2}])
    assert api.get("groups/tree").json()["data"][0]["group_id"] == 2
    groups.assert_called_once_with("home")


@pytest.mark.parametrize("method,url,body", [
    ("GET", "users?tenant_id=foreign", None),
    ("GET", "groups/tree?tenant_id=foreign", None),
    ("GET", "skills/official", None),
    ("POST", "tenants", {"tenant_name": "New"}),
    ("DELETE", "tenants/foreign", None),
    ("PUT", "tenants/foreign", {"tenant_name": "New"}),
    ("POST", "users/batch-delete", {"tenant_id": "foreign", "user_ids": ["x"]}),
    ("POST", "users/import/preview?tenant_id=foreign", None),
])
def test_admin_is_scoped_before_actions(api, method, url, body):
    response = api.request(method, url, json=body)
    assert response.status_code == 403 and response.json()["code"] == "FORBIDDEN"
    if method != "GET":
        assert api.audit.call_args.kwargs["result"] == "denied"


def test_session_stale_and_system_tenants_are_rejected(api):
    api.roles.return_value = ()
    assert api.get("users").status_code == 403
    api.roles.return_value = ("SU",)
    assert api.delete("tenants/tenant_id").status_code == 404
    api.overrides[gate.unified_identity] = lambda: AuthenticatedIdentity("actor", "home")
    assert api.get("tenants").status_code == 403


@pytest.mark.parametrize("method,url,payload", [
    ("GET", "users?page_size=101", None),
    ("GET", "users?page=0", None),
    ("GET", "users/import/invalid/problems", None),
    ("POST", "users/batch-delete", {"tenant_id": "home", "user_ids": ["u"] * 501}),
    ("PUT", "users/u", {"roles": [], "group_ids": []}),
    ("POST", "users/u/password-reset", {"password": "sensitive"}),
    ("POST", "tenants", {"tenant_name": " ", "initial_admin": {"password": "sensitive"}}),
])
def test_input_rejection_does_not_echo_body(api, method, url, payload):
    response = api.request(method, url, json=payload)
    assert response.status_code == 422 and "sensitive" not in response.text
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("groups,added", [(None, []), ([], []), ([1, 2, 2], [2])])
def test_role_replace_and_optional_groups(api, mocker, groups, added):
    db = mocker.patch.object(service, "get_db_session").return_value.__enter__.return_value
    db.scalars.return_value = set(groups or [])
    write = mocker.patch.object(service, "replace_member_roles", return_value=({"tenant_id": "home"}, (), ("DEV",)))
    lock = mocker.patch.object(service, "lock_tenant_groups")
    remove = mocker.patch.object(gate.user_import, "remove_replaced_groups", return_value=added)
    add = mocker.patch.object(service, "add_user_to_group")
    response = api.put("users/u", json={"roles": ["DEV"], "group_ids": groups})
    assert response.status_code == 200 and response.json()["data"]["roles"] == ["DEV"]
    write.assert_called_once_with("actor", "u", ["DEV"])
    if groups is None:
        lock.assert_not_called()
        remove.assert_not_called()
    else:
        lock.assert_called_once_with(db, "home")
        remove.assert_called_once_with(db, "home", "u", set(groups), "actor")
        assert response.json()["data"]["group_ids"] == sorted(set(groups))
    if added:
        add.assert_called_once_with(2, "u", "actor", db_session=db)
    else:
        add.assert_not_called()


@pytest.mark.parametrize("specified", [True, False])
def test_reset_binds_proof_and_never_audits_password(api, mocker, specified):
    reset = service.password_reset
    verify = mocker.patch.object(reset, "verify_reset_actor", return_value="proof")
    generate = mocker.patch.object(reset, "propose_reset_password", return_value="generated")
    change = mocker.patch.object(reset, "reset_user_password")
    payload = {"admin_password": "sensitive"}
    if specified:
        payload["password"] = "chosen"
    response = api.post("users/u/password-reset", json=payload)
    expected = "chosen" if specified else "generated"
    assert response.json()["data"] == {"password": expected}
    assert response.headers["cache-control"] == "no-store"
    verify.assert_called_once_with("actor", "u", "api-key:7", "sensitive")
    assert generate.called != specified
    change.assert_called_once_with("actor", "u", "api-key:7", "proof", expected)
    assert all(secret not in str(api.audit.call_args) for secret in ("sensitive", expected, "proof"))


def test_missing_key_id_cannot_authorize_password_reset(api, mocker):
    api.overrides[gate.unified_identity] = lambda: AuthenticatedIdentity("actor", "home", kind=CredentialKind.API_KEY)
    verify = mocker.patch.object(service.password_reset, "verify_reset_actor")
    assert api.post("users/u/password-reset", json={"admin_password": "invalid"}).status_code == 403
    verify.assert_not_called()


def test_missing_group_aborts_role_transaction(api, mocker):
    transaction = mocker.patch.object(service, "get_db_session").return_value
    transaction.__enter__.return_value.scalars.return_value = []
    mocker.patch.object(service, "replace_member_roles", return_value=({"tenant_id": "home"}, (), ("DEV",)))
    mocker.patch.object(service, "lock_tenant_groups")
    remove = mocker.patch.object(gate.user_import, "remove_replaced_groups")
    response = api.put("users/u", json={"roles": ["DEV"], "group_ids": [100]})
    assert response.status_code == 404 and transaction.__exit__.call_args.args[0] is service.NotFoundException
    remove.assert_not_called()


def test_bad_admin_password_never_resets(api, mocker):
    mocker.patch.object(service.password_reset, "verify_reset_actor",
                        side_effect=AppException(ErrorCode.PROFILE_INVALID_CREDENTIALS))
    change = mocker.patch.object(service.password_reset, "reset_user_password")
    response = api.post("users/u/password-reset", json={"admin_password": "bad"})
    assert response.status_code == 400 and response.json()["code"] == ErrorCode.PROFILE_INVALID_CREDENTIALS.value
    change.assert_not_called()


def test_deletion_preview_and_execution(api, mocker):
    summary = {"user_count": 2, "personal_knowledge_bases": [{"owner_id": "a", "knowledge_bases": [{"name": "KB"}]}]}
    mocker.patch.object(gate.managed_deletion, "preview_managed_deletion", return_value=summary)
    remove = mocker.patch.object(gate.managed_deletion, "delete_managed_users", new=AsyncMock(return_value=2))
    payload = {"tenant_id": "home", "user_ids": ["a", "b"]}
    assert api.post("users/batch-delete/preview", json=payload).json()["data"] == summary
    remove.assert_not_awaited()
    assert api.post("users/batch-delete", json=payload).json()["data"]["deleted_count"] == 2
    remove.assert_awaited_once_with("actor", "home", ["a", "b"])
    remove.side_effect = gate.managed_deletion.UserDeletionRejected([{"user_id": "a", "reason": "self"}])
    rejected = api.post("users/batch-delete", json=payload)
    assert rejected.status_code == 409 and rejected.json()["details"]["users"][0]["reason"] == "self"


BATCH = "a" * 32
PATH = "users/import/" + BATCH


@pytest.fixture
def imports(api, mocker):
    owner = mocker.patch.object(gate.user_import, "authorize_import", return_value=("actor", "home"))
    yield gate.user_import
    owner.assert_called_with("actor", "home")


def test_workbook_flow(api, mocker, imports):
    mocker.patch.object(gate, "write_import_template", return_value=b"template")
    assert api.get("users/import/template").content == b"template"
    preview = mocker.patch.object(imports, "preview_import", return_value={"rows": [
        {"action": "create", "roles": ""}, {"action": "update", "roles": ""},
    ]})
    rows = api.post("users/import/preview", content=b"file").json()["data"]["rows"]
    assert [row["roles"] for row in rows] == ["USER", ""]
    preview.assert_called_once_with(("actor", "home"), b"file")
    export = mocker.patch.object(imports, "export_problems", return_value=b"problems")
    problems = api.get(PATH + "/problems")
    assert problems.content == b"problems" and "problems.xlsx" in problems.headers["content-disposition"]
    export.assert_called_once_with(("actor", "home"), BATCH, include_passwords=False)
    run = mocker.patch.object(imports, "execute_import", return_value={"result_available": True})
    assert api.post(PATH + "/execute").json()["data"]["result_available"]
    run.assert_called_once_with(("actor", "home"), BATCH)
    mocker.patch.object(imports, "export_result", return_value=b"results")
    result = api.post(PATH + "/result")
    assert result.content == b"results" and result.headers["cache-control"] == "no-store"
    discard = mocker.patch.object(imports, "discard_import")
    assert api.delete(PATH).status_code == 204
    discard.assert_called_once_with(("actor", "home"), BATCH)


def test_workbook_limit_precedes_parsing(api, mocker, imports):
    parse = mocker.patch.object(imports, "preview_import")
    response = api.post("users/import/preview", content=b"x" * (gate.MAX_WORKBOOK_BYTES + 1))
    assert response.status_code == 413
    parse.assert_not_called()


@pytest.mark.parametrize("exc,status,code", [
    (ImportBatchError("batch_capacity"), 503, "batch_capacity"),
    (ImportBatchError("batch_unavailable"), 404, "batch_unavailable"),
    (ImportBatchError("preview_has_problems"), 409, "preview_has_problems"),
    (ImportBatchError("preview_changed"), 409, "preview_changed"),
    (ImportBatchError("no_problem_rows"), 409, "no_problem_rows"),
    (ImportBatchError("last_admin"), 409, "last_admin"),
    (ImportBatchError("admin_limit"), 409, "admin_limit"),
    pytest.param(ImportBatchError("batch_unavailable: secret"), 500, "INTERNAL_ERROR", id="batch-with-private-detail"),
    (ImportWorkbookError("workbook_invalid"), 400, "workbook_invalid"),
    (ImportWorkbookError("workbook_headers"), 400, "workbook_headers"),
    (ImportWorkbookError("workbook_row_limit"), 400, "workbook_row_limit"),
    (ImportWorkbookError("workbook_empty"), 400, "workbook_empty"),
    (ImportWorkbookError("workbook_size"), 413, "workbook_size"),
    pytest.param(ImportWorkbookError("secret"), 500, "INTERNAL_ERROR", id="unknown-workbook-error"),
    (gate.managed_deletion.BulkUserOperationBusy(), 409, "USER_BULK_OPERATION_RUNNING"),
    (RoleAssignmentConflict(), 409, "ROLE_ASSIGNMENT_CONFLICT"),
    (AccountConflictError(), 409, "ACCOUNT_CONFLICT"),
    (ValueError("secret"), 400, "VALIDATION_ERROR"),
    (TenantResourceLimitError("limit"), 429, "TENANT_RESOURCE_EXCEEDED"),
    (RuntimeServiceUnavailableError("secret"), 503, "RUNTIME_UNAVAILABLE"),
    (RuntimeServiceTimeoutError("secret"), 504, "RUNTIME_TIMEOUT"),
    (RuntimeError("secret"), 500, "INTERNAL_ERROR"),
])
def test_errors_are_private_and_audited(api, mocker, imports, exc, status, code):
    mocker.patch.object(imports, "execute_import", side_effect=exc)
    response = api.post(PATH + "/execute")
    assert response.status_code == status and response.json()["code"] == code
    assert response.json()["requestId"] and "secret" not in response.text
    assert response.headers["cache-control"] == "no-store"
    if code == "INTERNAL_ERROR":
        assert response.json()["message"] == "INTERNAL_ERROR"
    assert api.audit.call_args.kwargs["result"] == "failed"


def test_tenant_routes(api, mocker):
    api.roles.return_value = ("SU",)
    skills = [{"name": "example"}]
    mocker.patch.object(gate, "get_official_skills_with_status", return_value=skills)
    mocker.patch.object(service, "get_official_skills_with_status", return_value=skills)
    assert api.get("skills/official").json()["data"] == skills
    create = mocker.patch.object(gate.tenants, "create_tenant", return_value={"tenant_id": "new"})
    assert api.post("tenants", json={"tenant_name": "Test", "skill_names": ["unknown"]}).status_code == 400
    create.assert_not_called()
    result = api.post("tenants", json={"tenant_name": " Test ", "skill_names": ["example"]})
    assert result.status_code == 201 and result.json()["data"]["tenant_id"] == "new"
    create.assert_called_once_with("Test", created_by="actor", skill_names=["example"], locale=None, initial_admin=None)
    mocker.patch.object(gate.tenants, "get_tenants_paginated_for_user", return_value={"data": ["new"], "total": 1})
    assert api.get("tenants").json()["data"] == {"tenants": ["new"], "total": 1}
    mocker.patch.object(gate.tenants, "get_tenant_info_for_user", return_value={"tenant_name": "Test"})
    assert api.get("tenants/new").json()["data"]["tenant_name"] == "Test"
    edit = mocker.patch.object(gate.tenants, "update_tenant_info_for_user", return_value={"tenant_name": "Edited"})
    assert api.put("tenants/new", json={"tenant_name": "Edited"}).json()["data"]["tenant_name"] == "Edited"
    edit.assert_called_once_with("new", "Edited", updated_by="actor", requester_role=("SU",), requester_tenant_id="home")
    delete = mocker.patch.object(gate.tenants, "delete_tenant", new=AsyncMock())
    assert api.delete("tenants/new").json()["data"] == {"tenant_id": "new"}
    delete.assert_awaited_once_with("new", deleted_by="actor")


def test_first_admin_creation_uses_one_transaction(api, mocker):
    api.roles.return_value = ("SU",)
    mocker.patch.object(gate.tenants, "check_tenant_name_exists", return_value=False)
    transaction = mocker.patch("infrastructure.rdb.client.get_db_session").return_value
    session = transaction.__enter__.return_value
    group = mocker.patch.object(gate.tenants, "create_tenant_with_default_group", return_value=13)
    account = mocker.patch("management.db.identity.account.create_account", return_value={"user_id": "new"})
    member = mocker.patch("management.db.identity.user_tenant.insert_user_tenant")
    assign = mocker.patch("management.db.identity.group.add_user_to_group")
    initial = {"username": "Member", "email": "admin@example.com", "password": "weak"}
    payload = {"tenant_name": "Tenant", "initial_admin": initial}
    assert api.post("tenants", json=payload).status_code == 400
    group.assert_not_called()
    initial["password"] = "Example123"
    response = api.post("tenants", json=payload)
    assert response.status_code == 201 and "Example123" not in response.text
    result = response.json()["data"]
    assert result["initial_admin_id"] == "new" and result["default_group_id"] == "13"
    assert account.call_args.kwargs["db_session"] is session and account.call_args.kwargs["must_change_password"]
    member.assert_called_once_with("new", result["tenant_id"], roles=["ADMIN"], created_by="actor", db_session=session)
    assign.assert_called_once_with(13, "new", "actor", db_session=session)
    account.side_effect = AccountConflictError()
    assert api.post("tenants", json=payload).status_code == 409
    assert transaction.__exit__.call_args.args[0] is AccountConflictError
    assert assign.call_count == 1
