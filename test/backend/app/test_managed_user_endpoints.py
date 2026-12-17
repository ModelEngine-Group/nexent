# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit coverage for managed-user HTTP contracts."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts.errors.exceptions import (
    AccountConflictError,
    ForbiddenError,
    InvalidUsernameError,
    NotFoundException,
    RoleAssignmentConflict,
    TenantResourceLimitError,
    UnauthorizedError,
    UsernameConflictError,
)
from management.api.identity import user, user_management
from management.services.permission.identity.managed_deletion import BulkUserOperationBusy, UserDeletionRejected
from management.services.permission.identity.user_import_cache import ImportBatchError
from management.services.permission.identity.user_import_workbook import ImportWorkbookError, WORKBOOK_TYPE

OWNER = ("admin", "tenant")
BATCH = "a" * 32
IMPORT = "/users/import"
BATCH_URL = f"{IMPORT}/{BATCH}"
AUTH = "Bearer fixture-session"
TARGETS = {"tenant_id": "tenant", "user_ids": ["target"]}


@pytest.fixture
def client(mocker):
    app = FastAPI()
    app.include_router(user.router)
    app.include_router(user_management.router)
    mocker.patch.object(user, "get_current_user_id", return_value=OWNER)
    mocker.patch.object(user.user_import, "authorize_import", side_effect=lambda actor, tenant: (actor, tenant))
    with TestClient(app, headers={"Authorization": AUTH}) as http:
        yield http


@pytest.mark.parametrize(("error", "status"), [
    (UnauthorizedError("Sign in required"), 401),
    (ForbiddenError("Wrong tenant"), 403),
    (NotFoundException("Tenant missing"), 404),
])
def test_import_authorization_precedes_workbook_access(client, mocker, error, status):
    lookup = mocker.patch.object(user, "write_import_template")
    if status == 401:
        user.get_current_user_id.side_effect = error
    else:
        user.user_import.authorize_import.side_effect = error
    response = client.get(f"{IMPORT}/template", params={"tenant_id": "tenant"})
    assert response.status_code == status
    assert response.json()["detail"] == str(error)
    lookup.assert_not_called()


@pytest.mark.parametrize(("path", "service", "filename"), [
    (f"{IMPORT}/template", None, "user-import-template.xlsx"),
    (f"{BATCH_URL}/problems", "export_problems", "user-import-problems.xlsx"),
    (f"{BATCH_URL}/result", "export_result", "user-import-result.xlsx"),
])
def test_import_download_is_a_private_workbook(client, mocker, path, service, filename):
    workbook = b"workbook-bytes"
    if service:
        render = mocker.patch.object(user.user_import, service, return_value=workbook)
    else:
        render = mocker.patch.object(user, "write_import_template", return_value=workbook)
    response = client.get(path, params={"tenant_id": "tenant"})
    assert response.status_code == 200
    assert response.content == workbook
    assert response.headers["content-type"] == WORKBOOK_TYPE
    assert response.headers["content-disposition"] == f'attachment; filename="{filename}"'
    assert response.headers["cache-control"] == "no-store"
    render.assert_called_once_with(*((OWNER, BATCH) if service else ()))


@pytest.mark.parametrize(("part", "service", "code", "status"), [
    ("problems", "export_problems", "no_problem_rows", 409),
    ("result", "export_result", "batch_unavailable", 404),
])
def test_import_download_rejects_unavailable_exports(client, mocker, part, service, code, status):
    mocker.patch.object(user.user_import, service, side_effect=ImportBatchError(code))
    response = client.get(f"{BATCH_URL}/{part}", params={"tenant_id": "tenant"})
    assert response.status_code == status
    assert response.json()["code"] == code
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(("payload", "error", "status", "code"), [
    (b"abcd", None, 200, None),
    (b"abcde", None, 413, "workbook_size"),
    (b"abc", ImportWorkbookError("workbook_invalid"), 400, "workbook_invalid"),
    (b"abc", ImportBatchError("batch_capacity"), 503, "batch_capacity"),
])
def test_upload_preview_enforces_size_and_maps_validation_errors(client, mocker, payload, error, status, code):
    mocker.patch.object(user, "MAX_WORKBOOK_BYTES", 4)
    preview = {"batch_id": BATCH, "summary": {"total": 1}, "rows": []}
    prepare = mocker.patch.object(user.user_import, "preview_import", return_value=preview, side_effect=error)
    response = client.post(f"{IMPORT}/preview", params={"tenant_id": "tenant"}, content=payload)
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == ({"data": preview} if code is None else {"code": code, "message": code})
    if status == 413:
        prepare.assert_not_called()
    else:
        prepare.assert_called_once_with(OWNER, payload)


@pytest.mark.parametrize(("error", "status", "code"), [
    (None, 200, None),
    (ImportBatchError("preview_has_problems"), 409, "preview_has_problems"),
    (BulkUserOperationBusy("Busy"), 409, "USER_BULK_OPERATION_RUNNING"),
    (AccountConflictError("Name occupied"), 409, "preview_changed"),
    (TenantResourceLimitError("Full", resource="users", limit=1), 429, None),
    (RoleAssignmentConflict("Last admin"), 409, "preview_changed"),
    (ForbiddenError("Denied"), 403, "import_forbidden"),
    (NotFoundException("Missing"), 404, "import_tenant_missing"),
    (RuntimeError("Private database details"), 500, "import_failed"),
])
def test_import_execute_reports_domain_errors_without_leaking_internal_details(client, mocker, error, status, code):
    result = {"batch_id": BATCH, "result_available": True}
    execute = mocker.patch.object(user.user_import, "execute_import", return_value=result, side_effect=error)
    response = client.post(f"{BATCH_URL}/execute", params={"tenant_id": "tenant"})
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    execute.assert_called_once_with(OWNER, BATCH)
    if status == 200:
        assert response.json() == {"data": result}
    elif status == 429:
        assert "Full" in response.text
    else:
        assert response.json() == {"code": code, "message": code}


def test_closing_import_discards_only_the_validated_batch(client, mocker):
    discard = mocker.patch.object(user.user_import, "discard_import")
    assert client.delete(f"{IMPORT}/bad-id", params={"tenant_id": "tenant"}).status_code == 422
    discard.assert_not_called()
    response = client.delete(BATCH_URL, params={"tenant_id": "tenant"})
    assert response.status_code == 204 and response.content == b""
    assert response.headers["cache-control"] == "no-store"
    discard.assert_called_once_with(OWNER, BATCH)


@pytest.mark.parametrize(("preview", "error", "status", "code"), [
    (True, None, 200, None),
    (True, UnauthorizedError("Missing credentials"), 401, None),
    (True, ForbiddenError("Outside tenant"), 403, None),
    (False, None, 200, None),
    (False, UnauthorizedError("Missing credentials"), 401, None),
    (False, ForbiddenError("Outside tenant"), 403, None),
    (False, UserDeletionRejected([{"user_id": "target", "reason": "asset_owner"}]), 409, "USER_DELETION_REJECTED"),
    (False, BulkUserOperationBusy("Busy"), 409, "USER_BULK_OPERATION_RUNNING"),
    (False, RoleAssignmentConflict("Last admin"), 409, "USER_LAST_ADMIN"),
])
def test_managed_deletion_preserves_preview_and_mutation_contracts(client, mocker, preview, error, status, code):
    expected = {"user_count": 1} if preview else {"deleted_count": 1}
    action = mocker.patch.object(
        user, "preview_managed_deletion" if preview else "delete_managed_users",
        return_value=expected if preview else 1, side_effect=error,
    )
    response = client.post("/users/batch-delete/preview" if preview else "/users/batch-delete", json=TARGETS)
    action.assert_called_once_with("admin", "tenant", ["target"])
    assert response.status_code == status
    if status == 200:
        assert response.json() == {"data": expected}
    elif code:
        assert response.json()["code"] == code
        assert response.json()["details"] == ({"users": error.users} if isinstance(error, UserDeletionRejected) else None)
    else:
        assert response.json()["detail"] == str(error)


@pytest.mark.parametrize(("suffix", "payload", "service", "args", "result"), [
    ("/verify", {"password": "admin-pass"}, "verify_reset_actor", ("admin-pass",), {"proof": "signed-proof"}),
    ("/generate", {"proof": "signed-proof"}, "propose_reset_password", ("signed-proof",), {"password": "generated"}),
    ("", {"proof": "signed-proof", "password": "replacement"}, "reset_user_password",
     ("signed-proof", "replacement"), {"password": "replacement"}),
])
def test_reset_routes_bind_proof_to_session_and_prevent_caching(client, mocker, suffix, payload, service, args, result):
    mocker.patch.object(user, "extract_session_id_from_authorization", return_value="session")
    perform = mocker.patch.object(user, service, return_value=next(iter(result.values())))
    response = client.post(f"/users/target/password-reset{suffix}", json=payload)
    assert response.status_code == 200 and response.json() == {"data": result}
    assert response.headers["cache-control"] == "no-store"
    perform.assert_called_once_with("admin", "target", "session", *args)


@pytest.mark.parametrize(("error", "status"), [
    (UnauthorizedError("Sign in required"), 401), (ForbiddenError("Wrong session"), 403),
    (NotFoundException("Target missing"), 404),
])
def test_reset_routes_preserve_error_response(client, mocker, error, status):
    mocker.patch.object(user, "extract_session_id_from_authorization", return_value="session")
    mocker.patch.object(user, "verify_reset_actor", side_effect=error)
    response = client.post("/users/target/password-reset/verify", json={"password": "fixture"})
    assert response.status_code == status and response.json()["detail"] == str(error)


@pytest.mark.parametrize(("error", "status"), [
    (None, 200), (UnauthorizedError("Sign in required"), 401),
    (InvalidUsernameError("Invalid name"), 400), (UsernameConflictError("Name exists"), 409),
])
def test_username_endpoint_only_updates_authenticated_account(client, mocker, error, status):
    mocker.patch.object(user_management, "get_current_user_id", return_value=OWNER)
    update = mocker.patch.object(user_management, "update_own_username", return_value="Alice", side_effect=error)
    response = client.put("/user/username", json={"username": " Alice "})
    assert response.status_code == status
    assert response.json() == ({"data": {"username": "Alice"}} if error is None else {"detail": str(error)})
    update.assert_awaited_once_with("admin", " Alice ")

@pytest.mark.parametrize("payload", [{"password": "fixture"}, {
    "email": "user@example.com", "username": "Alice", "password": "fixture",
}])
def test_signin_requires_one_identifier_before_calling_service(client, mocker, payload):
    signin = mocker.patch.object(user_management, "signin_user")
    response = client.post("/user/signin", json=payload)
    assert response.status_code == 422
    assert response.json() == {"detail": "Provide exactly one login identifier"}
    signin.assert_not_awaited()


def test_signin_forwards_username_and_preserves_the_password_change_flag(client, mocker):
    outcome = {"data": {"user": {"id": "target", "must_change_password": True}}}
    signin = mocker.patch.object(user_management, "signin_user", return_value=outcome)
    mocker.patch.object(user_management, "record_security_event")
    response = client.post("/user/signin", json={"username": "Alice", "password": "fixture"})
    assert response.status_code == 200
    assert response.json()["data"]["user"]["must_change_password"] is True
    signin.assert_awaited_once_with(email=None, username="Alice", password="fixture")


def test_signup_preserves_distinct_username_conflict(client, mocker):
    signup = mocker.patch.object(
        user_management, "signup_user_with_invitation", side_effect=UsernameConflictError("USERNAME_ALREADY_EXISTS"),
    )
    mocker.patch.object(user_management, "record_security_event")
    response = client.post("/user/signup", json={
        "email": "user@example.com", "username": "Alice", "password": "FixturePass42", "invite_code": "invite",
    })
    assert response.status_code == 409 and response.json()["detail"] == "USERNAME_ALREADY_EXISTS"
    assert signup.await_args.kwargs["username"] == "Alice"
