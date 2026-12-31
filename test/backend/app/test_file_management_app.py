# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import asyncio

from test.common.file_streams import consume_response, object_stream

"""
Unit tests for management.api.file.management

We stub external dependencies before importing the app module to avoid
side effects and real network/storage calls.
"""

import json

# --- Bootstrap: insert stub modules BEFORE importing the app under test ---
# Add project backend root to sys.path
import os
import sys
import types
from typing import Any, AsyncGenerator, Dict, List
from unittest.mock import AsyncMock, MagicMock

import pytest
from nexent.storage.errors import DeadlineExceeded, NotFound, Unavailable
from fastapi import HTTPException

from test.common.contract_stubs import install_shared_contract_stub

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(CURRENT_DIR, "../../.."))
BACKEND_ROOT = os.path.join(PROJECT_ROOT, "backend")
if BACKEND_ROOT not in sys.path:
    sys.path.append(BACKEND_ROOT)


# Stub management.services.file.service to prevent importing the real service
services_pkg = types.ModuleType("services")
services_pkg.__path__ = []
sys.modules.setdefault("services", services_pkg)

# The empty-__path__ services stub blocks submodule imports; register the real
# audit_service (loaded from file) so the app module's audit import resolves
# and caplog can capture its records.
import importlib.util

_audit_spec = importlib.util.spec_from_file_location(
    "web.server.security_audit",
    os.path.join(BACKEND_ROOT, "..", "web", "server", "security_audit.py"),
)
_audit_module = importlib.util.module_from_spec(_audit_spec)
sys.modules["web.server.security_audit"] = _audit_module
_audit_spec.loader.exec_module(_audit_module)

sfms_stub = types.ModuleType("management.services.file.service")

async def _stub_upload_to_minio(files, folder, user_id=None):
    return []

async def _stub_upload_files_impl(
    destination,
    file,
    folder,
    index_name,
    user_id=None,
    uploader_tenant_id=None,
    upload_owner_service=None,
):
    return [], [], []

async def _stub_get_file_url_impl(object_name: str, expires: int, *, binding=None, northbound=False):
    if binding is not None:
        from contracts.file.tickets import issue_download_url

        return {"success": True, "url": issue_download_url(object_name, expires, binding=binding, northbound=northbound)}
    return {"success": True, "url": f"http://example.com/{object_name}"}

async def _stub_read_download(object_name: str, request):
    return b"", "application/octet-stream"

async def _stub_delete_file_impl(
    object_name: str,
    tenant_id: str | None = None,
    updated_by: str | None = None,
):
    return {"success": True}

async def _stub_list_files_impl(prefix: str, limit: int | None = None):
    files = [{"name": "a.txt", "url": "http://u", "key": "knowledge_base/a.txt"}]
    return files[:limit] if limit else files

def _stub_resolve_minio_upload_folder(
    folder: str | None,
    user_id: str | None = None,
    uploader_tenant_id: str | None = None,
) -> str:
    # Keep behavior consistent with production expectations for tests:
    # - knowledge_base stays shared
    # - otherwise default to attachments/{user_id} when user_id is present
    if folder == "knowledge_base":
        return "knowledge_base"
    if user_id:
        return f"attachments/{user_id}"
    return folder or "attachments"


def _stub_check_file_access(
    object_name: str,
    user_id: str | None,
    caller_tenant_id: str | None = None,
    required_permission: str = "READ",
) -> bool:
    """Stub for check_file_access - allows access by default for testing."""
    if not user_id:
        return False
    if object_name.startswith("attachments/"):
        # attachments/{user_id}/*: only owner can access
        expected_prefix = f"attachments/{user_id}"
        return object_name.startswith(expected_prefix)
    return False


def _stub_check_file_access_batch(
    object_names: List[str],
    user_id: str | None,
    caller_tenant_id: str | None = None,
) -> Dict[str, bool]:
    """Stub for check_file_access_batch - returns dict of object_name -> allowed."""
    return {
        name: _stub_check_file_access(name, user_id, caller_tenant_id)
        for name in object_names
    }

async def _stub_preprocess_files_generator(*_: Any, **__: Any) -> AsyncGenerator[str, None]:
    yield "data: {\"type\": \"progress\", \"progress\": 0}\n\n"
    yield "data: {\"type\": \"complete\", \"progress\": 100}\n\n"

async def _stub_resolve_preview_file(object_name: str):
    return object_name, "application/pdf", 1024

async def _stub_open_preview(actual_object_name, request, start=None, end=None):
    return object_stream(b'PDF content')


sfms_stub.upload_to_minio = _stub_upload_to_minio
sfms_stub.upload_files_impl = _stub_upload_files_impl
sfms_stub.get_file_url_impl = _stub_get_file_url_impl
sfms_stub.list_files_impl = _stub_list_files_impl
sfms_stub.preprocess_files_generator = _stub_preprocess_files_generator
sfms_stub.resolve_minio_upload_folder = _stub_resolve_minio_upload_folder
sfms_stub.check_file_access = _stub_check_file_access
sfms_stub.check_file_access_batch = _stub_check_file_access_batch
sys.modules["management.services.file.service"] = sfms_stub
setattr(services_pkg, "file_management_service", sfms_stub)

vdb_service_stub = types.ModuleType("management.services.knowledge_base.service")


class _StubElasticSearchService:
    @staticmethod
    def require_knowledge_base_edit_permission(index_name, user_id, tenant_id=None):
        return "EDIT"


vdb_service_stub.ElasticSearchService = _StubElasticSearchService
sys.modules["management.services.knowledge_base.service"] = vdb_service_stub
setattr(services_pkg, "vectordatabase_service", vdb_service_stub)


# Stub permission.authentication.session.get_current_user_id (the function actually used in the app)
utils_pkg = types.ModuleType("utils")
utils_pkg.__path__ = [os.path.join(BACKEND_ROOT, "utils")]
sys.modules.setdefault("utils", utils_pkg)

auth_utils_stub = types.ModuleType("permission.authentication.session")

def _stub_get_current_user_id(authorization):
    """Stub for get_current_user_id - returns user_id and tenant_id tuple."""
    if authorization is None or (isinstance(authorization, str) and not authorization.strip()):
        # Return None user_id when no auth (simulates real behavior in speed mode disabled)
        return (None, "tenant1")
    return ("user1", "tenant1")

auth_utils_stub.get_current_user_id = _stub_get_current_user_id
sys.modules["permission.authentication.session"] = auth_utils_stub
setattr(utils_pkg, "auth_utils", auth_utils_stub)


# Stub management.services.knowledge_base.ingestion.admission.submit_knowledge_files
fmu_stub = types.ModuleType("management.services.knowledge_base.ingestion.admission")
async def _stub_submit_knowledge_files(files: List[dict], index_name: str, actor, **kwargs):
    return {"task_id": "task-1"}
fmu_stub.submit_knowledge_files = _stub_submit_knowledge_files
sys.modules["management.services.knowledge_base.ingestion.admission"] = fmu_stub
setattr(utils_pkg, "file_management_utils", fmu_stub)


# Stub contracts.knowledge.scope.ProcessParams
consts_pkg = types.ModuleType("consts")
consts_pkg.__path__ = [os.path.join(BACKEND_ROOT, "consts")]
sys.modules.setdefault("consts", consts_pkg)

model_stub = types.ModuleType("contracts.agent.requests")
class ProcessParams:  # minimal stub
    def __init__(
        self,
        chunking_strategy: str,
        source_type: str,
        index_name: str,
        authorization: str | None,
        model_id: int | None = None,
    ):
        self.chunking_strategy = chunking_strategy
        self.source_type = source_type
        self.index_name = index_name
        self.authorization = authorization
        self.model_id = model_id
model_stub.ProcessParams = ProcessParams
sys.modules.setdefault("contracts.agent.requests", model_stub)
setattr(consts_pkg, "model", model_stub)

# Stub contracts.errors.exceptions with real exception classes so isinstance checks work
exceptions_stub = types.ModuleType("contracts.errors.exceptions")
class AppException(Exception): pass
class NotFoundException(Exception): pass
class OfficeConversionException(Exception): pass
class UnsupportedFileTypeException(Exception): pass
class FileTooLargeException(Exception): pass
class QuotaExceededError(Exception): pass
class UnauthorizedError(Exception): pass
exceptions_stub.AppException = AppException
exceptions_stub.NotFoundException = NotFoundException
exceptions_stub.AppException = AppException
exceptions_stub.OfficeConversionException = OfficeConversionException
exceptions_stub.UnsupportedFileTypeException = UnsupportedFileTypeException
exceptions_stub.FileTooLargeException = FileTooLargeException
exceptions_stub.QuotaExceededError = QuotaExceededError
exceptions_stub.UnauthorizedError = UnauthorizedError
install_shared_contract_stub(exceptions_stub, 'exceptions')
setattr(consts_pkg, "exceptions", exceptions_stub)


# Import the module under test after stubbing deps
file_management_app = __import__(
    "management.api.file.management", fromlist=["*"]
)
file_management_app.resolve_preview_file = _stub_resolve_preview_file
file_management_app.open_preview = _stub_open_preview
delivery = file_management_app.delivery


@pytest.fixture(autouse=True)
def source_grants(monkeypatch):
    async def granted(operation, check, names, user, tenant, **kwargs):
        return {key: (user, tenant, 1, 2) for key in names} if user == "user1" else {}

    monkeypatch.setattr(delivery, "read_download", _stub_read_download)
    monkeypatch.setattr("management.services.file.access.check_file_access", _stub_check_file_access)
    monkeypatch.setattr("management.services.file.access.run_blocking", granted)


def test_preview_preparation_deadline_keeps_production_envelope_without_error(monkeypatch, caplog):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(side_effect=DeadlineExceeded()))
    app = FastAPI()
    app.include_router(file_management_app.file_management_config_router)
    with TestClient(app) as client:
        response = client.get('/file/preview/knowledge_base/owned.pdf', headers={'Authorization': MOCK_AUTH})
    assert response.status_code == 500 and response.json() == {'message': 'Failed to preview file'}
    assert not [r for r in caplog.records if r.levelname == 'ERROR']


from management.api.file import http as file_http
from management.api.file import storage as file_storage

# --- Helpers ---

def make_upload_file(filename: str, content: bytes = b"data"):
    f = MagicMock()
    f.filename = filename
    f.read = AsyncMock(return_value=content)
    return f


# Mock authorization header for tests
MOCK_AUTH = "Bearer mock_token"
MOCK_AUTH_NONE = None


# --- Tests ---

@pytest.mark.asyncio
async def test_options_route_ok():
    resp = await file_management_app.options_route("any/path")
    assert resp.status_code == 200
    assert resp.body == b'{"detail":"OK"}'


@pytest.mark.asyncio
async def test_upload_files_success(monkeypatch):
    async def fake_upload_impl(
        dest,
        files,
        folder,
        index_name,
        user_id=None,
        uploader_tenant_id=None,
        upload_owner_service=None,
    ):
        assert upload_owner_service == "nexent-config"
        return [], ["/abs/path1"], ["a.txt"]

    monkeypatch.setattr(file_management_app, "upload_files_impl", fake_upload_impl)

    result = await file_management_app.upload_files(http_request=None,
        file=[make_upload_file("a.txt")], destination="local", folder="attachments", index_name=None,
        authorization=MOCK_AUTH
    )
    assert result.status_code == 200
    content = result.body.decode()
    assert "Files uploaded successfully" in content
    assert "a.txt" in content and "/abs/path1" in content


def test_upload_files_forbidden_for_read_only(monkeypatch):
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient

    mock_require_permission = MagicMock(
        side_effect=HTTPException(
            status_code=403,
            detail="No permission to modify this knowledge base",
        )
    )
    mock_upload_impl = AsyncMock()
    monkeypatch.setattr(file_management_app, "require_knowledge_base_edit_permission", mock_require_permission)
    monkeypatch.setattr(file_management_app, "upload_files_impl", mock_upload_impl)

    app = FastAPI()
    app.include_router(file_management_app.file_management_config_router)
    client = TestClient(app)

    response = client.post(
        "/file/upload",
        data={
            "destination": "minio",
            "folder": "knowledge_base",
            "index_name": "test_index",
        },
        files=[("file", ("read-only.txt", b"data", "text/plain"))],
        headers={"Authorization": MOCK_AUTH},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "No permission to modify this knowledge base"
    mock_require_permission.assert_called_once_with("test_index", "user1", "tenant1")
    mock_upload_impl.assert_not_called()


@pytest.mark.asyncio
async def test_upload_files_no_files_bad_request():
    with pytest.raises(Exception) as ei:
        await file_management_app.upload_files(http_request=None,
            file=[], destination="local", folder="attachments", index_name=None,
            authorization=MOCK_AUTH
        )
    assert "No files in the request" in str(ei.value)


@pytest.mark.asyncio
async def test_upload_files_no_valid_files_uploaded(monkeypatch):
    class UploadResult(tuple):
        def __new__(cls):
            result = super().__new__(cls, (["Failed to upload x.txt: parser unavailable"], [], []))
            result.quota_status = {"quota_status": "warning"}
            result.file_records = [
                {
                    "file_id": "failed-file",
                    "status": "FAILED",
                    "error_code": "UPLOAD_FAILED",
                    "error_message": "parser unavailable",
                    "failed_at": "2026-09-01T12:00:00+00:00",
                }
            ]
            return result

    async def fake_upload_impl(
        dest,
        files,
        folder,
        index_name,
        user_id=None,
        uploader_tenant_id=None,
        upload_owner_service=None,
    ):
        return UploadResult()

    monkeypatch.setattr(file_management_app, "upload_files_impl", fake_upload_impl)
    response = await file_management_app.upload_files(http_request=None,
        file=[make_upload_file("x.txt")], destination="minio", folder="attachments", index_name=None,
        authorization=MOCK_AUTH
    )

    assert response.status_code == 400
    assert response.body
    content = response.body.decode()
    assert '"message":"No valid files uploaded"' in content
    assert '"detail":"No valid files uploaded"' in content
    assert '"quota_status":"warning"' in content
    assert "parser unavailable" in content
    assert "failed-file" in content
    assert '"failed_at":"2026-09-01T12:00:00Z"' in content


@pytest.mark.asyncio
async def test_upload_files_internal_error(monkeypatch):
    """Test upload_files with internal error returns 500."""
    async def fake_upload_impl(
        dest,
        files,
        folder,
        index_name,
        user_id=None,
        uploader_tenant_id=None,
        upload_owner_service=None,
    ):
        raise RuntimeError("Storage failed")

    monkeypatch.setattr(file_management_app, "upload_files_impl", fake_upload_impl)
    with pytest.raises(Exception) as ei:
        await file_management_app.upload_files(http_request=None,
            file=[make_upload_file("a.txt")], destination="local", folder="attachments", index_name=None,
            authorization=MOCK_AUTH
        )
    assert "File upload error" in str(ei.value)


@pytest.mark.asyncio
async def test_get_storage_file_maps_unauthorized_error(monkeypatch):

    def unauthorized(*_args, **_kwargs):
        raise file_management_app.UnauthorizedError('token expired')
    monkeypatch.setattr(file_management_app, 'get_current_user_id', unauthorized)
    with pytest.raises(HTTPException) as raised:
        await file_management_app.get_storage_file(object_name='knowledge_base/a.txt', download='', expires=60, filename=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert raised.value.status_code == 401
    assert raised.value.detail == 'token expired'


@pytest.mark.asyncio
async def test_process_files_success(monkeypatch):
    submit = AsyncMock(return_value={"task_id": "task-a"})
    monkeypatch.setattr(file_management_app, "submit_knowledge_files", submit)
    response = await file_management_app.process_files(
        files=[{"file_id": "fid-a", "path_or_url": "kb/a", "filename": "a.txt"}],
        chunking_strategy="basic", index_name="kb1", destination="minio", authorization=MOCK_AUTH,
    )
    assert response.status_code == 201
    assert json.loads(response.body) == {"message": "Files processing triggered successfully", "process_tasks": {"task_id": "task-a"}}
    files, index_name, actor = submit.call_args.args
    assert index_name == "kb1" and actor.user_id == "user1" and actor.tenant_id == "tenant1"
    assert files[0]["file_id"] == "fid-a"


@pytest.mark.asyncio
@pytest.mark.parametrize("result,message", [(None,"Data process service failed"), ({"status":"error","message":"boom"},"boom")])
async def test_process_files_error_response(monkeypatch, result, message):
    monkeypatch.setattr(file_management_app, "submit_knowledge_files", AsyncMock(return_value=result))
    with pytest.raises(HTTPException) as error:
        await file_management_app.process_files(files=[{"path_or_url":"kb/a"}], chunking_strategy="basic",
            index_name="kb", destination="minio", authorization=MOCK_AUTH)
    assert error.value.status_code == 500 and error.value.detail == message


@pytest.mark.asyncio
async def test_process_files_does_not_overwrite_uncertain_admission(monkeypatch):
    result = {"status":"failed","task_ids":[],"results":[{"file_id":"fid-a","status":"FAILED","error_code":"KNOWLEDGE_OUTCOME_UNKNOWN"}],"submitted_count":0,"failed_count":1}
    lifecycle = types.ModuleType("management.db.knowledge_base.file_lifecycle")
    lifecycle.transition_file_record = MagicMock()
    monkeypatch.setitem(sys.modules, lifecycle.__name__, lifecycle)
    monkeypatch.setattr(file_management_app, "submit_knowledge_files", AsyncMock(return_value=result))
    with pytest.raises(HTTPException) as error:
        await file_management_app.process_files(files=[{"file_id":"fid-a"}],chunking_strategy="basic",
            index_name="kb",destination="minio",authorization=MOCK_AUTH)
    assert error.value.status_code == 500
    lifecycle.transition_file_record.assert_not_called()


@pytest.mark.asyncio
async def test_process_files_partial_batch_preserves_envelope_and_has_no_old_chain_writes(monkeypatch):
    failure = {"file_id":"fid-b","status":"FAILED","error_code":"060108","error_message":None}
    result = {"status":"partial_success","task_ids":["task-a"],"results":[{"file_id":"fid-a","status":"SUBMITTED","task_id":"task-a"},failure],"submitted_count":1,"failed_count":1}
    lifecycle = types.ModuleType("management.db.knowledge_base.file_lifecycle")
    lifecycle.transition_file_record = MagicMock()
    monkeypatch.setitem(sys.modules, lifecycle.__name__, lifecycle)
    monkeypatch.setattr(file_management_app, "submit_knowledge_files", AsyncMock(return_value=result))
    response = await file_management_app.process_files(files=[{"file_id":"fid-a"},{"file_id":"fid-b"}],
        chunking_strategy="basic",index_name="kb",destination="minio",authorization=MOCK_AUTH)
    assert response.status_code == 201
    assert json.loads(response.body) == {"message":"Files processing partially triggered","process_tasks":result,"failed_files":[failure]}
    lifecycle.transition_file_record.assert_not_called()


@pytest.mark.asyncio
async def test_process_files_all_failed_is_not_reported_as_success(monkeypatch):
    result = {"status":"failed","task_ids":[],"results":[{"status":"FAILED"},{"status":"FAILED"}],"submitted_count":0,"failed_count":2}
    monkeypatch.setattr(file_management_app, "submit_knowledge_files", AsyncMock(return_value=result))
    with pytest.raises(HTTPException) as error:
        await file_management_app.process_files(files=[{"file_id":"fid-a"},{"file_id":"fid-b"}],
            chunking_strategy="basic",index_name="kb",destination="minio",authorization=MOCK_AUTH)
    assert error.value.status_code == 500
























@pytest.mark.asyncio
async def test_get_storage_files_maps_unauthorized_error(monkeypatch):
    def unauthorized(_authorization):
        raise file_management_app.UnauthorizedError("token expired")

    monkeypatch.setattr(file_management_app, "get_current_user_id", unauthorized)

    with pytest.raises(HTTPException) as raised:
        await file_management_app.get_storage_files(
            prefix="", limit=10, include_urls=True, authorization=MOCK_AUTH
        )

    assert raised.value.status_code == 401
    assert raised.value.detail == "token expired"


@pytest.mark.asyncio
async def test_get_storage_file_batch_urls_maps_unauthorized_error(monkeypatch):
    def unauthorized(_authorization):
        raise file_management_app.UnauthorizedError("token expired")

    monkeypatch.setattr(file_management_app, "get_current_user_id", unauthorized)

    with pytest.raises(HTTPException) as raised:
        await file_management_app.get_storage_file_batch_urls(
            request_data={"object_names": ["knowledge_base/a.txt"]},
            expires=60,
            authorization=MOCK_AUTH,
        )

    assert raised.value.status_code == 401
    assert raised.value.detail == "token expired"


# --- storage_upload_files tests ---

@pytest.mark.asyncio
async def test_storage_upload_files_knowledge_base_folder(monkeypatch):
    """Generic storage uploads cannot create unowned knowledge-base objects."""
    f1 = make_upload_file("shared.pdf")
    with pytest.raises(HTTPException) as exc_info:
        await file_storage.storage_upload_files(http_request=None,
            files=[f1],
            folder="knowledge_base",
            authorization=MOCK_AUTH
        )
    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_storage_upload_files_attachments_folder_user_isolation(monkeypatch):
    """Test storage_upload_files with attachments folder uses user_id for isolation."""
    captured_params = {}

    async def fake_upload(files, folder, user_id=None, **kwargs):
        captured_params["folder"] = folder
        captured_params["user_id"] = user_id
        return [{"success": True, "file_name": "private.txt"}]

    monkeypatch.setattr(file_storage, "upload_to_minio", fake_upload)

    f1 = make_upload_file("private.txt")
    result = await file_storage.storage_upload_files(http_request=None,
        files=[f1],
        folder="attachments",
        authorization=MOCK_AUTH
    )
    # Folder should be prefixed with user_id
    assert captured_params["folder"] == "attachments/user1"
    assert result["success_count"] == 1


@pytest.mark.asyncio
async def test_storage_upload_files_attachments_no_auth_uses_raw_folder(monkeypatch):
    """Test storage_upload_files without auth uses raw folder name."""
    captured_params = {}

    async def fake_upload(files, folder, user_id=None):
        captured_params["folder"] = folder
        captured_params["user_id"] = user_id
        return [{"success": True, "file_name": "test.txt"}]

    monkeypatch.setattr(file_storage, "upload_to_minio", fake_upload)

    f1 = make_upload_file("test.txt")
    result = await file_storage.storage_upload_files(http_request=None,
        files=[f1],
        folder="attachments",
        authorization=MOCK_AUTH_NONE
    )
    # Without user_id, folder should be raw value
    assert captured_params["folder"] == "attachments"
    assert captured_params["user_id"] is None
    assert result["success_count"] == 1


@pytest.mark.asyncio
async def test_storage_upload_files_counts(monkeypatch):
    async def fake_upload(files, folder, user_id=None):
        return [
            {"success": True, "file_name": "a.txt"},
            {"success": False, "file_name": "b.txt", "error": "x"},
        ]

    monkeypatch.setattr(file_storage, "upload_to_minio", fake_upload)
    f1 = make_upload_file("a.txt")
    f2 = make_upload_file("b.txt")
    result = await file_storage.storage_upload_files(http_request=None,
        files=[f1, f2],
        folder="attachments",
        authorization=MOCK_AUTH
    )
    assert result["message"].startswith("Processed 2")
    assert result["success_count"] == 1
    assert result["failed_count"] == 1
    assert len(result["results"]) == 2


@pytest.mark.asyncio
async def test_storage_upload_files_internal_error(monkeypatch):
    """Test storage_upload_files with internal error returns 500."""
    async def fake_upload(files, folder, user_id=None):
        raise RuntimeError("MinIO connection failed")

    monkeypatch.setattr(file_storage, "upload_to_minio", fake_upload)
    f1 = make_upload_file("a.txt")

    with pytest.raises(Exception) as ei:
        await file_storage.storage_upload_files(http_request=None,
            files=[f1],
            folder="attachments",
            authorization=MOCK_AUTH
        )
    assert "Storage upload error" in str(ei.value)


# --- get_storage_files tests ---

@pytest.mark.asyncio
async def test_get_storage_files_include_and_strip_urls(monkeypatch):
    async def fake_list(prefix, limit):
        return [
            {"name": "a", "url": "http://u", "key": "knowledge_base/a.txt"},
            {"name": "b", "key": "attachments/user1/b.txt"}
        ]

    monkeypatch.setattr(file_management_app, "list_files_impl", fake_list)
    monkeypatch.setattr(file_management_app, "issue_download_url", lambda key, **kwargs: "https://gateway.invalid/" + key)
    # include URLs
    out1 = await file_management_app.get_storage_files(
        prefix="", limit=10, include_urls=True, authorization=MOCK_AUTH
    )
    assert out1["total"] == 2
    assert out1["files"][0]["url"] == "https://gateway.invalid/knowledge_base/a.txt"
    # strip URLs
    out2 = await file_management_app.get_storage_files(
        prefix="", limit=10, include_urls=False, authorization=MOCK_AUTH
    )
    assert out2["total"] == 2
    assert "url" not in out2["files"][0]


@pytest.mark.asyncio
async def test_get_storage_files_with_user_id_filters_by_access(monkeypatch):
    """Test that get_storage_files filters files based on user access control."""
    async def fake_list(prefix, limit):
        return [
            {"name": "a", "key": "knowledge_base/shared.txt"},
            {"name": "b", "key": "attachments/user1/mine.txt"},
            {"name": "c", "key": "attachments/user2/theirs.txt"},  # Should be filtered out
            {"name": "d", "key": "attachments/another_user/private.txt"},  # Should be filtered out
        ]

    monkeypatch.setattr(file_management_app, "list_files_impl", fake_list)

    issued = []
    monkeypatch.setattr(file_management_app, "issue_download_url", lambda key, **kwargs: issued.append(key) or "url")
    out = await file_management_app.get_storage_files(
        prefix="", limit=10, include_urls=True, authorization=MOCK_AUTH
    )
    assert issued == ["knowledge_base/shared.txt", "attachments/user1/mine.txt"]
    # user1 can access knowledge_base and attachments/user1
    keys = [f["key"] for f in out["files"]]
    assert "knowledge_base/shared.txt" in keys
    assert "attachments/user1/mine.txt" in keys
    assert "attachments/user2/theirs.txt" not in keys
    assert "attachments/another_user/private.txt" not in keys


@pytest.mark.asyncio
async def test_source_listing_removes_stale_url_when_signing_fails(monkeypatch):
    key = "knowledge_base/report.txt"
    inventory = AsyncMock(return_value=[{"key": key, "url": "stale"}])
    monkeypatch.setattr(file_management_app, "list_files_impl", inventory)
    monkeypatch.setattr(file_management_app, "issue_download_url",
                        MagicMock(side_effect=file_management_app.InvalidObjectTicket()))
    result = await file_management_app.get_storage_files(
        prefix="knowledge_base/", limit=1, include_urls=True, authorization=MOCK_AUTH,
    )
    assert result == {"total": 1, "files": [{"key": key}]}


@pytest.mark.asyncio
async def test_get_storage_files_no_auth_returns_no_files(monkeypatch):
    """Test that unauthenticated requests cannot list storage objects."""
    async def fake_list(prefix, limit):
        return [
            {"name": "a", "key": "knowledge_base/shared.txt"},
            {"name": "b", "key": "attachments/user1/mine.txt"},
        ]

    monkeypatch.setattr(file_management_app, "list_files_impl", fake_list)

    out = await file_management_app.get_storage_files(
        prefix="", limit=10, include_urls=False, authorization=MOCK_AUTH_NONE
    )
    assert out["files"] == []


@pytest.mark.asyncio
async def test_get_storage_files_error(monkeypatch):
    async def boom(prefix, limit):
        raise RuntimeError("oops")

    monkeypatch.setattr(file_management_app, "list_files_impl", boom)
    with pytest.raises(Exception) as ei:
        await file_management_app.get_storage_files(
            prefix="p", limit=1, include_urls=True, authorization=MOCK_AUTH
        )
    assert "Failed to get file list" in str(ei.value) or "Get storage files error" in str(ei.value)


# --- get_storage_file tests ---

@pytest.mark.asyncio
async def test_get_storage_file_redirect(monkeypatch):

    async def fake_get_url(object_name, expires, **kwargs):
        return {'success': True, 'url': 'http://example.com/a'}
    monkeypatch.setattr(delivery, 'get_file_url_impl', fake_get_url)
    resp = await file_management_app.get_storage_file(object_name='attachments/user1/a.txt', download='redirect', expires=60, filename='a.txt', authorization=MOCK_AUTH, http_request=make_download_request())
    assert 300 <= resp.status_code < 400
    assert resp.headers['location'] == 'http://example.com/a'


@pytest.mark.asyncio
async def test_get_storage_file_stream(monkeypatch):

    async def fake_get_stream(object_name, request):

        async def gen():
            yield b'chunk1'
        return (gen(), 'text/plain')
    monkeypatch.setattr(delivery, 'open_download', fake_get_stream)
    resp = await file_management_app.get_storage_file(object_name='attachments/user1/a.txt', download='stream', expires=60, filename='a.txt', authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.headers['content-type'].startswith('text/plain')
    assert resp.media_type == 'text/plain'
    content_disposition = resp.headers.get('content-disposition', '')
    assert 'attachment' in content_disposition
    assert 'a.txt' in content_disposition
    chunks = []
    async for part in resp.body_iterator:
        chunks.append(part)
    assert b'chunk1' in b''.join(chunks)


@pytest.mark.asyncio
async def test_get_storage_file_base64_success(monkeypatch):
    """get_storage_file should return JSON with base64 content when download=base64."""

    async def fake_get_stream(object_name, request):

        class FakeStream:

            def read(self):
                return b'hello-bytes'
        return (FakeStream().read(), 'image/png')
    monkeypatch.setattr(delivery, 'read_download', fake_get_stream)
    resp = await file_management_app.get_storage_file(object_name='attachments/user1/img.png', download='base64', expires=60, filename=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "private, no-store"
    data = resp.body.decode()
    assert '"success":true' in data
    assert '"content_type":"image/png"' in data


@pytest.mark.asyncio
async def test_get_storage_file_base64_read_error(monkeypatch):
    """get_storage_file should raise HTTPException when reading stream fails in base64 mode."""

    async def fake_get_stream(object_name, request):

        class FakeStream:

            def read(self):
                raise RuntimeError('read-failed')
        return (FakeStream().read(), 'image/png')
    monkeypatch.setattr(delivery, 'read_download', fake_get_stream)
    with pytest.raises(Exception) as exc_info:
        await file_management_app.get_storage_file(object_name='attachments/user1/img.png', download='base64', expires=60, filename=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert 'Failed to get file.' in str(exc_info.value)


@pytest.mark.asyncio
async def test_get_storage_file_metadata(monkeypatch):

    async def fake_get_url(object_name, expires, **kwargs):
        return {'success': True, 'url': 'http://example.com/x'}
    monkeypatch.setattr(delivery, 'get_file_url_impl', fake_get_url)
    result = await file_management_app.get_storage_file(object_name='attachments/user1/x', download='ignore', expires=10, filename='x.txt', authorization=MOCK_AUTH, http_request=make_download_request())
    assert result['url'] == 'http://example.com/x'


@pytest.mark.asyncio
async def test_get_storage_file_error(monkeypatch):

    async def boom_url(object_name, expires, **kwargs):
        raise RuntimeError('x')
    monkeypatch.setattr(delivery, 'get_file_url_impl', boom_url)
    with pytest.raises(Exception) as ei:
        await file_management_app.get_storage_file(object_name='attachments/user1/x', download='ignore', expires=1, filename='x.txt', authorization=MOCK_AUTH, http_request=make_download_request())
    assert 'Failed to get file information' in str(ei.value) or 'Failed to get file' in str(ei.value)


@pytest.mark.asyncio
async def test_get_storage_file_access_denied_for_attachments(monkeypatch):
    """Test that access to other user's attachments is forbidden."""

    def fake_check_access(object_name, user_id, caller_tenant_id=None, required_permission='READ'):
        if object_name.startswith('attachments/'):
            expected_prefix = f'attachments/{user_id}'
            return object_name.startswith(expected_prefix)
        return object_name.startswith('knowledge_base/')
    monkeypatch.setattr("management.services.file.access.check_file_access", fake_check_access)
    with pytest.raises(Exception) as ei:
        await file_management_app.get_storage_file(object_name='attachments/other_user/file.txt', download='ignore', expires=60, filename='file.txt', authorization=MOCK_AUTH, http_request=make_download_request())
    assert 'permission' in str(ei.value).lower() or 'forbidden' in str(ei.value).lower()


@pytest.mark.asyncio
async def test_get_storage_file_uses_bound_knowledge_redirect(monkeypatch):
    issue = MagicMock(return_value="/api/file/download/authorized")
    monkeypatch.setattr("contracts.file.tickets.issue_download_url", issue)
    result = await file_management_app.get_storage_file(
        object_name="knowledge_base/shared.pdf", download="redirect", expires=60,
        filename="shared.pdf", authorization=MOCK_AUTH, http_request=make_download_request(),
    )
    issue.assert_called_once_with("knowledge_base/shared.pdf", 60, binding=("user1", "tenant1", 1, 2), northbound=False)
    assert result.headers["location"] == "/api/file/download/authorized"


@pytest.mark.asyncio
async def test_source_link_must_match_key_user_and_mode_before_stat(monkeypatch):
    from contracts.file.tickets import issue_object_ticket
    from management.api.file import ticket

    monkeypatch.setattr(ticket.environment, "JWT_SECRET", "synthetic")
    fetch = AsyncMock()
    monkeypatch.setattr(ticket, "download_authorized_object_response", fetch)
    key = "knowledge_base/shared.pdf"
    token = issue_object_ticket(key, 60, secret="synthetic", binding=("user1", "tenant1", 1, 2))
    for requested, mode in ((key, "redirect"), (key + ".other", "stream"), ("attachments/user1/x", "stream")):
        with pytest.raises(HTTPException) as denied:
            await file_management_app.get_storage_file(
                object_name=requested, download=mode, expires=60, filename=None,
                authorization=MOCK_AUTH, http_request=make_download_request(), ticket=token,
            )
        assert denied.value.status_code == 403
    fetch.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("error, status", [
    (NotFound, 502), (Unavailable, 502), (DeadlineExceeded, 504),
])
async def test_bound_source_link_stops_before_stream_on_storage_error(monkeypatch, error, status):
    from contracts.file.tickets import issue_object_ticket
    from management.api.file import ticket

    key = "knowledge_base/shared.pdf"
    token = issue_object_ticket(key, 60, secret="synthetic", binding=("user1", "tenant1", 1, 2))
    monkeypatch.setattr(ticket.environment, "JWT_SECRET", "synthetic")
    ports = MagicMock()
    stat = ports.return_value.__enter__.return_value.stat
    stat.side_effect = error()
    opening = AsyncMock()
    monkeypatch.setattr(ticket, "file_read_ports", ports)
    monkeypatch.setattr(ticket, "open_preview", opening)

    async def inline(name, action, *args, **kwargs):
        return action(*args)

    monkeypatch.setattr(ticket, "run_blocking", inline)
    with pytest.raises(HTTPException) as caught:
        await file_management_app.get_storage_file(
            object_name=key, download="stream", expires=60, filename=None,
            authorization=MOCK_AUTH, http_request=make_download_request(), ticket=token,
        )
    assert caught.value.status_code == status
    stat.assert_called_once()
    opening.assert_not_awaited()


@pytest.mark.asyncio
async def test_source_link_rejects_invalid_ttl_for_single_and_batch():
    key = "knowledge_base/shared.pdf"
    with pytest.raises(HTTPException) as denied:
        await file_management_app.get_storage_file(
            object_name=key, download="ignore", expires=0, filename=None,
            authorization=MOCK_AUTH, http_request=make_download_request(),
        )
    assert denied.value.status_code == 400
    batch = await file_management_app.get_storage_file_batch_urls(
        request_data={"object_names": [key]}, expires=0, authorization=MOCK_AUTH,
    )
    assert batch["success_count"] == 0 and not batch["results"][0].get("url")


@pytest.mark.asyncio
async def test_source_outage_is_not_a_permission_denial(monkeypatch):
    key = "knowledge_base/one"
    monkeypatch.setattr("management.services.file.access.run_blocking",
                        AsyncMock(side_effect=Unavailable()))
    prepare = AsyncMock()
    monkeypatch.setattr(file_management_app, "resolve_preview_file", prepare)
    with pytest.raises(HTTPException) as caught:
        await file_management_app.preview_file(
            object_name=key, authorization=MOCK_AUTH, http_request=make_download_request(),
        )
    assert caught.value.status_code == 503
    prepare.assert_not_awaited()


@pytest.mark.asyncio
async def test_batch_distinguishes_unavailable_and_denied_sources(monkeypatch):
    allowed, offline, denied = ("knowledge_base/" + name for name in ("one", "two", "three"))

    async def mixed(operation, check, names, user, tenant, *, unavailable, **kwargs):
        unavailable.add(offline)
        return {allowed: (user, tenant, 1, 2)}

    monkeypatch.setattr("management.services.file.access.run_blocking", mixed)
    issue = AsyncMock(return_value={"success": True, "url": "/authorized"})
    monkeypatch.setattr(file_management_app, "get_file_url_impl", issue)
    batch = await file_management_app.get_storage_file_batch_urls(
        request_data={"object_names": [offline, allowed, denied]}, expires=60, authorization=MOCK_AUTH,
    )
    assert [item["error"] for item in batch["results"]] == ["File service unavailable", None, "Access denied"]
    assert batch["success_count"] == 1
    issue.assert_awaited_once_with(object_name=allowed, expires=60, binding=("user1", "tenant1", 1, 2))


@pytest.mark.asyncio
async def test_failed_batch_lookup_does_not_sign_or_expose_internal_details(monkeypatch):
    monkeypatch.setattr("management.services.file.access.run_blocking",
                        AsyncMock(side_effect=RuntimeError("internal lookup failure")))
    issue = AsyncMock()
    monkeypatch.setattr(file_management_app, "get_file_url_impl", issue)
    with pytest.raises(HTTPException) as caught:
        await file_management_app.get_storage_file_batch_urls(
            request_data={"object_names": ["knowledge_base/one"]}, expires=60, authorization=MOCK_AUTH,
        )
    assert caught.value.status_code == 500
    assert "internal lookup failure" not in caught.value.detail
    issue.assert_not_awaited()


@pytest.mark.asyncio
async def test_source_authorization_timeout_does_not_open_download(monkeypatch):
    monkeypatch.setattr("management.services.file.access.run_blocking",
                        AsyncMock(side_effect=DeadlineExceeded()))
    opening = AsyncMock()
    monkeypatch.setattr(delivery, "open_download", opening)
    response = await file_management_app.get_storage_file(
        object_name="knowledge_base/one", download="stream", expires=60, filename=None,
        authorization=MOCK_AUTH, http_request=make_download_request(),
    )
    assert response.status_code == 500
    opening.assert_not_awaited()


@pytest.mark.asyncio
async def test_source_authorization_backpressure_keeps_existing_error(monkeypatch):
    busy = file_management_app.ManagementReadBusyError
    monkeypatch.setattr("management.services.file.access.run_blocking", AsyncMock(side_effect=busy()))
    with pytest.raises(busy):
        await file_management_app.get_storage_file(
            object_name="knowledge_base/one", download="stream", expires=60, filename=None,
            authorization=MOCK_AUTH, http_request=make_download_request(),
        )
    with pytest.raises(busy):
        await file_management_app.get_storage_files(
            prefix="", limit=1, include_urls=True, authorization=MOCK_AUTH,
        )
    with pytest.raises(busy):
        await file_management_app.get_storage_file_batch_urls(
            request_data={"object_names": ["knowledge_base/one"]}, expires=5, authorization=MOCK_AUTH,
        )


# --- remove_storage_file tests ---

@pytest.mark.asyncio
async def test_remove_storage_file_success(monkeypatch):
    calls = []

    async def ok_delete(object_name, tenant_id=None, updated_by=None):
        calls.append((object_name, tenant_id, updated_by))
        return {"success": True}

    monkeypatch.setattr(file_management_app, "delete_file_impl", ok_delete)
    result = await file_management_app.remove_storage_file(
        object_name="attachments/user1/x",
        authorization=MOCK_AUTH
    )
    assert result["success"] is True
    assert calls == [("attachments/user1/x", "tenant1", "user1")]


@pytest.mark.asyncio
async def test_remove_storage_file_access_denied(monkeypatch):
    """Test that deletion of other user's file is forbidden."""
    async def deny_delete(*args, **kwargs):
        raise PermissionError("You don't have permission to delete this file")

    monkeypatch.setattr(file_management_app, 'delete_file_impl', deny_delete)

    with pytest.raises(Exception) as ei:
        await file_management_app.remove_storage_file(
            object_name="attachments/other_user/file.txt",
            authorization=MOCK_AUTH
        )
    assert "permission" in str(ei.value).lower() or "forbidden" in str(ei.value).lower()


@pytest.mark.asyncio
async def test_remove_storage_file_error(monkeypatch):
    async def boom_delete(object_name, tenant_id=None, updated_by=None):
        raise RuntimeError("nope")

    monkeypatch.setattr(file_management_app, "delete_file_impl", boom_delete)
    with pytest.raises(Exception) as ei:
        await file_management_app.remove_storage_file(
            object_name="attachments/user1/x",
            authorization=MOCK_AUTH
        )
    assert "Failed to delete file" in str(ei.value) or "Remove storage file error" in str(ei.value)


@pytest.mark.asyncio
async def test_remove_storage_file_maps_tenant_ownership_failure_to_forbidden(monkeypatch):
    async def deny_delete(object_name, tenant_id=None, updated_by=None):
        raise PermissionError("not owned by tenant")

    monkeypatch.setattr(file_management_app, "delete_file_impl", deny_delete)
    with pytest.raises(HTTPException) as exc_info:
        await file_management_app.remove_storage_file(
            object_name="knowledge_base/private.pdf",
            authorization=MOCK_AUTH,
        )

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "not owned by tenant"


@pytest.mark.asyncio
async def test_remove_storage_file_deadline_retains_500_without_duplicate_error(monkeypatch):
    async def timed_out(*args, **kwargs):
        raise file_management_app.DeadlineExceeded()

    logger = MagicMock()
    monkeypatch.setattr(file_management_app, 'delete_file_impl', timed_out)
    monkeypatch.setattr(file_management_app, 'logger', logger)
    with pytest.raises(HTTPException) as raised:
        await file_management_app.remove_storage_file(object_name='knowledge_base/owned', authorization=MOCK_AUTH)
    assert raised.value.status_code == 500 and raised.value.detail == 'Remove storage file error.'
    logger.exception.assert_not_called()


# --- get_storage_file_batch_urls tests ---

@pytest.mark.asyncio
async def test_get_storage_file_batch_urls_validation_error():
    with pytest.raises(Exception) as ei:
        await file_management_app.get_storage_file_batch_urls(
            request_data={}, expires=10, authorization=MOCK_AUTH
        )
    assert "object_names" in str(ei.value)


@pytest.mark.asyncio
async def test_get_storage_file_batch_urls_mixed(monkeypatch):
    async def fake_get(object_name, expires, **kwargs):
        if object_name == "attachments/user1/ok.txt":
            return {"success": True, "url": "http://u"}
        raise RuntimeError("bad")

    monkeypatch.setattr(file_management_app, "get_file_url_impl", fake_get)
    out = await file_management_app.get_storage_file_batch_urls(
        request_data={"object_names": ["attachments/user1/ok.txt", "attachments/user1/bad.txt"]}, expires=5, authorization=MOCK_AUTH
    )
    assert out["total"] == 2
    assert out["success_count"] == 1
    assert any(item["object_name"] == "attachments/user1/bad.txt" and item["success"] is False for item in out["results"])


@pytest.mark.asyncio
async def test_get_storage_file_batch_urls_all_denied(monkeypatch):
    """Test batch URLs when all files are denied access."""
    monkeypatch.setattr("management.services.file.access.run_blocking", AsyncMock(return_value={}))

    async def fake_get(object_name, expires, **kwargs):
        return {"success": True, "url": "http://u"}

    monkeypatch.setattr(file_management_app, "get_file_url_impl", fake_get)

    out = await file_management_app.get_storage_file_batch_urls(
        request_data={"object_names": ["knowledge_base/file1.txt", "knowledge_base/file2.txt"]},
        expires=5,
        authorization=MOCK_AUTH
    )
    assert out["total"] == 2
    assert out["success_count"] == 0
    assert out["failed_count"] == 2
    assert all(item["success"] is False and item["error"] == "Access denied" for item in out["results"])


@pytest.mark.asyncio
async def test_get_storage_file_batch_urls_error(monkeypatch):
    """Test batch URLs with internal error returns error in results, not exception."""
    def fake_check_access(object_name, user_id, caller_tenant_id=None, required_permission="READ"):
        return True

    async def fake_get(object_name, expires, **kwargs):
        raise RuntimeError("Internal error")

    monkeypatch.setattr("management.services.file.access.check_file_access", fake_check_access)
    monkeypatch.setattr(file_management_app, "get_file_url_impl", fake_get)

    out = await file_management_app.get_storage_file_batch_urls(
        request_data={"object_names": ["attachments/user1/file1.txt"]},
        expires=5,
        authorization=MOCK_AUTH
    )
    # Error should be captured in results, not raised
    assert out["total"] == 1
    assert out["success_count"] == 0
    assert out["failed_count"] == 1
    assert "Internal error" in out["results"][0]["error"]


# --- Tests for build_content_disposition_header ---

def test_build_content_disposition_header_ascii():
    """Test build_content_disposition_header with ASCII filename"""
    result = file_http.build_content_disposition_header("test.pdf")
    assert result == 'attachment; filename="test.pdf"'


def test_build_content_disposition_header_non_ascii():
    """Test build_content_disposition_header with non-ASCII filename"""
    result = file_http.build_content_disposition_header("测试文件.pdf")
    assert 'attachment; filename=' in result
    assert 'filename*=UTF-8' in result
    assert '测试文件' in result or '%E6%B5%8B%E8%AF%95' in result


def test_build_content_disposition_header_non_ascii_with_extension():
    """Test build_content_disposition_header with non-ASCII filename and extension"""
    result = file_http.build_content_disposition_header("文档.docx")
    assert 'attachment; filename=' in result
    assert 'filename*=UTF-8' in result
    assert '.docx' in result


def test_build_content_disposition_header_exception_handling(monkeypatch):
    """Test build_content_disposition_header exception handling"""
    def boom(_value: str, safe: str = "") -> str:
        raise RuntimeError("quote failure")

    monkeypatch.setattr("management.api.file.http.quote", boom)

    result = file_http.build_content_disposition_header("测试.pdf")
    assert 'attachment; filename=' in result
    assert 'filename*=UTF-8' not in result


def test_build_content_disposition_header_inline_ascii():
    """Test build_content_disposition_header with inline=True for ASCII filename"""
    result = file_http.build_content_disposition_header("test.pdf", inline=True)
    assert result == 'inline; filename="test.pdf"'
    assert 'attachment' not in result


def test_build_content_disposition_header_inline_non_ascii():
    """Test build_content_disposition_header with inline=True for non-ASCII filename"""
    result = file_http.build_content_disposition_header("测试文档.pdf", inline=True)
    assert 'inline; filename=' in result
    assert 'attachment' not in result
    assert 'filename*=UTF-8' in result


def test_build_content_disposition_header_inline_false_explicit():
    """Test build_content_disposition_header with inline=False explicitly"""
    result = file_http.build_content_disposition_header("test.pdf", inline=False)
    assert result == 'attachment; filename="test.pdf"'
    assert 'inline' not in result


def test_build_content_disposition_header_inline_exception_handling(monkeypatch):
    """Test build_content_disposition_header inline mode exception handling"""
    def boom(_value: str, safe: str = "") -> str:
        raise RuntimeError("quote failure")

    monkeypatch.setattr("management.api.file.http.quote", boom)

    result = file_http.build_content_disposition_header("中文.pdf", inline=True)
    assert 'inline; filename=' in result
    assert 'attachment' not in result


def test_build_content_disposition_header_empty_filename():
    """Test build_content_disposition_header with empty/None filename"""
    result = file_http.build_content_disposition_header(None)
    assert 'attachment; filename="download"' in result


def test_build_content_disposition_header_sanitizes_control_chars():
    """Test that control characters are removed from filename"""
    result = file_http.build_content_disposition_header("test\x00file.pdf")
    assert 'testfile.pdf' in result


def test_build_content_disposition_header_sanitizes_backslash():
    """Test that backslash is replaced with underscore"""
    result = file_http.build_content_disposition_header("test\\file.pdf")
    assert '_' in result
    assert '\\' not in result


def test_build_content_disposition_header_sanitizes_leading_dots():
    """Test that leading dots are removed (Windows restriction)"""
    result = file_http.build_content_disposition_header(".hidden.pdf")
    assert '.hidden.pdf' not in result or result == 'attachment; filename="hidden.pdf"'


# --- Tests for get_storage_file with filename parameter ---

@pytest.mark.asyncio
async def test_get_storage_file_stream_with_filename(monkeypatch):
    """Test get_storage_file stream mode with filename parameter"""

    async def fake_get_stream(object_name, request):

        async def gen():
            yield b'chunk1'
        return (gen(), 'application/pdf')
    monkeypatch.setattr(delivery, 'open_download', fake_get_stream)
    resp = await file_management_app.get_storage_file(object_name='attachments/user1/file.pdf', download='stream', expires=60, filename='原始文件名.pdf', authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.media_type == 'application/pdf'
    content_disposition = resp.headers.get('content-disposition', '')
    assert '原始文件名.pdf' in content_disposition or 'filename*=UTF-8' in content_disposition


@pytest.mark.asyncio
async def test_get_storage_file_stream_without_filename(monkeypatch):
    """Test get_storage_file stream mode without filename parameter (extract from object_name)"""

    async def fake_get_stream(object_name, request):

        async def gen():
            yield b'chunk1'
        return (gen(), 'text/plain')
    monkeypatch.setattr(delivery, 'open_download', fake_get_stream)
    resp = await file_management_app.get_storage_file(object_name='attachments/user1/test.txt', download='stream', expires=60, filename=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.media_type == 'text/plain'
    content_disposition = resp.headers.get('content-disposition', '')
    assert 'test.txt' in content_disposition


@pytest.mark.asyncio
async def test_get_storage_file_stream_chinese_object_name_has_ascii_headers(monkeypatch):
    """Chinese object keys must be encoded before being placed in download headers."""
    chinese_object_name = 'knowledge_base/新员工入职培训手册.docx'

    async def fake_get_stream(object_name, request):
        assert object_name == chinese_object_name

        async def gen():
            yield b'docx-content'
        return (gen(), 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
    monkeypatch.setattr(delivery, 'open_download', fake_get_stream)
    resp = await file_management_app.get_storage_file(object_name=chinese_object_name, download='stream', expires=60, filename=None, authorization=MOCK_AUTH, http_request=make_download_request())
    content_disposition = resp.headers.get('content-disposition', '')
    etag = resp.headers.get('etag', '')
    assert "filename*=UTF-8''" in content_disposition
    assert '%E6%96%B0%E5%91%98%E5%B7%A5' in content_disposition
    assert '%E6%96%B0%E5%91%98%E5%B7%A5' in etag
    assert etag.isascii()


@pytest.mark.asyncio
async def test_get_storage_file_stream_error(monkeypatch):
    """Test get_storage_file stream mode error handling"""

    async def fake_get_stream(object_name, request):
        raise RuntimeError('Stream error')
    monkeypatch.setattr(delivery, 'open_download', fake_get_stream)
    with pytest.raises(Exception) as ei:
        await file_management_app.get_storage_file(object_name='attachments/user1/test.txt', download='stream', expires=60, filename='test.txt', authorization=MOCK_AUTH, http_request=make_download_request())
    assert 'Failed to get file information' in str(ei.value) or 'Failed to get file' in str(ei.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("download", ["stream", "base64"])
async def test_missing_storage_download_returns_404(monkeypatch, download):

    async def missing(object_name, request):
        raise file_management_app.NotFoundException('Storage object does not exist')
    read_method = "open_download" if download == "stream" else "read_download"
    monkeypatch.setattr(delivery, read_method, missing)
    with pytest.raises(HTTPException) as caught:
        await file_management_app.get_storage_file(object_name='attachments/user1/missing.txt', download=download, expires=60, filename=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert caught.value.status_code == 404


# --- Tests for download_datamate_file ---

@pytest.mark.asyncio
async def test_download_datamate_file_with_url(monkeypatch):
    """Test download_datamate_file with full URL"""
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.content = b"file content"
    mock_response.headers = {"Content-Type": "application/pdf", "Content-Disposition": 'attachment; filename="test.pdf"'}
    mock_response.raise_for_status = MagicMock()

    mock_client = MagicMock()
    mock_client.get = AsyncMock(return_value=mock_response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: mock_client)

    resp = await file_management_app.download_datamate_file(
        url="http://example.com/api/data-management/datasets/123/files/456/download",
        base_url=None,
        dataset_id=None,
        file_id=None,
        filename="test.pdf",
        authorization=None,
    )
    assert resp.media_type == "application/pdf"
    content_disposition = resp.headers.get("content-disposition", "")
    assert "test.pdf" in content_disposition


@pytest.mark.asyncio
async def test_download_datamate_file_with_parts(monkeypatch):
    """Test download_datamate_file with base_url, dataset_id, file_id"""
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.content = b"file content"
    mock_response.headers = {"Content-Type": "application/pdf"}
    mock_response.raise_for_status = MagicMock()

    mock_client = MagicMock()
    mock_client.get = AsyncMock(return_value=mock_response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: mock_client)

    resp = await file_management_app.download_datamate_file(
        url=None,
        base_url="http://example.com",
        dataset_id="123",
        file_id="456",
        filename=None,
        authorization=None,
    )
    assert resp.media_type == "application/pdf"


@pytest.mark.asyncio
async def test_download_datamate_file_404_error(monkeypatch):
    """Test download_datamate_file with 404 error"""
    mock_response = MagicMock()
    mock_response.status_code = 404
    mock_response.headers = {}
    mock_response.raise_for_status = MagicMock()

    mock_client = MagicMock()
    mock_client.get = AsyncMock(return_value=mock_response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: mock_client)

    with pytest.raises(Exception) as ei:
        await file_management_app.download_datamate_file(
            url="http://example.com/api/data-management/datasets/123/files/456/download",
            base_url=None,
            dataset_id=None,
            file_id=None,
            filename=None,
            authorization=None,
        )
    assert "File not found" in str(ei.value)


@pytest.mark.asyncio
async def test_download_datamate_file_http_error(monkeypatch):
    """Test download_datamate_file with HTTP error"""
    import httpx

    mock_client = MagicMock()
    mock_client.get = AsyncMock(side_effect=httpx.HTTPError("Network error"))
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: mock_client)

    with pytest.raises(Exception) as ei:
        await file_management_app.download_datamate_file(
            url="http://example.com/api/data-management/datasets/123/files/456/download",
            base_url=None,
            dataset_id=None,
            file_id=None,
            filename=None,
            authorization=None,
        )
    assert "Failed to download file from URL" in str(ei.value)


@pytest.mark.asyncio
async def test_download_datamate_file_missing_params():
    """Test download_datamate_file with missing parameters"""
    with pytest.raises(Exception) as ei:
        await file_management_app.download_datamate_file(
            url=None,
            base_url=None,
            dataset_id=None,
            file_id=None,
            filename=None,
            authorization=None,
        )
    assert "Either url or (base_url, dataset_id, file_id) must be provided" in str(ei.value)


@pytest.mark.asyncio
async def test_download_datamate_file_extract_filename_from_content_disposition(monkeypatch):
    """Test download_datamate_file extracting filename from Content-Disposition header"""
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.content = b"file content"
    mock_response.headers = {"Content-Type": "application/pdf", "Content-Disposition": 'attachment; filename="extracted.pdf"'}
    mock_response.raise_for_status = MagicMock()

    mock_client = MagicMock()
    mock_client.get = AsyncMock(return_value=mock_response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: mock_client)

    resp = await file_management_app.download_datamate_file(
        url="http://example.com/api/data-management/datasets/123/files/456/download",
        base_url=None,
        dataset_id=None,
        file_id=None,
        filename=None,
        authorization=None,
    )
    content_disposition = resp.headers.get("content-disposition", "")
    assert "extracted.pdf" in content_disposition


@pytest.mark.asyncio
async def test_download_datamate_file_extract_filename_from_url(monkeypatch):
    """Test download_datamate_file extracting filename from URL path"""
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.content = b"file content"
    mock_response.headers = {"Content-Type": "application/pdf"}
    mock_response.raise_for_status = MagicMock()

    mock_client = MagicMock()
    mock_client.get = AsyncMock(return_value=mock_response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: mock_client)

    resp = await file_management_app.download_datamate_file(
        url="http://example.com/api/data-management/datasets/123/files/456/download",
        base_url=None,
        dataset_id=None,
        file_id=None,
        filename=None,
        authorization=None,
    )
    content_disposition = resp.headers.get("content-disposition", "")
    assert "attachment" in content_disposition


@pytest.mark.asyncio
async def test_download_datamate_file_with_authorization(monkeypatch):
    """Test download_datamate_file with authorization header"""
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.content = b"file content"
    mock_response.headers = {"Content-Type": "application/pdf"}
    mock_response.raise_for_status = MagicMock()

    call_args_list = []
    async def fake_httpx_get(url, headers=None, follow_redirects=True):
        call_args_list.append((url, headers))
        return mock_response

    mock_client = MagicMock()
    mock_client.get = fake_httpx_get
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: mock_client)

    await file_management_app.download_datamate_file(
        url="http://example.com/api/data-management/datasets/123/files/456/download",
        base_url=None,
        dataset_id=None,
        file_id=None,
        filename=None,
        authorization="Bearer token123",
    )
    assert len(call_args_list) > 0
    assert call_args_list[0][1].get("Authorization") == "Bearer token123"


@pytest.mark.asyncio
async def test_download_datamate_file_unexpected_exception(monkeypatch):
    """Unexpected exceptions should surface with new 500 message."""

    def fail_normalize(_url: str):
        raise ValueError("boom")

    monkeypatch.setattr(
        file_management_app,
        "_normalize_datamate_download_url",
        fail_normalize,
    )

    with pytest.raises(Exception) as exc:
        await file_management_app.download_datamate_file(
            url="http://example.com/api/data-management/datasets/123/files/456/download",
            base_url=None,
            dataset_id=None,
            file_id=None,
            filename=None,
            authorization=None,
        )
    assert "Failed to download file: boom" in str(exc.value)


@pytest.mark.asyncio
async def test_download_datamate_file_internal_error(monkeypatch):
    """Test download_datamate_file with internal unexpected error."""
    mock_client = MagicMock()
    mock_client.get = AsyncMock(side_effect=RuntimeError("Unexpected error"))
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    monkeypatch.setattr("httpx.AsyncClient", lambda **kwargs: mock_client)

    with pytest.raises(Exception) as exc:
        await file_management_app.download_datamate_file(
            url="http://example.com/api/data-management/datasets/123/files/456/download",
            base_url=None,
            dataset_id=None,
            file_id=None,
            filename=None,
            authorization=None,
        )
    assert "Failed to download file" in str(exc.value)


# --- Tests for _normalize_datamate_download_url ---

def test_normalize_datamate_download_url_valid():
    """Test _normalize_datamate_download_url with valid URL"""
    url = "http://example.com/api/data-management/datasets/123/files/456/download"
    result = file_http._normalize_datamate_download_url(url)
    assert result == url


def test_normalize_datamate_download_url_adds_scheme():
    """URLs without scheme should default to http://"""
    url = "example.com/api/data-management/datasets/123/files/456/download"
    result = file_http._normalize_datamate_download_url(url)
    assert result.startswith("http://example.com")


def test_normalize_datamate_download_url_with_prefix():
    """Test _normalize_datamate_download_url with URL prefix"""
    url = "http://example.com/prefix/api/data-management/datasets/123/files/456/download"
    result = file_http._normalize_datamate_download_url(url)
    assert "/prefix/api/data-management/datasets/123/files/456/download" in result


def test_normalize_datamate_download_url_missing_data_management():
    """Test _normalize_datamate_download_url with missing data-management segment"""
    with pytest.raises(Exception) as ei:
        file_http._normalize_datamate_download_url("http://example.com/invalid/url")
    assert "missing 'data-management' segment" in str(ei.value)


def test_normalize_datamate_download_url_invalid_structure():
    """Test _normalize_datamate_download_url with invalid URL structure"""
    with pytest.raises(Exception) as ei:
        file_http._normalize_datamate_download_url("http://example.com/data-management/invalid")
    assert "unable to parse dataset_id or file_id" in str(ei.value)


# --- Tests for _build_datamate_url_from_parts ---

def test_build_datamate_url_from_parts_with_api():
    """Test _build_datamate_url_from_parts with base_url ending with /api"""
    result = file_http._build_datamate_url_from_parts(
        "http://example.com/api",
        "123",
        "456"
    )
    assert "/api/data-management/datasets/123/files/456/download" in result


def test_build_datamate_url_from_parts_without_scheme():
    """base_url without scheme should default to http://"""
    result = file_http._build_datamate_url_from_parts(
        "example.com",
        "123",
        "456"
    )
    assert result.startswith("http://example.com/api/")


def test_build_datamate_url_from_parts_without_api():
    """Test _build_datamate_url_from_parts with base_url without /api"""
    result = file_http._build_datamate_url_from_parts(
        "http://example.com",
        "123",
        "456"
    )
    assert "/api/data-management/datasets/123/files/456/download" in result


def test_build_datamate_url_from_parts_with_slash():
    """Test _build_datamate_url_from_parts with base_url ending with slash"""
    result = file_http._build_datamate_url_from_parts(
        "http://example.com/",
        "123",
        "456"
    )
    assert "/api/data-management/datasets/123/files/456/download" in result


def test_build_datamate_url_from_parts_appends_api_segment():
    """Ensure /api is appended when missing from base path"""
    result = file_http._build_datamate_url_from_parts(
        "http://example.com/service",
        "123",
        "456"
    )
    assert result.startswith("http://example.com/service/api/")


def test_build_datamate_url_from_parts_defaults_api_when_no_path():
    """Ensure empty base path defaults to /api"""
    result = file_http._build_datamate_url_from_parts(
        "http://example.com",
        "123",
        "456"
    )
    assert result.startswith("http://example.com/api/")


def test_build_datamate_url_from_parts_trailing_slash_branch(monkeypatch):
    """Force branch where rstrip result still ends with slash."""

    class DummyPath:
        def rstrip(self, chars=None):
            return "/prefix/"

    class DummyParseResult:
        scheme = "http"
        netloc = "example.com"
        path = DummyPath()

    def fake_urlparse(_url: str):
        return DummyParseResult()

    monkeypatch.setattr("management.api.file.http.urlparse", fake_urlparse)

    result = file_http._build_datamate_url_from_parts(
        "http://placeholder",
        "123",
        "456"
    )
    assert result.startswith("http://example.com/prefix/api/")


def test_build_datamate_url_from_parts_empty_base_url():
    """Test _build_datamate_url_from_parts with empty base_url"""
    with pytest.raises(Exception) as ei:
        file_http._build_datamate_url_from_parts("", "123", "456")
    assert "base_url is required" in str(ei.value)


# --- Tests for _ensure_http_scheme ---

def test_ensure_http_scheme_empty():
    """Test _ensure_http_scheme with empty URL raises error"""
    with pytest.raises(Exception) as ei:
        file_http._ensure_http_scheme("")
    assert "URL cannot be empty" in str(ei.value)


def test_ensure_http_scheme_invalid_scheme():
    """Test _ensure_http_scheme with invalid scheme raises error"""
    with pytest.raises(Exception) as ei:
        file_http._ensure_http_scheme("ftp://example.com/file")
    assert "http:// or https://" in str(ei.value)


def test_ensure_http_scheme_double_slash():
    """Test _ensure_http_scheme with // prefix"""
    result = file_http._ensure_http_scheme("//example.com/file")
    assert result.startswith("http://")


# --- Tests for preview_file endpoint ---

def _make_mock_stream(content: bytes = b'content'):
    return object_stream(content)


@pytest.mark.asyncio
async def test_preview_file_pdf_success(monkeypatch):
    """PDF file: 200 response with inline disposition, Accept-Ranges, ETag."""
    mock_stream = _make_mock_stream(b'PDF content')
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/test.pdf', 'application/pdf', 2048)))
    monkeypatch.setattr(file_management_app, 'open_preview', AsyncMock(return_value=mock_stream))
    resp = await file_management_app.preview_file(object_name='knowledge_base/test.pdf', filename='test.pdf', range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.media_type == 'application/pdf'
    assert resp.status_code == 200
    cd = resp.headers.get('content-disposition', '')
    assert 'inline' in cd
    assert 'test.pdf' in cd
    assert resp.headers.get('accept-ranges') == 'bytes'
    assert resp.headers.get('content-length') == '2048'
    assert resp.headers.get('cache-control') == 'private, no-store'
    assert 'knowledge_base/test.pdf' in resp.headers.get('etag', '')
    assert await consume_response(resp) == b'PDF content'
    mock_stream.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_preview_file_image_success(monkeypatch):
    """Image file: 200 response with correct content type."""
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/photo.png', 'image/png', 512)))
    monkeypatch.setattr(file_management_app, 'open_preview', AsyncMock(return_value=_make_mock_stream(b'PNG data')))
    resp = await file_management_app.preview_file(object_name='knowledge_base/photo.png', filename='photo.png', range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.media_type == 'image/png'
    assert 'inline' in resp.headers.get('content-disposition', '')


@pytest.mark.asyncio
async def test_preview_file_text_success(monkeypatch):
    """Text file: 200 response with correct content type."""
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/readme.txt', 'text/plain', 128)))
    monkeypatch.setattr(file_management_app, 'open_preview', AsyncMock(return_value=_make_mock_stream(b'Hello World')))
    resp = await file_management_app.preview_file(object_name='knowledge_base/readme.txt', filename='readme.txt', range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.media_type == 'text/plain'
    assert 'inline' in resp.headers.get('content-disposition', '')


@pytest.mark.asyncio
async def test_preview_file_without_filename_extracts_from_path(monkeypatch):
    """No filename parameter: extracts name from the last path segment."""
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/subfolder/document.pdf', 'application/pdf', 1024)))
    monkeypatch.setattr(file_management_app, 'open_preview', AsyncMock(return_value=_make_mock_stream()))
    resp = await file_management_app.preview_file(object_name='knowledge_base/subfolder/document.pdf', filename=None, range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert 'document.pdf' in resp.headers.get('content-disposition', '')


@pytest.mark.asyncio
async def test_preview_file_chinese_filename(monkeypatch):
    """Chinese filename: RFC 5987 UTF-8 encoded in Content-Disposition."""
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/test.pdf', 'application/pdf', 1024)))
    monkeypatch.setattr(file_management_app, 'open_preview', AsyncMock(return_value=_make_mock_stream()))
    resp = await file_management_app.preview_file(object_name='knowledge_base/test.pdf', filename='测试文档.pdf', range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    cd = resp.headers.get('content-disposition', '')
    assert 'inline' in cd
    assert 'filename*=UTF-8' in cd or '测试文档' in cd


@pytest.mark.asyncio
async def test_preview_file_chinese_object_name_has_ascii_etag(monkeypatch):
    """Chinese characters in an object key must not leak into ASGI response headers."""
    object_name = 'knowledge_base/新员工入职培训手册.docx'
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=(object_name, 'application/pdf', 1024)))
    monkeypatch.setattr(file_management_app, 'open_preview', AsyncMock(return_value=_make_mock_stream()))
    resp = await file_management_app.preview_file(object_name=object_name, filename='新员工入职培训手册.docx', range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    etag = resp.headers.get('etag', '')
    assert '新员工' not in etag
    assert '%E6%96%B0%E5%91%98%E5%B7%A5' in etag
    assert etag.isascii()


@pytest.mark.asyncio
async def test_preview_file_simple_object_name_without_slash(monkeypatch):
    """Object name without slash: uses it directly as display filename."""
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/simple.pdf', 'application/pdf', 256)))
    monkeypatch.setattr(file_management_app, 'open_preview', AsyncMock(return_value=_make_mock_stream()))
    resp = await file_management_app.preview_file(object_name='knowledge_base/simple.pdf', filename=None, range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert 'simple.pdf' in resp.headers.get('content-disposition', '')


@pytest.mark.asyncio
async def test_preview_file_office_converted_to_pdf(monkeypatch):
    """Office document: resolve returns PDF path; response is application/pdf."""
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/converted/report_abc.pdf', 'application/pdf', 8192)))
    monkeypatch.setattr(file_management_app, 'open_preview', AsyncMock(return_value=_make_mock_stream(b'Converted PDF')))
    resp = await file_management_app.preview_file(object_name='knowledge_base/report.docx', filename='report.docx', range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.media_type == 'application/pdf'
    assert 'inline' in resp.headers.get('content-disposition', '')


@pytest.mark.asyncio
async def test_preview_file_access_denied(monkeypatch):
    """Test preview_file access denied for other user's attachments."""

    def fake_check_access(object_name, user_id, caller_tenant_id=None, required_permission='READ'):
        if object_name.startswith('attachments/'):
            expected_prefix = f'attachments/{user_id}'
            return object_name.startswith(expected_prefix)
        return object_name.startswith('knowledge_base/')
    monkeypatch.setattr("management.services.file.access.check_file_access", fake_check_access)
    with pytest.raises(Exception) as ei:
        await file_management_app.preview_file(object_name='attachments/other_user/file.pdf', filename=None, range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert 'permission' in str(ei.value).lower() or 'forbidden' in str(ei.value).lower()


@pytest.mark.asyncio
async def test_preview_file_allows_knowledge_base(monkeypatch):
    """Test preview_file allows knowledge_base files."""
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/shared.pdf', 'application/pdf', 1024)))
    monkeypatch.setattr(file_management_app, 'open_preview', AsyncMock(return_value=_make_mock_stream()))
    resp = await file_management_app.preview_file(object_name='knowledge_base/shared.pdf', filename=None, range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.status_code == 200
    assert resp.media_type == 'application/pdf'


# --- Range request tests ---

@pytest.mark.asyncio
async def test_preview_file_range_request_returns_206(monkeypatch):
    """Valid Range header: 206 with Content-Range and correct Content-Length."""
    mock_stream = _make_mock_stream(b'partial chunk')
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/test.pdf', 'application/pdf', 10000)))
    monkeypatch.setattr(file_management_app, 'open_preview', AsyncMock(return_value=mock_stream))
    resp = await file_management_app.preview_file(object_name='knowledge_base/test.pdf', filename=None, range_header='bytes=0-4095', authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.status_code == 206
    assert resp.headers.get('content-range') == 'bytes 0-4095/10000'
    assert resp.headers.get('content-length') == '4096'
    assert resp.headers.get('accept-ranges') == 'bytes'
    assert await consume_response(resp) == b'partial chunk'
    mock_stream.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_preview_file_range_suffix_form(monkeypatch):
    """Suffix range (bytes=-N): 206 with correct Content-Range."""
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/test.pdf', 'application/pdf', 10000)))
    monkeypatch.setattr(file_management_app, 'open_preview', AsyncMock(return_value=_make_mock_stream(b'tail chunk')))
    resp = await file_management_app.preview_file(object_name='knowledge_base/test.pdf', filename=None, range_header='bytes=-500', authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.status_code == 206
    assert resp.headers.get('content-range') == 'bytes 9500-9999/10000'
    assert resp.headers.get('content-length') == '500'


@pytest.mark.asyncio
async def test_preview_file_range_open_ended(monkeypatch):
    """Open-ended range (bytes=N-): 206 reaching end of file."""
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/test.pdf', 'application/pdf', 1000)))
    monkeypatch.setattr(file_management_app, 'open_preview', AsyncMock(return_value=_make_mock_stream(b'tail')))
    resp = await file_management_app.preview_file(object_name='knowledge_base/test.pdf', filename=None, range_header='bytes=500-', authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.status_code == 206
    assert resp.headers.get('content-range') == 'bytes 500-999/1000'
    assert resp.headers.get('content-length') == '500'


@pytest.mark.asyncio
async def test_preview_file_empty_file_returns_200_without_stream(monkeypatch):
    """Empty file: return 200 with zero content length and no stream fetch."""
    mock_get_stream = MagicMock()
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/empty.txt', 'text/plain', 0)))
    monkeypatch.setattr(file_management_app, 'open_preview', mock_get_stream)
    resp = await file_management_app.preview_file(object_name='knowledge_base/empty.txt', filename='empty.txt', range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.status_code == 200
    assert resp.media_type == 'text/plain'
    assert resp.headers.get('content-length') == '0'
    mock_get_stream.assert_not_called()


@pytest.mark.asyncio
async def test_preview_file_empty_file_ignores_range_and_returns_200(monkeypatch):
    """Empty file with Range header: still return 200 empty response."""
    mock_get_stream = MagicMock()
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/empty.txt', 'text/plain', 0)))
    monkeypatch.setattr(file_management_app, 'open_preview', mock_get_stream)
    resp = await file_management_app.preview_file(object_name='knowledge_base/empty.txt', filename='empty.txt', range_header='bytes=0-10', authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.status_code == 200
    assert resp.headers.get('content-length') == '0'
    mock_get_stream.assert_not_called()


@pytest.mark.asyncio
async def test_preview_file_invalid_range_returns_416(monkeypatch):
    """Out-of-bounds Range: 416 with Content-Range: bytes */total."""
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/test.pdf', 'application/pdf', 10000)))
    resp = await file_management_app.preview_file(object_name='knowledge_base/test.pdf', filename=None, range_header='bytes=20000-30000', authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.status_code == 416
    assert 'bytes */10000' in resp.headers.get('content-range', '')


@pytest.mark.asyncio
async def test_preview_file_malformed_range_returns_416(monkeypatch):
    """Malformed Range header: 416."""
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/test.pdf', 'application/pdf', 1000)))
    resp = await file_management_app.preview_file(object_name='knowledge_base/test.pdf', filename=None, range_header='invalid-range', authorization=MOCK_AUTH, http_request=make_download_request())
    assert resp.status_code == 416


# --- Exception mapping tests ---

@pytest.mark.asyncio
async def test_preview_file_too_large_error(monkeypatch):
    """FileTooLargeException from resolve_preview_file -> HTTP 413."""
    _FileTooLargeException = sys.modules['contracts.errors.exceptions'].FileTooLargeException

    async def fake_resolve(object_name):
        raise _FileTooLargeException('File size 110 MB exceeds the 100 MB preview limit')
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', fake_resolve)
    with pytest.raises(Exception) as ei:
        await file_management_app.preview_file(object_name='knowledge_base/huge.pdf', filename=None, range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert '100 MB' in str(ei.value)


@pytest.mark.asyncio
async def test_preview_file_not_found_from_resolve(monkeypatch):
    """NotFoundException from resolve_preview_file -> HTTP 404."""
    _NotFoundException = sys.modules['contracts.errors.exceptions'].NotFoundException

    async def fake_resolve(object_name):
        raise _NotFoundException('The specified key does not exist')
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', fake_resolve)
    with pytest.raises(Exception) as ei:
        await file_management_app.preview_file(object_name='knowledge_base/missing/file.pdf', filename=None, range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert 'File not found' in str(ei.value)


@pytest.mark.asyncio
async def test_preview_file_not_found_from_stream(monkeypatch):
    """NotFoundException from open_preview -> HTTP 404."""
    not_found_exception = sys.modules['contracts.errors.exceptions'].NotFoundException
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/test.pdf', 'application/pdf', 1024)))

    def fake_stream(actual_name, start=None, end=None):
        raise not_found_exception('File not found during streaming')
    monkeypatch.setattr(file_management_app, 'open_preview', fake_stream)
    with pytest.raises(Exception) as ei:
        await file_management_app.preview_file(object_name='knowledge_base/test.pdf', filename=None, range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert 'File not found' in str(ei.value)


@pytest.mark.asyncio
async def test_preview_file_unexpected_error_from_stream(monkeypatch):
    """Unexpected exception from open_preview should map to HTTP 500."""
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', AsyncMock(return_value=('knowledge_base/test.pdf', 'application/pdf', 1024)))

    def fake_stream(actual_name, start=None, end=None):
        raise RuntimeError('stream broken')
    monkeypatch.setattr(file_management_app, 'open_preview', fake_stream)
    with pytest.raises(Exception) as ei:
        await file_management_app.preview_file(object_name='knowledge_base/test.pdf', filename=None, range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert 'Failed to preview file' in str(ei.value)


@pytest.mark.asyncio
async def test_preview_file_unsupported_format_error(monkeypatch):
    """UnsupportedFileTypeException from resolve_preview_file -> HTTP 400."""
    _UnsupportedFileTypeException = sys.modules['contracts.errors.exceptions'].UnsupportedFileTypeException

    async def fake_resolve(object_name):
        raise _UnsupportedFileTypeException('Unsupported file format for preview')
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', fake_resolve)
    with pytest.raises(Exception) as ei:
        await file_management_app.preview_file(object_name='knowledge_base/archive.zip', filename=None, range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert 'not supported for preview' in str(ei.value)


@pytest.mark.asyncio
async def test_preview_file_internal_error(monkeypatch):
    """Unexpected exception from resolve_preview_file -> HTTP 500."""

    async def fake_resolve(object_name):
        raise Exception('Internal server error')
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', fake_resolve)
    with pytest.raises(Exception) as ei:
        await file_management_app.preview_file(object_name='knowledge_base/test.pdf', filename=None, range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert 'Failed to preview file' in str(ei.value)


@pytest.mark.asyncio
async def test_preview_file_maps_unauthorized_error(monkeypatch):

    def unauthorized(_authorization):
        raise file_management_app.UnauthorizedError('token expired')
    monkeypatch.setattr(file_management_app, 'get_current_user_id', unauthorized)
    with pytest.raises(HTTPException) as raised:
        await file_management_app.preview_file(object_name='knowledge_base/a.txt', filename=None, range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert raised.value.status_code == 401
    assert raised.value.detail == 'token expired'


@pytest.mark.asyncio
async def test_preview_file_office_conversion_error(monkeypatch):
    """OfficeConversionException (subclass of Exception) -> HTTP 500."""
    _OfficeConversionException = sys.modules['contracts.errors.exceptions'].OfficeConversionException

    async def fake_resolve(object_name):
        raise _OfficeConversionException('LibreOffice conversion failed')
    monkeypatch.setattr(file_management_app, 'resolve_preview_file', fake_resolve)
    with pytest.raises(Exception) as ei:
        await file_management_app.preview_file(object_name='knowledge_base/report.docx', filename=None, range_header=None, authorization=MOCK_AUTH, http_request=make_download_request())
    assert 'Failed to preview file' in str(ei.value)


# --- _parse_range_header unit tests ---

class TestParseRangeHeader:
    """Unit tests for the _parse_range_header helper."""

    def test_full_range(self):
        """bytes=start-end returns (start, end)."""
        assert file_http._parse_range_header("bytes=0-1023", 10000) == (0, 1023)

    def test_open_ended_range(self):
        """bytes=N- returns (N, total_size-1)."""
        assert file_http._parse_range_header("bytes=500-", 1000) == (500, 999)

    def test_suffix_range(self):
        """bytes=-N returns last N bytes."""
        assert file_http._parse_range_header("bytes=-100", 1000) == (900, 999)

    def test_suffix_range_larger_than_file(self):
        """bytes=-N where N > total_size: clamps start to 0."""
        assert file_http._parse_range_header("bytes=-5000", 1000) == (0, 999)

    def test_single_byte(self):
        """Single byte range."""
        assert file_http._parse_range_header("bytes=0-0", 1000) == (0, 0)

    def test_last_byte(self):
        """Last byte of file."""
        assert file_http._parse_range_header("bytes=999-999", 1000) == (999, 999)

    def test_invalid_unit_returns_none(self):
        """Non-bytes unit is rejected."""
        assert file_http._parse_range_header("items=0-10", 1000) is None

    def test_start_beyond_file_size_returns_none(self):
        """Start >= total_size is not satisfiable."""
        assert file_http._parse_range_header("bytes=1000-1099", 1000) is None

    def test_end_beyond_file_size_is_clamped(self):
        """End >= total_size is clamped to total_size-1 per RFC 7233 §2.1."""
        assert file_http._parse_range_header("bytes=0-1000", 1000) == (0, 999)

    def test_inverted_range_returns_none(self):
        """end < start is invalid."""
        assert file_http._parse_range_header("bytes=500-100", 1000) is None

    def test_empty_spec_returns_none(self):
        """bytes= with no range spec."""
        assert file_http._parse_range_header("bytes=-", 1000) is None

    def test_non_numeric_returns_none(self):
        """Non-numeric values are rejected."""
        assert file_http._parse_range_header("bytes=abc-def", 1000) is None

    def test_missing_dash_returns_none(self):
        """bytes=N without '-' is malformed and rejected."""
        assert file_http._parse_range_header("bytes=100", 1000) is None

    def test_zero_size_file_returns_none(self):
        """Empty files do not support satisfiable ranges."""
        assert file_http._parse_range_header("bytes=0-10", 0) is None

    def test_negative_start_returns_none(self):
        """Negative start values are invalid."""
        assert file_http._parse_range_header("bytes=-10-20", 1000) is None


# ============================================================================
# Security audit entries
# ============================================================================

class TestFileAuditEntries:
    """Security audit entries emitted by file upload endpoints."""

    def test_kb_upload_emits_audit_entry(self, monkeypatch, caplog):
        """Successful KB source upload records names/count/index, not content."""
        import logging

        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        mock_upload_impl = AsyncMock(return_value=([], ["/abs/path1"], ["a.txt"]))
        monkeypatch.setattr(file_management_app, "upload_files_impl", mock_upload_impl)

        app = FastAPI()
        app.include_router(file_management_app.file_management_config_router)
        client = TestClient(app)

        with caplog.at_level(logging.INFO, logger="audit.security"):
            response = client.post(
                "/file/upload",
                data={
                    "destination": "minio",
                    "folder": "knowledge_base",
                    "index_name": "test_index",
                },
                files=[("file", ("a.txt", b"secret file body", "text/plain"))],
                headers={"Authorization": MOCK_AUTH},
            )

        assert response.status_code == 200
        messages = [record.getMessage() for record in caplog.records
                    if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=file_upload" in messages[0]
        assert "result=success" in messages[0]
        assert "user_id=user1" in messages[0]
        assert '"index_name":"test_index"' in messages[0]
        assert '"files_count":1' in messages[0]
        assert '"filenames":["a.txt"]' in messages[0]
        assert "secret file body" not in messages[0]

    def test_storage_upload_emits_audit_entry(self, monkeypatch, caplog):
        """Successful chat-attachment upload records folder and filenames."""
        import logging

        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        app = FastAPI()
        app.include_router(file_storage.router)
        client = TestClient(app)

        with caplog.at_level(logging.INFO, logger="audit.security"):
            response = client.post(
                "/file/storage",
                files=[("files", ("note.txt", b"secret attachment body", "text/plain"))],
                headers={"Authorization": MOCK_AUTH},
            )

        assert response.status_code == 200
        messages = [record.getMessage() for record in caplog.records
                    if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=file_storage_upload" in messages[0]
        assert "user_id=user1" in messages[0]
        assert '"files_count":1' in messages[0]
        assert '"filenames":["note.txt"]' in messages[0]
        assert "secret attachment body" not in messages[0]


def make_download_request():
    async def receive():
        await asyncio.Event().wait()
    return types.SimpleNamespace(receive=receive)


@pytest.mark.asyncio
async def test_denied_knowledge_reads_never_open_or_sign(mocker):
    from fastapi import HTTPException

    key = "knowledge_base/station.txt"
    mocker.patch("management.services.file.access.run_blocking", new_callable=AsyncMock, return_value={})
    calls = [mocker.patch.object(file_management_app, name) for name in (
        "resolve_preview_file", "open_preview", "get_file_url_impl", "issue_download_url",
    )]
    calls.extend(mocker.patch.object(delivery, name) for name in (
        "get_file_url_impl", "open_download", "read_download",
    ))
    args = dict(http_request=make_download_request(), object_name=key, authorization=MOCK_AUTH)
    with pytest.raises(HTTPException) as denied:
        await file_management_app.preview_file(**args)
    assert denied.value.status_code == 403
    for mode in ("ignore", "redirect", "stream", "base64"):
        with pytest.raises(HTTPException) as denied:
            await file_management_app.get_storage_file(download=mode, **args)
        assert denied.value.status_code == 403
    batch = await file_management_app.get_storage_file_batch_urls(
        request_data={"object_names": [key]}, authorization=MOCK_AUTH,
    )
    assert batch["failed_count"] == 1 and "url" not in batch["results"][0]
    mocker.patch.object(file_management_app, "list_files_impl", return_value=[{"key": key}])
    listing = await file_management_app.get_storage_files(authorization=MOCK_AUTH)
    assert listing == {"total": 0, "files": []}
    for call in calls:
        call.assert_not_called()
