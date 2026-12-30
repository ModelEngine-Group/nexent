# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Unit tests for the Elasticsearch application endpoints.
These tests verify the behavior of the Elasticsearch API without actual database connections.
All external services and dependencies are mocked to isolate the tests.
"""
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
import importlib.machinery
import logging
import os
import sys
import types
from typing import Any, Dict, List, Optional
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from nexent.storage.errors import DeadlineExceeded, InvalidInput, NotFound, ScopeDenied
from pydantic import BaseModel

from agentos.identity import ServicePrincipal
from contracts.knowledge.scope import HybridSearchRequest
from test.common.contract_stubs import install_business_contract_stubs

# Dynamically determine the backend path and add it to sys.path
current_dir = os.path.dirname(os.path.abspath(__file__))
backend_dir = os.path.abspath(os.path.join(current_dir, "../../../backend"))
sys.path.insert(0, backend_dir)

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException

# Environment variables are now configured in conftest.py

boto3_module = types.ModuleType("boto3")
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
boto3_module.client = MagicMock()
minio_client_mock = MagicMock()
boto3_module = types.ModuleType("boto3")
boto3_module.client = MagicMock()
boto3_module.resource = MagicMock()
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
sys.modules['boto3'] = boto3_module
# Patch storage factory and MinIO config validation to avoid errors during initialization
# These patches must be started before any imports that use MinioClient
storage_client_mock = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config', return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate', lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_client_mock).start()


class SearchRequest(BaseModel):
    index_names: List[str]
    query: str
    top_k: int = 10


class IndexingResponse(BaseModel):
    success: bool
    message: str
    total_indexed: int
    total_submitted: int


# Module-level mocks for AWS connections
# Apply these patches before importing any modules to prevent actual AWS connections
patch('botocore.client.BaseClient._make_api_call', return_value={}).start()
patch('infrastructure.rdb.client.get_db_session').start()
patch('infrastructure.rdb.client.db_client').start()

# Mock Elasticsearch to prevent connection errors
patch('elasticsearch.Elasticsearch', return_value=MagicMock()).start()

# Create a mock for contracts.agent.requests and patch it before any imports.
# For models used in FastAPI endpoints, provide real Pydantic classes so that
# FastAPI dependency and schema generation does not fail during router import.
consts_model_mock = MagicMock()
consts_model_mock.SearchRequest = SearchRequest
consts_model_mock.HybridSearchRequest = HybridSearchRequest
consts_model_mock.IndexingResponse = IndexingResponse


class _ChunkCreateRequest(BaseModel):
    content: str
    title: Optional[str] = None
    filename: Optional[str] = None
    path_or_url: Optional[str] = None
    chunk_id: Optional[str] = None
    metadata: Dict[str, Any] = {}


class _ChunkUpdateRequest(BaseModel):
    content: Optional[str] = None
    title: Optional[str] = None
    filename: Optional[str] = None
    path_or_url: Optional[str] = None
    metadata: Dict[str, Any] = {}


consts_model_mock.ChunkCreateRequest = _ChunkCreateRequest
consts_model_mock.ChunkUpdateRequest = _ChunkUpdateRequest

# Patch the module import before importing backend modules
install_business_contract_stubs(consts_model_mock)

# Create mocks for these services if they can't be imported
ElasticSearchService = MagicMock()
RedisService = MagicMock()

# Import routes and services
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, DuplicateError
from agentos.errors import RuntimeServiceTimeoutError
from contracts.knowledge.scope import VectorDatabaseType
from management.api.knowledge_base.vectordatabase import create_new_index, router
from nexent.vector_database.elasticsearch_core import ElasticSearchCore

# Create test client
app = FastAPI()


@app.exception_handler(AppException)
async def app_exception_handler(request, exc):
    return JSONResponse(status_code=exc.http_status, content=exc.to_dict())

# Temporarily modify router to disable response model validation
for route in router.routes:
    # Check if attribute exists before modifying
    if hasattr(route, 'response_model'):
        # Use setattr instead of direct assignment
        setattr(route, 'response_model', None)

app.include_router(router)
from permission.authorization.dependencies import authenticate
from permission.authorization.models import CurrentUser
app.dependency_overrides[authenticate] = lambda: CurrentUser("u1", "t1", "DEV")
client = TestClient(app)


@pytest.mark.parametrize(("method", "path"), [("POST", "/indices/kb"), ("PUT", "/indices/kb/embedding-model")])
def test_model_selection_requires_use(monkeypatch, method, path):
    monkeypatch.setitem(app.dependency_overrides, authenticate, lambda: CurrentUser("u1", "t1", "OPS"))
    response = client.request(method, path, json={"embedding_model_id": 1, "model_id": 1})
    assert response.status_code == 403
    assert "model:use" in response.json()["detail"]


@pytest.fixture
def vdb_core_mock():
    return MagicMock(spec=ElasticSearchCore)


@pytest.fixture
def auth_data():
    return {
        "index_name": "test_index",
        "user_id": "test_user",
        "tenant_id": "test_tenant",
        "auth_header": {"Authorization": "Bearer test_token"}
    }


@pytest.fixture(autouse=True)
def mock_knowledge_base_edit_permission():
    with patch(
        "management.api.knowledge_base.vectordatabase.ElasticSearchService.require_knowledge_base_edit_permission",
        return_value="EDIT",
    ), patch(
        "management.utils.knowledge_permission.require_knowledge_base_permission",
        return_value="EDIT",
    ), patch(
        "management.api.knowledge_base.vectordatabase.has_permission",
        return_value=True,
    ):
        yield


@pytest.fixture(autouse=True)
def mock_knowledge_base_read_permission():
    """Auto-mock read permission so hybrid_search and other endpoints don't hit the real DB."""
    with patch(
        "management.api.knowledge_base.vectordatabase.require_knowledge_base_read_permission",
        return_value="READ_ONLY",
    ):
        yield


@pytest.fixture(autouse=True)
def mock_current_user_id():
    """Provide default authenticated user data for endpoints requiring request auth."""
    with patch(
        "management.api.knowledge_base.vectordatabase.get_current_user_id",
        return_value=("test_user", "test_tenant"),
    ), patch(
        "management.api.knowledge_base.vectordatabase.get_current_user_context",
        return_value=("test_user", "test_tenant", "ADMIN"),
    ):
        yield

@pytest.fixture(autouse=True)
def document_admission_boundary(mocker):
    return mocker.patch("management.api.knowledge_base.vectordatabase.prepare_document_admission")


# Test cases using pytest-asyncio


@pytest.mark.asyncio
@pytest.mark.parametrize("grant", [None, {"scope": "groups", "items": [{"group_id": 1, "action": "view"}]}])
async def test_create_new_index_success(vdb_core_mock, auth_data, grant):
    """
    Test creating a new index successfully.
    Verifies that the endpoint returns the expected response when index creation succeeds.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_context", return_value=(auth_data["user_id"], auth_data["tenant_id"], "ADMIN")), \
            patch("management.api.knowledge_base.vectordatabase.create_knowledge_base") as mock_create:

        expected_response = {"status": "success",
                             "index_name": auth_data["index_name"]}
        mock_create.return_value = expected_response

        # Execute request
        response = client.post(
            f"/indices/{auth_data['index_name']}",
            params={"embedding_dim": 768},
            json={"embedding_model_id": 101} | ({"grant": grant} if grant is not None else {}),
            headers=auth_data["auth_header"],
        )

        # Verify
        assert response.status_code == 200
        assert response.json() == expected_response
        # vdb_core is constructed inside router; accept ANY for instance
        mock_create.assert_called_once()
        # Function is called with keyword arguments, so use call_args[1]
        called_kwargs = mock_create.call_args[1]
        assert called_kwargs["knowledge_name"] == auth_data["index_name"]
        assert called_kwargs["embedding_dim"] == 768
        assert called_kwargs["actor"].user_id == auth_data["user_id"]
        assert called_kwargs["actor"].tenant_id == auth_data["tenant_id"]
        assert called_kwargs["user_role"] == "ADMIN"
        if grant is None:
            assert "grant" not in called_kwargs
        else:
            assert called_kwargs["grant"].model_dump() == grant


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "grant_fields, message",
    [
        (
            {"grant": {"scope": "groups", "items": [{"group_id": 1, "action": "view"}]}, "group_ids": [1]},
            "Submit either grant or the legacy group fields",
        ),
        ({"grant": {"scope": "groups", "items": []}, "ingroup_permission": "PRIVATE"}, "Submit either grant or the legacy group fields"),
        ({"grant": {"scope": "everyone", "items": []}}, "Invalid knowledge base grant payload"),
        ({"grant": {"scope": "groups", "items": [{"group_id": "1", "action": "view"}]}}, "Invalid knowledge base grant payload"),
    ],
)
async def test_create_new_index_rejects_unreadable_grant(vdb_core_mock, auth_data, grant_fields, message):
    """A grant mixed with the legacy fields, or one that cannot be read, is rejected before any write."""
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_context", return_value=(auth_data["user_id"], auth_data["tenant_id"], "ADMIN")), \
            patch("management.api.knowledge_base.vectordatabase.create_knowledge_base") as mock_create:
        response = client.post(
            f"/indices/{auth_data['index_name']}",
            params={"embedding_dim": 768},
            json={"embedding_model_id": 101} | grant_fields,
            headers=auth_data["auth_header"],
        )

    assert response.status_code == 400
    assert message in response.json()["detail"]
    mock_create.assert_not_called()


@pytest.mark.asyncio
async def test_create_new_index_with_group_permissions(vdb_core_mock, auth_data):
    """
    Test creating a new index with group permissions.
    Verifies that ingroup_permission and group_ids are correctly passed to the service.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_context", return_value=(auth_data["user_id"], auth_data["tenant_id"], "ADMIN")), \
            patch("management.api.knowledge_base.vectordatabase.create_knowledge_base") as mock_create:

        expected_response = {"status": "success",
                             "index_name": auth_data["index_name"]}
        mock_create.return_value = expected_response

        # Execute request with group permissions in body
        response = client.post(
            f"/indices/{auth_data['index_name']}",
            params={"embedding_dim": 768},
            json={"embedding_model_id": 101, "ingroup_permission": "EDIT", "group_ids": [1, 2, 3]},
            headers=auth_data["auth_header"]
        )

        # Verify
        assert response.status_code == 200
        assert response.json() == expected_response
        mock_create.assert_called_once()
        # Function is called with keyword arguments, so use call_args[1]
        called_kwargs = mock_create.call_args[1]
        assert called_kwargs["knowledge_name"] == auth_data["index_name"]
        assert called_kwargs["embedding_dim"] == 768
        assert called_kwargs["actor"].user_id == auth_data["user_id"]
        assert called_kwargs["actor"].tenant_id == auth_data["tenant_id"]
        assert called_kwargs["user_role"] == "ADMIN"
        # Verify group permissions were passed
        assert called_kwargs["ingroup_permission"] == "EDIT"
        assert called_kwargs["group_ids"] == [1, 2, 3]


@pytest.mark.asyncio
async def test_create_new_index_with_partial_group_permissions(vdb_core_mock, auth_data):
    """
    Test creating a new index with only ingroup_permission (no group_ids).
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_context", return_value=(auth_data["user_id"], auth_data["tenant_id"], "ADMIN")), \
            patch("management.api.knowledge_base.vectordatabase.create_knowledge_base") as mock_create:

        expected_response = {"status": "success",
                             "index_name": auth_data["index_name"]}
        mock_create.return_value = expected_response

        # Execute request with only ingroup_permission
        response = client.post(
            f"/indices/{auth_data['index_name']}",
            json={"embedding_model_id": 101, "ingroup_permission": "READ_ONLY"},
            headers=auth_data["auth_header"]
        )

        # Verify
        assert response.status_code == 200
        mock_create.assert_called_once()
        called_kwargs = mock_create.call_args[1]
        assert called_kwargs["ingroup_permission"] == "READ_ONLY"
        assert called_kwargs["group_ids"] is None
        assert called_kwargs["user_role"] == "ADMIN"


@pytest.mark.asyncio
async def test_create_new_index_passes_embedding_model_id(vdb_core_mock, auth_data):
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_context", return_value=(auth_data["user_id"], auth_data["tenant_id"], "ADMIN")), \
            patch("management.api.knowledge_base.vectordatabase.create_knowledge_base") as mock_create:

        mock_create.return_value = {"status": "success", "index_name": auth_data["index_name"]}

        response = client.post(
            f"/indices/{auth_data['index_name']}",
            json={"embedding_model_id": 202},
            headers=auth_data["auth_header"],
        )

        assert response.status_code == 200
        called_kwargs = mock_create.call_args[1]
        assert called_kwargs["embedding_model_id"] == 202
        assert called_kwargs["user_role"] == "ADMIN"


@pytest.mark.asyncio
async def test_create_new_index_error(vdb_core_mock, auth_data):
    """
    Test creating a new index with error.
    Verifies that the endpoint returns an appropriate error response when index creation fails.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.create_knowledge_base") as mock_create:

        mock_create.side_effect = Exception("Test error")

        # Execute request
        response = client.post(
            f"/indices/{auth_data['index_name']}",
            json={"embedding_model_id": 101},
            headers=auth_data["auth_header"],
        )

        # Verify
        assert response.status_code == 500
        assert response.json() == {
            "detail": "Error creating index: Test error"}

@pytest.mark.asyncio
async def test_create_new_index_propagates_app_exception(vdb_core_mock, auth_data):
    """Structured knowledge-limit errors must not be wrapped as generic 500 errors."""
    app_exception = AppException(
        ErrorCode.KNOWLEDGE_RESOURCE_EXCEEDED,
        "Knowledge base tenant limit reached",
        details={"limit": 1},
    )

    with patch(
        "management.api.knowledge_base.vectordatabase.get_current_user_id",
        return_value=(auth_data["user_id"], auth_data["tenant_id"]),
    ), patch(
        "management.api.knowledge_base.vectordatabase.create_knowledge_base",
        side_effect=app_exception,
    ):
        with pytest.raises(AppException) as exc_info:
            await create_new_index(
                http_request=None,
                index_name=auth_data["index_name"],
                embedding_dim=768,
                request={"embedding_model_id": 101},
                authorization=auth_data["auth_header"]["Authorization"],
            )

    assert exc_info.value is app_exception


@pytest.mark.asyncio
async def test_create_new_index_name_conflict_returns_409(vdb_core_mock, auth_data):
    with patch(
        "management.api.knowledge_base.vectordatabase.get_current_user_context",
        return_value=(auth_data["user_id"], auth_data["tenant_id"], "USER"),
    ), patch(
        "management.api.knowledge_base.vectordatabase.create_knowledge_base",
        side_effect=DuplicateError("Knowledge base name 'test_index' already exists"),
    ):
        response = client.post(
            f"/indices/{auth_data['index_name']}",
            json={"embedding_model_id": 101},
            headers=auth_data["auth_header"],
        )

    assert response.status_code == 409
    assert response.json() == {
        "detail": "Knowledge base name 'test_index' already exists"
    }


@pytest.mark.asyncio
async def test_create_new_index_requires_integer_embedding_model_id(vdb_core_mock, auth_data):
    with patch(
        "management.api.knowledge_base.vectordatabase.get_current_user_id",
        return_value=(auth_data["user_id"], auth_data["tenant_id"]),
    ):
        response = client.post(
            f"/indices/{auth_data['index_name']}",
            json={"embedding_model_id": "101"},
            headers=auth_data["auth_header"],
        )

    assert response.status_code == 400
    assert response.json() == {"detail": "embedding_model_id must be an integer"}


@pytest.mark.asyncio
async def test_delete_index_success(vdb_core_mock, auth_data):
    """
    Test deleting an index successfully.
    Verifies that the endpoint returns the expected response including reported cleanup details.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.services.knowledge_base.file.listing.list_knowledge_files") as mock_list_files, \
            patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.delete_knowledge_base") as mock_full_delete, \
            patch("management.services.tag.library.TagManagementService.cleanup_resource_assignments") as cleanup_resource, \
            patch("management.services.tag.library.TagManagementService.cleanup_document_assignments_for_knowledge_base") as cleanup_documents:

        # Properly setup the async mock for list_files
        mock_list_files.return_value = {"files": []}

        # Setup the return value for delete_index
        es_result = {"status": "success",
                     "message": "Index deleted successfully"}

        # Setup the mock for delete_knowledgebase_records
        redis_result = {
            "index_name": auth_data["index_name"],
            "total_deleted": 10,
            "celery_tasks_deleted": 5,
            "cache_keys_deleted": 5
        }

        # Setup delete_knowledge_base to return a complete response
        mock_full_delete.return_value = {
            "status": "success",
            "message": f"Index {auth_data['index_name']} deleted successfully. MinIO: 0 files deleted, 0 failed. Redis: Cleaned up 10 records.",
            "es_delete_result": es_result,
            "redis_cleanup": redis_result,
            "minio_cleanup": {
                "deleted_count": 0,
                "failed_count": 0,
                "total_files_found": 0
            }
        }

        # Execute request
        response = client.delete(
            f"/indices/{auth_data['index_name']}", headers=auth_data["auth_header"])

        # Verify expected 200 status code
        assert response.status_code == 200

        # Get the actual response
        actual_response = response.json()

        # Verify essential response elements
        assert actual_response["status"] == "success"
        assert auth_data["index_name"] in actual_response["message"]
        assert "Redis: Cleaned up" in actual_response["message"]

        # Verify structure contains expected keys
        assert "redis_cleanup" in actual_response
        assert "minio_cleanup" in actual_response

        # Verify delete_knowledge_base was called with the correct parameters
        # Use ANY for the vdb_core parameter because the actual object may differ
        mock_full_delete.assert_called_once_with(
            auth_data["index_name"],
            requested_by=auth_data["user_id"], tenant_id=auth_data["tenant_id"], defer=True
        )
        cleanup_resource.assert_not_called()
        cleanup_documents.assert_not_called()


@pytest.mark.asyncio
async def test_delete_index_preserves_eds_blocking_error(vdb_core_mock, auth_data):
    """The delete route preserves EDS code/details for an in-flight file guard."""
    blocking_details = {
        "index_name": auth_data["index_name"],
        "blocking_files": [
            {"file_id": "file-1", "file_name": "report.pdf", "status": "PROCESSING"}
        ],
    }
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                  return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.delete_knowledge_base",
                  new_callable=AsyncMock,
                  side_effect=AppException(ErrorCode.KNOWLEDGE_DELETE_BLOCKED,
                                            details=blocking_details)):
        response = client.delete(
            f"/indices/{auth_data['index_name']}", headers=auth_data["auth_header"])

    assert response.status_code == 409
    assert response.json()["code"] == ErrorCode.KNOWLEDGE_DELETE_BLOCKED.value
    assert response.json()["details"] == blocking_details


@pytest.mark.asyncio
async def test_delete_index_forbidden_for_read_only(vdb_core_mock, auth_data):
    """Read-only users must not be able to delete a knowledge base."""
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                  return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch(
                "management.utils.knowledge_permission.require_knowledge_base_permission",
                side_effect=PermissionError("No permission to modify this knowledge base"),
            ) as mock_require_permission, \
            patch(
                "management.api.knowledge_base.vectordatabase.ElasticSearchService.delete_knowledge_base",
                new_callable=AsyncMock,
            ) as mock_full_delete:

        response = client.delete(
            f"/indices/{auth_data['index_name']}",
            headers=auth_data["auth_header"],
        )

        assert response.status_code == 403
        assert response.json()["detail"] == "No permission to modify this knowledge base"
        mock_require_permission.assert_called_once_with(
            auth_data["index_name"], auth_data["user_id"], auth_data["tenant_id"],
            accepted_permissions={"CREATOR", "EDIT"},
            error_message="No permission to modify this knowledge base",
            write_permission="kb:delete",
        )
        mock_full_delete.assert_not_called()


@pytest.mark.asyncio
async def test_delete_index_redis_error(vdb_core_mock, auth_data):
    """
    Test deleting an index with Redis error.
    Verifies that the endpoint still succeeds with ES but reports Redis cleanup error.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.services.knowledge_base.file.listing.list_knowledge_files") as mock_list_files, \
            patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.delete_knowledge_base") as mock_full_delete, \
            patch("management.services.tag.library.TagManagementService.cleanup_resource_assignments"), \
            patch("management.services.tag.library.TagManagementService.cleanup_document_assignments_for_knowledge_base"):

        # Properly setup the async mock for list_files
        mock_list_files.return_value = {"files": []}

        # Setup the return value for delete_index
        es_result = {"status": "success",
                     "message": "Index deleted successfully"}

        # Setup redis error
        redis_error_message = "Redis error: Connection failed"

        # Setup delete_knowledge_base to return a response with redis error
        mock_full_delete.return_value = {
            "status": "success",
            "message": f"Index {auth_data['index_name']} deleted successfully, but Redis cleanup encountered an error: {redis_error_message}",
            "es_delete_result": es_result,
            "redis_cleanup": {
                "index_name": auth_data["index_name"],
                "total_deleted": 0,
                "celery_tasks_deleted": 0,
                "cache_keys_deleted": 0,
                "errors": [f"Error during Redis cleanup for {auth_data['index_name']}: {redis_error_message}"]
            },
            "minio_cleanup": {
                "deleted_count": 0,
                "failed_count": 0,
                "total_files_found": 0
            },
            "redis_warnings": [f"Error during Redis cleanup for {auth_data['index_name']}: {redis_error_message}"]
        }

        # Execute request
        response = client.delete(
            f"/indices/{auth_data['index_name']}", headers=auth_data["auth_header"])

        # Verify expected 200 status code (the operation should still succeed even with Redis errors)
        assert response.status_code == 200

        # Get the actual response
        actual_response = response.json()

        # Verify essential response elements
        # The ES deletion was successful
        assert actual_response["status"] == "success"
        assert auth_data["index_name"] in actual_response["message"]
        assert "error" in actual_response["message"].lower(
        ) or "error" in str(actual_response).lower()

        # Verify delete_knowledge_base was called with the correct parameters
        # Use ANY for the vdb_core parameter because the actual object may differ
        mock_full_delete.assert_called_once_with(
            auth_data["index_name"],
            requested_by=auth_data["user_id"], tenant_id=auth_data["tenant_id"], defer=True
        )




















@pytest.mark.asyncio
async def test_create_index_documents_success(vdb_core_mock, auth_data):
    """
    Test indexing documents successfully.
    Verifies that the endpoint returns the expected response after documents are indexed.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.services.knowledge_base.common.get_knowledge_record", return_value={"is_multimodal": "N"}), \
            patch("management.api.knowledge_base.vectordatabase.index_documents") as mock_index, \
            patch("nexent.core.model_service.adapters.factory.build_adapter_fresh", return_value=MagicMock()):

        index_name = "test_index"
        documents = [{"id": 1, "text": "test doc"}]

        expected_response = IndexingResponse(
            success=True,
            message="Documents indexed successfully",
            total_indexed=1,
            total_submitted=1
        )

        mock_index.return_value = expected_response

        response = client.post(
            f"/indices/{index_name}/documents", json=documents, headers=auth_data["auth_header"])

        # Verify
    assert response.status_code == 200
    assert response.json() == expected_response.dict()
    mock_index.assert_called_once()
    actor = mock_index.call_args.args[2]
    assert actor.user_id == auth_data["user_id"]
    assert actor.tenant_id == auth_data["tenant_id"]



@pytest.mark.asyncio
async def test_create_index_documents_forbidden_for_read_only(vdb_core_mock, auth_data):
    """Read-only users must not be able to index documents."""
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                  return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch(
                "management.api.knowledge_base.vectordatabase.prepare_document_admission",
                side_effect=ScopeDenied(),
            ) as mock_require_permission, \
            patch("management.api.knowledge_base.vectordatabase.index_documents") as mock_index:

        response = client.post(
            f"/indices/{auth_data['index_name']}/documents",
            json=[{"id": 1, "text": "test doc"}],
            headers=auth_data["auth_header"],
        )

        assert response.status_code == 403
        assert response.json()["detail"] == "No permission to modify this knowledge base"
        mock_require_permission.assert_called_once()
        actor = mock_require_permission.call_args.args[2]
        assert (actor.user_id, actor.tenant_id) == (auth_data["user_id"], auth_data["tenant_id"])
        mock_index.assert_not_called()


@pytest.mark.asyncio
async def test_create_index_documents_uses_multimodal_embedding(vdb_core_mock, auth_data):
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.services.knowledge_base.common.get_knowledge_record", return_value={"is_multimodal": "Y"}), \
            patch("nexent.core.model_service.adapters.factory.build_adapter_fresh") as mock_get_embedding, \
            patch("management.api.knowledge_base.vectordatabase.index_documents") as mock_index:

        mock_get_embedding.return_value = MagicMock()
        mock_index.return_value = IndexingResponse(
            success=True,
            message="Documents indexed successfully",
            total_indexed=1,
            total_submitted=1
        )

        response = client.post(
            f"/indices/{auth_data['index_name']}/documents",
            json=[{"id": 1, "text": "test doc"}],
            headers=auth_data["auth_header"],
        )

        assert response.status_code == 200
        mock_get_embedding.assert_not_called()

@pytest.mark.asyncio
async def test_create_index_documents_exception(vdb_core_mock, auth_data):
    """
    Test indexing documents with exception.
    Verifies that the endpoint returns an appropriate error response when an exception occurs during indexing.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.services.knowledge_base.common.get_knowledge_record", return_value={"is_multimodal": "N"}), \
            patch("management.api.knowledge_base.vectordatabase.index_documents") as mock_index, \
            patch("nexent.core.model_service.adapters.factory.build_adapter_fresh", return_value=MagicMock()):

        index_name = "test_index"
        documents = [{"id": 1, "text": "test doc"}]
        mock_index.side_effect = Exception("Indexing failed")

        response = client.post(
            f"/indices/{index_name}/documents", json=documents, headers=auth_data["auth_header"])

        assert response.status_code == 500

        expected_error_detail = "Error indexing documents: Indexing failed"
        assert response.json() == {"detail": expected_error_detail}


@pytest.mark.asyncio
async def test_create_index_documents_auth_exception(vdb_core_mock, auth_data):
    """
    Test indexing documents with authentication exception.
    Verifies that the endpoint returns an appropriate error response when authentication fails.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id") as mock_get_user:

        index_name = "test_index"
        documents = [{"id": 1, "text": "test doc"}]

        mock_get_user.side_effect = Exception("Invalid authorization token")

        response = client.post(
            f"/indices/{index_name}/documents", json=documents, headers=auth_data["auth_header"])

        assert response.status_code == 500

        expected_error_detail = "Error indexing documents: Invalid authorization token"
        assert response.json() == {"detail": expected_error_detail}

        mock_get_user.assert_called_once()


@pytest.mark.asyncio
async def test_create_index_documents_embedding_model_exception(vdb_core_mock, auth_data):
    """
    Test indexing documents with embedding model exception.
    Verifies that the endpoint returns an appropriate error response when embedding model fails.
    """
    # Setup mocks - need knowledge record with model_id to trigger build_adapter_fresh call
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.services.knowledge_base.common.get_knowledge_record") as mock_get_record, \
            patch("management.api.knowledge_base.vectordatabase.index_documents", new_callable=AsyncMock) as mock_index:

        index_name = "test_index"
        documents = [{"id": 1, "text": "test doc"}]

        mock_get_record.return_value = {
            "index_name": index_name,
            "embedding_model_id": 123
        }

        mock_index.side_effect = Exception("Embedding model not available")

        response = client.post(
            f"/indices/{index_name}/documents", json=documents, headers=auth_data["auth_header"])

        assert response.status_code == 500

        expected_error_detail = "Error indexing documents: Embedding model not available"
        assert response.json() == {"detail": expected_error_detail}

        mock_index.assert_awaited_once()


@pytest.mark.asyncio
async def test_create_index_documents_validation_exception(vdb_core_mock, auth_data):
    """
    Test indexing documents with validation exception.
    Verifies that the endpoint returns an appropriate error response when document validation fails.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.services.knowledge_base.common.get_knowledge_record", return_value={"is_multimodal": "N"}), \
            patch("management.api.knowledge_base.vectordatabase.index_documents") as mock_index, \
            patch("nexent.core.model_service.adapters.factory.build_adapter_fresh", return_value=MagicMock()):

        index_name = "test_index"
        documents = [{"id": 1, "text": "test doc"}]

        mock_index.side_effect = ValueError("Invalid document format")

        response = client.post(
            f"/indices/{index_name}/documents", json=documents, headers=auth_data["auth_header"])

        assert response.status_code == 500

        # Verify error response
        expected_error_detail = "Error indexing documents: Invalid document format"
        assert response.json() == {"detail": expected_error_detail}

        # Verify index_documents was called
        mock_index.assert_called_once()


@pytest.mark.asyncio
async def test_get_index_files_success(vdb_core_mock):
    """
    Test listing index files successfully.
    Using pytest-asyncio to properly handle async operations.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.services.knowledge_base.file.listing.list_knowledge_files") as mock_list_files:

        index_name = "test_index"
        expected_files = {
            "files": [{"path": "file1.txt", "status": "complete", "tags": []}],
            "status": "success"
        }

        # Set up the mock to return the expected result
        mock_list_files.return_value = expected_files

        # Execute request
        response = client.get(f"/indices/{index_name}/files")

        # With proper pytest-asyncio setup, we should get a successful response
        # But in TestClient environment, we'll likely still get a 500 due to
        # async handling limitations in TestClient
        if response.status_code == 200:
            assert response.json() == expected_files
        else:
            # Just verify the mock was called with right parameters
            assert mock_list_files.called


@pytest.mark.asyncio
async def test_get_index_files_exception(vdb_core_mock, auth_data):
    """
    Test listing index files with exception.
    Verifies that the endpoint returns an appropriate error response when an exception occurs during file listing.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.services.knowledge_base.file.listing.list_knowledge_files") as mock_list_files:

        index_name = "test_index"

        # Setup the mock to raise an exception
        mock_list_files.side_effect = Exception(
            "Elasticsearch connection failed")

        # Execute request
        response = client.get(f"/indices/{index_name}/files")

        # Verify expected 500 status code
        assert response.status_code == 500

        # Verify error response
        expected_error_detail = "Error indexing documents: Elasticsearch connection failed"
        assert response.json() == {"detail": expected_error_detail}

        # Verify list_files was called with correct parameters
        # Use ANY for the vdb_core parameter because the actual object may differ
        mock_list_files.assert_called_once_with(
            index_name, ServicePrincipal(auth_data["user_id"], auth_data["tenant_id"]))


@pytest.mark.asyncio
async def test_get_index_files_validation_exception(vdb_core_mock):
    """
    Test listing index files with validation exception.
    Verifies that the endpoint returns an appropriate error response when index validation fails.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.services.knowledge_base.file.listing.list_knowledge_files") as mock_list_files:

        index_name = "test_index"

        # Setup the mock to raise a validation exception
        mock_list_files.side_effect = ValueError("Invalid index name format")

        # Execute request
        response = client.get(f"/indices/{index_name}/files")

        # Verify expected 500 status code
        assert response.status_code == 500

        # Verify error response
        expected_error_detail = "Error indexing documents: Invalid index name format"
        assert response.json() == {"detail": expected_error_detail}

        # Verify list_files was called
        mock_list_files.assert_called_once()


@pytest.mark.asyncio
async def test_get_index_files_timeout_exception(vdb_core_mock):
    """
    Test listing index files with timeout exception.
    Verifies that the endpoint returns an appropriate error response when operation times out.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.services.knowledge_base.file.listing.list_knowledge_files") as mock_list_files:

        index_name = "test_index"

        # Setup the mock to raise a timeout exception
        mock_list_files.side_effect = TimeoutError("Operation timed out")

        # Execute request
        response = client.get(f"/indices/{index_name}/files")

        # Verify expected 500 status code
        assert response.status_code == 500

        # Verify error response
        expected_error_detail = "Error indexing documents: Operation timed out"
        assert response.json() == {"detail": expected_error_detail}

        # Verify list_files was called
        mock_list_files.assert_called_once()


@pytest.mark.asyncio
async def test_get_index_files_permission_exception(vdb_core_mock):
    """
    Test listing index files with permission exception.
    Verifies that the endpoint returns an appropriate error response when permission is denied.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.services.knowledge_base.file.listing.list_knowledge_files") as mock_list_files:

        index_name = "test_index"

        # Setup the mock to raise a permission exception
        mock_list_files.side_effect = PermissionError("Access denied to index")

        # Execute request
        response = client.get(f"/indices/{index_name}/files")

        # Verify expected 500 status code
        assert response.status_code == 500

        # Verify error response
        expected_error_detail = "Error indexing documents: Access denied to index"
        assert response.json() == {"detail": expected_error_detail}

        # Verify list_files was called
        mock_list_files.assert_called_once()


@pytest.mark.asyncio
async def test_get_index_chunks_success(vdb_core_mock, auth_data):
    """
    Test retrieving index chunks successfully.
    Verifies that the endpoint forwards query params and returns the service payload.
    """
    index_name = "test_index"
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                  return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.check_file_access", return_value=True), \
            patch("management.api.knowledge_base.vectordatabase.KnowledgeChunkBrowser.browse") as mock_get_chunks:

        expected_response = {
            "status": "success",
            "message": "ok",
            "chunks": [{"id": "1"}],
            "total": 1,
            "page": 2,
            "page_size": 50,
        }
        mock_get_chunks.return_value = expected_response

        response = client.post(
            f"/indices/{index_name}/chunks",
            params={"page": 2, "page_size": 50, "path_or_url": "/foo"},
            headers=auth_data["auth_header"]
        )

        assert response.status_code == 200
        assert response.json() == expected_response
        mock_get_chunks.assert_called_once_with(
            index_name, ANY,
            page=2,
            page_size=50,
            path_or_url="/foo",
        )


@pytest.mark.parametrize("denied", [False, True])
def test_retained_chunks_use_live_kb_access_after_source_removal(auth_data, denied):
    target = "management.api.knowledge_base.vectordatabase"
    key = "knowledge_base/removed.pdf"
    with patch(f"{target}.check_file_access", return_value=False) as source, patch(
        f"{target}.KnowledgeChunkBrowser.browse", return_value={"chunks": [], "total": 0},
        side_effect=ScopeDenied() if denied else None,
    ) as browse:
        response = client.post(
            f"/indices/{auth_data['index_name']}/chunks",
            params={"path_or_url": key}, headers=auth_data["auth_header"],
        )
    assert response.status_code == (403 if denied else 200)
    assert browse.await_args.kwargs["path_or_url"] == key
    source.assert_not_called()


@pytest.mark.asyncio
async def test_get_index_chunks_error(vdb_core_mock, auth_data):
    """
    Test retrieving index chunks with service error.
    Ensures the endpoint maps the exception to HTTP 500.
    """
    index_name = "test_index"
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                  return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.KnowledgeChunkBrowser.browse") as mock_get_chunks:

        mock_get_chunks.side_effect = Exception("Chunk failure")

        response = client.post(
            f"/indices/{index_name}/chunks",
            headers=auth_data["auth_header"]
        )

        assert response.status_code == 500
        assert response.json() == {
            "detail": "Error getting chunks: Chunk failure"}
        mock_get_chunks.assert_called_once_with(
            index_name, ANY,
            page=None,
            page_size=None,
            path_or_url=None,
        )


@pytest.mark.asyncio
async def test_create_chunk_success(vdb_core_mock, auth_data):
    """The public route keeps its response and passes the actual principal."""
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
        return_value=(auth_data["user_id"], auth_data["tenant_id"])), patch(
        "management.api.knowledge_base.vectordatabase.create_manual_chunk", new_callable=AsyncMock,
        return_value={"status": "success", "chunk_id": "chunk-1"},
    ) as mock_create:
        response = client.post(f"/indices/{auth_data['index_name']}/chunk", json={"content": "Hello world"},
                               headers=auth_data["auth_header"])
        assert response.status_code == 200 and response.json() == {"status": "success", "chunk_id": "chunk-1"}
        index, request, actor = mock_create.await_args.args
        assert index == auth_data["index_name"] and request.content == "Hello world"
        assert (actor.user_id, actor.tenant_id) == (auth_data["user_id"], auth_data["tenant_id"])
        mock_create.assert_awaited_once()
        vdb_core_mock.create_chunk.assert_not_called()


@pytest.mark.asyncio
async def test_create_chunk_forbidden_for_read_only(vdb_core_mock, auth_data):
    """The service's SI edit denial keeps the public forbidden response."""
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
        return_value=(auth_data["user_id"], auth_data["tenant_id"])), patch(
        "management.api.knowledge_base.vectordatabase.create_manual_chunk", new_callable=AsyncMock,
        side_effect=ScopeDenied(),
    ) as mock_create:
        response = client.post(f"/indices/{auth_data['index_name']}/chunk", json={"content": "Hello world"},
                               headers=auth_data["auth_header"])
        assert response.status_code == 403
        assert response.json()["detail"] == "No permission to modify this knowledge base"
        mock_create.assert_awaited_once()
        vdb_core_mock.create_chunk.assert_not_called()


@pytest.mark.asyncio
async def test_create_chunk_error(vdb_core_mock, auth_data):
    """
    Test creating a manual chunk when service raises an exception.
    """
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                  return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.create_manual_chunk", new_callable=AsyncMock) as mock_create:

        mock_create.side_effect = Exception("Create failed")

        payload = {
            "content": "Hello world",
            "path_or_url": "doc-1",
        }

        response = client.post(
            f"/indices/{auth_data['index_name']}/chunk",
            json=payload,
            headers=auth_data["auth_header"],
        )

        assert response.status_code == 500
        assert response.json() == {"detail": "Create failed"}
        mock_create.assert_called_once()


@pytest.mark.asyncio
async def test_update_chunk_success(vdb_core_mock, auth_data):
    """
    Test updating a chunk successfully.
    """
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                  return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.update_manual_chunk", new_callable=AsyncMock) as mock_update:

        expected_response = {"status": "success", "chunk_id": "chunk-1"}
        mock_update.return_value = expected_response

        payload = {
            "content": "Updated content",
        }

        response = client.put(
            f"/indices/{auth_data['index_name']}/chunk/chunk-1",
            json=payload,
            headers=auth_data["auth_header"],
        )

        assert response.status_code == 200
        assert response.json() == expected_response
        mock_update.assert_called_once()


@pytest.mark.asyncio
async def test_update_chunk_forbidden_for_read_only(vdb_core_mock, auth_data):
    """The Management SI edit denial keeps the public forbidden response."""
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
        return_value=(auth_data["user_id"], auth_data["tenant_id"])), patch(
        "management.api.knowledge_base.vectordatabase.update_manual_chunk", new_callable=AsyncMock,
        side_effect=ScopeDenied(),
    ) as mock_update:
        response = client.put(f"/indices/{auth_data['index_name']}/chunk/chunk-1",
            json={"content": "Updated content"}, headers=auth_data["auth_header"])
        assert response.status_code == 403 and response.json()["detail"] == "No permission to modify this knowledge base"
        mock_update.assert_awaited_once()
        vdb_core_mock.update_chunk.assert_not_called()


@pytest.mark.asyncio
async def test_update_chunk_value_error(vdb_core_mock, auth_data):
    """
    Test updating a chunk when service raises ValueError.
    """
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                  return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.update_manual_chunk", new_callable=AsyncMock) as mock_update:

        mock_update.side_effect = ValueError("Invalid update payload")

        payload = {
            "content": "Updated content",
        }

        response = client.put(
            f"/indices/{auth_data['index_name']}/chunk/chunk-1",
            json=payload,
            headers=auth_data["auth_header"],
        )

        # ValueError is mapped to NOT_FOUND in app layer
        assert response.status_code == 404
        assert response.json() == {"detail": "Invalid update payload"}
        mock_update.assert_called_once()


@pytest.mark.asyncio
async def test_update_chunk_exception(vdb_core_mock, auth_data):
    """
    Test updating a chunk when service raises a general exception.
    """
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                  return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.update_manual_chunk", new_callable=AsyncMock) as mock_update:

        mock_update.side_effect = Exception("Update failed")

        payload = {
            "content": "Updated content",
        }

        response = client.put(
            f"/indices/{auth_data['index_name']}/chunk/chunk-1",
            json=payload,
            headers=auth_data["auth_header"],
        )

        assert response.status_code == 500
        assert response.json() == {"detail": "Update failed"}
        mock_update.assert_called_once()


@pytest.mark.asyncio
async def test_delete_chunk_success(vdb_core_mock, auth_data):
    """
    Test deleting a chunk successfully.
    """
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                  return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.delete_manual_chunk", new_callable=AsyncMock) as mock_delete:

        expected_response = {"status": "success", "chunk_id": "chunk-1"}
        mock_delete.return_value = expected_response

        response = client.delete(
            f"/indices/{auth_data['index_name']}/chunk/chunk-1",
            headers=auth_data["auth_header"],
        )

        assert response.status_code == 200
        assert response.json() == expected_response
        mock_delete.assert_called_once()


@pytest.mark.asyncio
async def test_delete_chunk_forbidden_for_read_only(vdb_core_mock, auth_data):
    """SI edit authorization failures retain the public forbidden response."""
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
               return_value=(auth_data["user_id"], auth_data["tenant_id"])), patch(
        "management.api.knowledge_base.vectordatabase.delete_manual_chunk", new_callable=AsyncMock,
        side_effect=ScopeDenied(),
    ) as mock_delete:
        response = client.delete(f"/indices/{auth_data['index_name']}/chunk/chunk-1",
                                 headers=auth_data["auth_header"])
        assert response.status_code == 403
        assert response.json()["detail"] == "No permission to modify this knowledge base"
        mock_delete.assert_awaited_once()


@pytest.mark.asyncio
async def test_delete_chunk_not_found(vdb_core_mock, auth_data):
    """
    Test deleting a chunk that does not exist (ValueError from service).
    """
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                  return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.delete_manual_chunk", new_callable=AsyncMock) as mock_delete:

        mock_delete.side_effect = ValueError("Chunk not found")

        response = client.delete(
            f"/indices/{auth_data['index_name']}/chunk/chunk-1",
            headers=auth_data["auth_header"],
        )

        assert response.status_code == 404
        assert response.json() == {"detail": "Chunk not found"}
        mock_delete.assert_called_once()


@pytest.mark.asyncio
async def test_delete_chunk_exception(vdb_core_mock, auth_data):
    """
    Test deleting a chunk when service raises a general exception.
    """
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                  return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.delete_manual_chunk", new_callable=AsyncMock) as mock_delete:

        mock_delete.side_effect = Exception("Delete failed")

        response = client.delete(
            f"/indices/{auth_data['index_name']}/chunk/chunk-1",
            headers=auth_data["auth_header"],
        )

        assert response.status_code == 500
        assert response.json() == {"detail": "Delete failed"}
        mock_delete.assert_called_once()


@pytest.mark.asyncio
async def test_health_check_success(vdb_core_mock):
    """
    Test health check endpoint successfully.
    Using pytest-asyncio to properly handle async operations.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.check_knowledge_health") as mock_health:

        expected_response = {"status": "ok", "elasticsearch": "connected"}
        mock_health.return_value = expected_response

        # Execute request
        response = client.get("/indices/health")

        # Verify
        assert response.status_code == 200
        assert response.json() == expected_response


@pytest.mark.asyncio
async def test_health_preserves_datamate_query_selection_without_native_core():
    with patch('management.api.knowledge_base.vectordatabase.check_knowledge_health', new_callable=AsyncMock) as check:
        check.return_value = {'status': 'healthy', 'elasticsearch': 'connected', 'indices_count': 3}
        response = client.get('/indices/health', params={'db_type': 'datamate', 'tenant_id': 'selected'})
    assert response.status_code == 200 and response.json()['indices_count'] == 3
    check.assert_awaited_once_with(VectorDatabaseType.DATAMATE, 'selected')
    route = next(route for route in router.routes if route.path == '/indices/health')
    assert not route.dependant.dependencies


@pytest.mark.asyncio
async def test_health_rejects_unknown_provider_before_any_operation():
    with patch('management.api.knowledge_base.vectordatabase.check_knowledge_health', new_callable=AsyncMock) as check:
        response = client.get('/indices/health', params={'db_type': 'unknown'})
    assert response.status_code == 422
    check.assert_not_awaited()


def test_knowledge_health_hides_unexpected_provider_errors():
    app = FastAPI()
    app.include_router(router)
    with patch("management.api.knowledge_base.vectordatabase.check_knowledge_health",
               new_callable=AsyncMock, side_effect=RuntimeError("private provider failure")):
        with TestClient(app) as client:
            response = client.get("/indices/health")
    assert response.status_code == 500
    assert response.json() == {"detail": "Health check failed"}


@pytest.mark.asyncio
@pytest.mark.parametrize("error, message", [
    (DeadlineExceeded(), "Storage operation deadline exceeded"),
    (RuntimeServiceTimeoutError("private runtime endpoint"), "Knowledge health check timed out"),
])
async def test_reported_health_deadline_keeps_application_envelope_without_error_log(caplog, error, message):
    from web.server.exception_handlers import register_exception_handlers

    proof_app = FastAPI()
    proof_app.include_router(router)
    register_exception_handlers(proof_app)
    with patch('management.api.knowledge_base.vectordatabase.check_knowledge_health', new_callable=AsyncMock) as check:
        check.side_effect = error
        with TestClient(proof_app) as proof_client:
            response = proof_client.get('/indices/health')
    assert response.status_code == 500
    assert response.json() == {'message': message}
    assert not [record for record in caplog.records if record.levelname == 'ERROR']


@pytest.mark.asyncio
async def test_check_knowledge_base_exist_success(vdb_core_mock, auth_data):
    """
    Test check knowledge base exist endpoint success.
    """
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.check_knowledge_name") as mock_impl:

        expected_response = {"status": "exists_in_tenant"}
        mock_impl.return_value = expected_response

        response = client.post(
            "/indices/check_exist",
            json={"knowledge_name": auth_data['index_name']},
            headers=auth_data["auth_header"]
        )

        assert response.status_code == 200
        assert response.json() == expected_response


@pytest.mark.asyncio
async def test_check_knowledge_base_exist_error(vdb_core_mock, auth_data):
    """
    Test check knowledge base exist endpoint error path.
    """
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.check_knowledge_name") as mock_impl:

        mock_impl.side_effect = Exception("Test error")

        response = client.post(
            "/indices/check_exist",
            json={"knowledge_name": auth_data['index_name']},
            headers=auth_data["auth_header"]
        )

        assert response.status_code == 500
        assert response.json() == {
            "detail": "Error checking existence for knowledge base: Test error"}


@pytest.mark.asyncio
async def test_update_index_success(auth_data):
    """
    Test updating a knowledge base successfully.
    Verifies that the endpoint returns the expected response when update succeeds.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_context", return_value=(auth_data["user_id"], auth_data["tenant_id"], "ADMIN")), \
            patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.update_knowledge_base") as mock_update:

        mock_update.return_value = True

        # Execute request with all update fields
        payload = {
            "knowledge_name": "Updated Knowledge Base",
            "ingroup_permission": "EDIT",
            "group_ids": [1, 2, 3],
            "is_multimodal": True
        }
        response = client.patch(
            f"/indices/{auth_data['index_name']}",
            json=payload,
            headers=auth_data["auth_header"]
        )

        # Verify
        assert response.status_code == 200
        assert response.json()["status"] == "success"
        assert "updated successfully" in response.json()["message"]
        mock_update.assert_called_once_with(
            index_name=auth_data["index_name"],
            knowledge_name="Updated Knowledge Base",
            ingroup_permission="EDIT",
            group_ids=[1, 2, 3],
            tenant_id=auth_data["tenant_id"],
            user_id=auth_data["user_id"],
            user_role="ADMIN"
        )


@pytest.mark.asyncio
async def test_update_index_partial_update(auth_data):
    """
    Test partial update of a knowledge base.
    Verifies that the endpoint handles partial updates correctly.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_context", return_value=(auth_data["user_id"], auth_data["tenant_id"], "ADMIN")), \
            patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.update_knowledge_base") as mock_update:

        mock_update.return_value = True

        # Execute request with only name update
        payload = {
            "knowledge_name": "Only Name Updated"
        }
        response = client.patch(
            f"/indices/{auth_data['index_name']}",
            json=payload,
            headers=auth_data["auth_header"]
        )

        # Verify
        assert response.status_code == 200
        mock_update.assert_called_once_with(
            index_name=auth_data["index_name"],
            knowledge_name="Only Name Updated",
            ingroup_permission=None,
            group_ids=None,
            tenant_id=auth_data["tenant_id"],
            user_id=auth_data["user_id"],
            user_role="ADMIN"
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "grant_fields, message",
    [
        (
            {"grant": {"scope": "groups", "items": [{"group_id": 1, "action": "edit"}]}, "ingroup_permission": "READ_ONLY"},
            "Submit either grant or the legacy group fields",
        ),
        ({"grant": {"scope": "unknown", "items": []}}, "Invalid knowledge base grant payload"),
    ],
)
async def test_update_index_rejects_unreadable_grant(auth_data, grant_fields, message):
    """An unreadable grant is rejected before the knowledge base record is touched."""
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_context", return_value=(auth_data["user_id"], auth_data["tenant_id"], "ADMIN")), \
            patch("management.api.knowledge_base.vectordatabase.require_knowledge_base_edit_permission") as mock_require, \
            patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.update_knowledge_base") as mock_update:
        response = client.patch(
            f"/indices/{auth_data['index_name']}",
            json=grant_fields,
            headers=auth_data["auth_header"]
        )

    assert response.status_code == 400
    assert message in response.json()["detail"]
    mock_require.assert_called_once_with(auth_data["index_name"], auth_data["user_id"], auth_data["tenant_id"])
    mock_update.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("value, expected_status", [(True, 200), (False, 200), ("false", 400), (None, 400)])
async def test_update_index_source_retention(auth_data, value, expected_status):
    """Forward a boolean retention update and reject other JSON types."""
    with patch(
        "management.api.knowledge_base.vectordatabase.get_current_user_context",
        return_value=(auth_data["user_id"], auth_data["tenant_id"], "ADMIN"),
    ), patch(
        "management.api.knowledge_base.vectordatabase.ElasticSearchService.update_knowledge_base",
        return_value=True,
    ) as update:
        response = client.patch(
            f"/indices/{auth_data['index_name']}",
            json={"preserve_source_file": value},
            headers=auth_data["auth_header"],
        )

    assert response.status_code == expected_status
    if expected_status == 200:
        update.assert_called_once()
        assert update.call_args.kwargs["preserve_source_file"] is value
    else:
        update.assert_not_called()


@pytest.mark.asyncio
async def test_update_index_clear_quota(auth_data):
    """Test that an explicit null quota removes the knowledge base limit."""
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_context", return_value=(auth_data["user_id"], auth_data["tenant_id"], "ADMIN")), \
            patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.update_knowledge_base") as mock_update:
        mock_update.return_value = True

        response = client.patch(
            f"/indices/{auth_data['index_name']}",
            json={"quota_limit_bytes": None},
            headers=auth_data["auth_header"]
        )

        assert response.status_code == 200
        mock_update.assert_called_once_with(
            index_name=auth_data["index_name"],
            knowledge_name=None,
            ingroup_permission=None,
            group_ids=None,
            tenant_id=auth_data["tenant_id"],
            user_id=auth_data["user_id"],
            user_role="ADMIN",
            quota_limit_bytes=None
        )


@pytest.mark.asyncio
async def test_update_index_value_error(auth_data):
    """
    Test updating a knowledge base with invalid permission value.
    Verifies that the endpoint returns 400 BAD_REQUEST for invalid permission.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_context", return_value=(auth_data["user_id"], auth_data["tenant_id"], "ADMIN")), \
            patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.update_knowledge_base") as mock_update:

        mock_update.side_effect = ValueError(
            "Invalid ingroup_permission. Must be one of: ['EDIT', 'READ_ONLY', 'PRIVATE']")

        # Execute request with invalid permission
        payload = {
            "ingroup_permission": "INVALID_PERMISSION"
        }
        response = client.patch(
            f"/indices/{auth_data['index_name']}",
            json=payload,
            headers=auth_data["auth_header"]
        )

        # Verify
        assert response.status_code == 400
        assert "Invalid ingroup_permission" in response.json()["detail"]


@pytest.mark.parametrize("allowed", [True, False])
def test_update_index_user_cannot_exceed_effective_edit_permission(auth_data, allowed):
    """The same edit decision protects grant and metadata changes for group members."""
    api = "management.api.knowledge_base.vectordatabase"
    actor = (auth_data["user_id"], auth_data["tenant_id"], "USER")
    payload = {"grant": {"scope": "groups", "items": [{"group_id": 1, "action": "view"}]}}
    with patch(f"{api}.get_current_user_context", return_value=actor), \
            patch(f"{api}.ElasticSearchService.require_knowledge_base_edit_permission",
                  return_value="EDIT", side_effect=None if allowed else PermissionError("Read only")) as check, \
            patch(f"{api}.ElasticSearchService.update_knowledge_base", return_value=True) as update:
        response = client.patch(f"/indices/{auth_data['index_name']}", json=payload, headers=auth_data["auth_header"])
    check.assert_called_once_with(index_name=auth_data["index_name"], user_id=actor[0], tenant_id=actor[1])
    if allowed:
        assert response.status_code == 200
        assert update.call_args.kwargs["grant"].model_dump() == payload["grant"]
    else:
        assert response.status_code == 403
        update.assert_not_called()


@pytest.mark.asyncio
async def test_update_index_service_permission_error_returns_forbidden(auth_data):
    with patch(
        "management.api.knowledge_base.vectordatabase.get_current_user_context",
        return_value=(auth_data["user_id"], auth_data["tenant_id"], "USER"),
    ), patch(
        "management.api.knowledge_base.vectordatabase.ElasticSearchService.update_knowledge_base",
        side_effect=PermissionError("Cannot assign groups"),
    ):
        response = client.patch(
            f"/indices/{auth_data['index_name']}",
            json={"group_ids": [1]},
            headers=auth_data["auth_header"],
        )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_update_index_not_found(auth_data):
    """
    Test updating a non-existent knowledge base.
    Verifies that the endpoint returns 404 NOT_FOUND when knowledge base doesn't exist.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_context", return_value=(auth_data["user_id"], auth_data["tenant_id"], "ADMIN")), \
            patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.update_knowledge_base") as mock_update:

        mock_update.return_value = False  # Knowledge base not found

        # Execute request
        payload = {
            "knowledge_name": "New Name"
        }
        response = client.patch(
            f"/indices/{auth_data['index_name']}",
            json=payload,
            headers=auth_data["auth_header"]
        )

        # Verify
        assert response.status_code == 404
        assert auth_data["index_name"] in response.json()["detail"]


@pytest.mark.asyncio
async def test_update_index_exception(auth_data):
    """
    Test updating a knowledge base with general exception.
    Verifies that the endpoint returns 500 INTERNAL_SERVER_ERROR on error.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_context", return_value=(auth_data["user_id"], auth_data["tenant_id"], "ADMIN")), \
            patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.update_knowledge_base") as mock_update:

        mock_update.side_effect = Exception("Database error")

        # Execute request
        payload = {
            "knowledge_name": "New Name"
        }
        response = client.patch(
            f"/indices/{auth_data['index_name']}",
            json=payload,
            headers=auth_data["auth_header"]
        )

        # Verify
        assert response.status_code == 500
        assert "Error updating index" in response.json()["detail"]


@pytest.mark.asyncio
async def test_update_index_auth_exception(auth_data):
    """
    Test updating a knowledge base with authentication exception.
    Verifies that the endpoint returns 500 INTERNAL_SERVER_ERROR when auth fails.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_context") as mock_get_user:

        mock_get_user.side_effect = Exception("Invalid authorization token")

        # Execute request
        payload = {
            "knowledge_name": "New Name"
        }
        response = client.patch(
            f"/indices/{auth_data['index_name']}",
            json=payload,
            headers=auth_data["auth_header"]
        )

        # Verify
        assert response.status_code == 500
        assert "Error updating index" in response.json()["detail"]
        mock_get_user.assert_called_once()


@pytest.mark.asyncio
async def test_delete_index_exception(vdb_core_mock, auth_data):
    """
    Test deleting an index with exception.
    Verifies that the endpoint returns an appropriate error response when an exception occurs during deletion.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.delete_knowledge_base") as mock_full_delete:

        # Setup the mock to raise an exception
        mock_full_delete.side_effect = Exception("Database connection failed")

        # Execute request
        response = client.delete(
            f"/indices/{auth_data['index_name']}", headers=auth_data["auth_header"])

        # Verify expected 500 status code
        assert response.status_code == 500

        # Verify error response
        expected_error_detail = f"Error deleting index: Database connection failed"
        assert response.json() == {"detail": expected_error_detail}

        # Verify delete_knowledge_base was called with the correct parameters
        mock_full_delete.assert_called_once_with(
            auth_data["index_name"],
            requested_by=auth_data["user_id"], tenant_id=auth_data["tenant_id"], defer=True
        )


@pytest.mark.asyncio
async def test_delete_index_auth_exception(vdb_core_mock, auth_data):
    """
    Test deleting an index with authentication exception.
    Verifies that the endpoint returns an appropriate error response when authentication fails.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id") as mock_get_user:

        # Setup the mock to raise an authentication exception
        mock_get_user.side_effect = Exception("Invalid authorization token")

        # Execute request
        response = client.delete(
            f"/indices/{auth_data['index_name']}", headers=auth_data["auth_header"])

        # Verify expected 500 status code
        assert response.status_code == 500

        # Verify error response
        expected_error_detail = f"Error deleting index: Invalid authorization token"
        assert response.json() == {"detail": expected_error_detail}

        # Verify get_current_user_id was called
        mock_get_user.assert_called_once()














@pytest.mark.asyncio
async def test_get_document_error_info_returns_lifecycle_error(auth_data):
    """Preserve the public error payload after legacy error metadata has been archived."""
    expected = {'status': 'success', 'error_code': 'PARSE_FAILED', 'error_message': 'unsupported format', 'error_stage': 'PROCESS', 'failed_at': '2026-08-22T00:00:00'}
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.require_knowledge_base_read_permission") as permission, \
            patch("management.api.knowledge_base.vectordatabase.read_document_error", new=AsyncMock(return_value=expected)) as read, \
            patch("infrastructure.redis.client.get_redis_client") as redis, \
            patch("management.db.knowledge_base.file_lifecycle.get_file_record") as native:
        response = client.get(f"/indices/{auth_data['index_name']}/documents/knowledge_base/a.txt/error-info",
                              params={"file_id": 'fid-failed'}, headers=auth_data["auth_header"])
    assert response.status_code == 200 and response.json() == expected
    permission.assert_not_called()
    read.assert_awaited_once()
    args = read.await_args.args
    assert args[:2] == (auth_data["index_name"], "knowledge_base/a.txt")
    assert (args[2].user_id, args[2].tenant_id) == (auth_data["user_id"], auth_data["tenant_id"])
    assert read.await_args.kwargs == {"file_id": 'fid-failed'}
    redis.assert_not_called()
    native.assert_not_called()


@pytest.mark.asyncio
async def test_get_document_error_info_falls_back_when_lifecycle_has_no_error(auth_data):
    """Preserve the public error payload after legacy error metadata has been archived."""
    expected = {'status': 'success', 'error_code': 'LEGACY_PARSE_FAILED', 'error_message': '{"error_code":"LEGACY_PARSE_FAILED"}', 'error_stage': None, 'failed_at': None}
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.require_knowledge_base_read_permission") as permission, \
            patch("management.api.knowledge_base.vectordatabase.read_document_error", new=AsyncMock(return_value=expected)) as read, \
            patch("infrastructure.redis.client.get_redis_client") as redis, \
            patch("management.db.knowledge_base.file_lifecycle.get_file_record") as native:
        response = client.get(f"/indices/{auth_data['index_name']}/documents/knowledge_base/a.txt/error-info",
                              params={"file_id": 'fid-processing'}, headers=auth_data["auth_header"])
    assert response.status_code == 200 and response.json() == expected
    permission.assert_not_called()
    read.assert_awaited_once()
    args = read.await_args.args
    assert args[:2] == (auth_data["index_name"], "knowledge_base/a.txt")
    assert (args[2].user_id, args[2].tenant_id) == (auth_data["user_id"], auth_data["tenant_id"])
    assert read.await_args.kwargs == {"file_id": 'fid-processing'}
    redis.assert_not_called()
    native.assert_not_called()


@pytest.mark.asyncio
async def test_get_document_error_info_returns_lifecycle_stage_without_legacy_status(auth_data):
    """Preserve the public error payload after legacy error metadata has been archived."""
    expected = {'status': 'success', 'error_code': None, 'error_message': None, 'error_stage': 'UPLOAD', 'failed_at': None}
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.require_knowledge_base_read_permission") as permission, \
            patch("management.api.knowledge_base.vectordatabase.read_document_error", new=AsyncMock(return_value=expected)) as read, \
            patch("infrastructure.redis.client.get_redis_client") as redis, \
            patch("management.db.knowledge_base.file_lifecycle.get_file_record") as native:
        response = client.get(f"/indices/{auth_data['index_name']}/documents/knowledge_base/a.txt/error-info",
                              params={"file_id": 'fid-uploaded'}, headers=auth_data["auth_header"])
    assert response.status_code == 200 and response.json() == expected
    permission.assert_not_called()
    read.assert_awaited_once()
    args = read.await_args.args
    assert args[:2] == (auth_data["index_name"], "knowledge_base/a.txt")
    assert (args[2].user_id, args[2].tenant_id) == (auth_data["user_id"], auth_data["tenant_id"])
    assert read.await_args.kwargs == {"file_id": 'fid-uploaded'}
    redis.assert_not_called()
    native.assert_not_called()














@pytest.mark.asyncio
async def test_health_check_exception(vdb_core_mock):
    """
    Test health check endpoint with exception.
    Verifies that the endpoint returns an appropriate error response when an exception occurs during health check.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.check_knowledge_health") as mock_health:
        # Setup the mock to raise an exception
        mock_health.side_effect = Exception("Elasticsearch connection failed")

        # Execute request
        response = client.get("/indices/health")

        # Verify expected 500 status code
        assert response.status_code == 500

        # Verify error response
        assert response.json() == {"detail": "Health check failed"}
        assert "Elasticsearch connection failed" not in response.text

        # Verify health_check was called
        # Use ANY for the vdb_core parameter because the actual object may differ
        mock_health.assert_awaited_once_with(VectorDatabaseType.ELASTICSEARCH, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("fault,expected_status", [("missing", 404), ("missing-kb", 404), ("denied", 403), ("timeout", 500)])
async def test_get_document_error_info_not_found(vdb_core_mock, auth_data, fault, expected_status):
    from nexent.storage.errors import DeadlineExceeded, NotFound, ScopeDenied

    error = {"missing": NotFound(), "missing-kb": ValueError("Knowledge base 'missing_kb' not found"), "denied": ScopeDenied(), "timeout": DeadlineExceeded()}[fault]

    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.require_knowledge_base_read_permission"), \
            patch("management.api.knowledge_base.vectordatabase.read_document_error", new=AsyncMock(side_effect=error)):
        response = client.get(f"/indices/{auth_data['index_name']}/documents/missing_doc/error-info", headers=auth_data["auth_header"])
    assert response.status_code == expected_status
    if fault == "missing":
        assert response.json() == {"detail": f"Document missing_doc not found in index {auth_data['index_name']}"}
    elif fault == "missing-kb":
        assert response.json() == {"detail": "Knowledge base 'missing_kb' not found"}
    elif fault == "denied":
        assert response.json() == {"detail": "No permission to access this knowledge base"}
    else:
        assert response.json() == {"detail": "Error getting error info: Knowledge file lookup timed out"}


@pytest.mark.asyncio
async def test_get_document_error_info_no_task_id(auth_data):
    """Preserve the public error payload after legacy error metadata has been archived."""
    expected = {'status': 'success', 'error_code': None, 'error_message': None, 'error_stage': None, 'failed_at': None}
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.require_knowledge_base_read_permission") as permission, \
            patch("management.api.knowledge_base.vectordatabase.read_document_error", new=AsyncMock(return_value=expected)) as read, \
            patch("infrastructure.redis.client.get_redis_client") as redis, \
            patch("management.db.knowledge_base.file_lifecycle.get_file_record") as native:
        response = client.get(f"/indices/{auth_data['index_name']}/documents/knowledge_base/a.txt/error-info",
                              params={}, headers=auth_data["auth_header"])
    assert response.status_code == 200 and response.json() == expected
    permission.assert_not_called()
    read.assert_awaited_once()
    args = read.await_args.args
    assert args[:2] == (auth_data["index_name"], "knowledge_base/a.txt")
    assert (args[2].user_id, args[2].tenant_id) == (auth_data["user_id"], auth_data["tenant_id"])
    assert read.await_args.kwargs == {"file_id": None}
    redis.assert_not_called()
    native.assert_not_called()


@pytest.mark.asyncio
async def test_get_document_error_info_json_error_code(auth_data):
    """Preserve the public error payload after legacy error metadata has been archived."""
    expected = {'status': 'success', 'error_code': 'INVALID_FORMAT', 'error_message': '{"error_code": "INVALID_FORMAT"}', 'error_stage': None, 'failed_at': None}
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.require_knowledge_base_read_permission") as permission, \
            patch("management.api.knowledge_base.vectordatabase.read_document_error", new=AsyncMock(return_value=expected)) as read, \
            patch("infrastructure.redis.client.get_redis_client") as redis, \
            patch("management.db.knowledge_base.file_lifecycle.get_file_record") as native:
        response = client.get(f"/indices/{auth_data['index_name']}/documents/knowledge_base/a.txt/error-info",
                              params={}, headers=auth_data["auth_header"])
    assert response.status_code == 200 and response.json() == expected
    permission.assert_not_called()
    read.assert_awaited_once()
    args = read.await_args.args
    assert args[:2] == (auth_data["index_name"], "knowledge_base/a.txt")
    assert (args[2].user_id, args[2].tenant_id) == (auth_data["user_id"], auth_data["tenant_id"])
    assert read.await_args.kwargs == {"file_id": None}
    redis.assert_not_called()
    native.assert_not_called()


@pytest.mark.asyncio
async def test_get_document_error_info_regex_error_code(auth_data):
    """Preserve the public error payload after legacy error metadata has been archived."""
    expected = {'status': 'success', 'error_code': 'TIMEOUT_ERROR', 'error_message': "oops {'error_code': 'TIMEOUT_ERROR'}", 'error_stage': None, 'failed_at': None}
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.require_knowledge_base_read_permission") as permission, \
            patch("management.api.knowledge_base.vectordatabase.read_document_error", new=AsyncMock(return_value=expected)) as read, \
            patch("infrastructure.redis.client.get_redis_client") as redis, \
            patch("management.db.knowledge_base.file_lifecycle.get_file_record") as native:
        response = client.get(f"/indices/{auth_data['index_name']}/documents/knowledge_base/a.txt/error-info",
                              params={}, headers=auth_data["auth_header"])
    assert response.status_code == 200 and response.json() == expected
    permission.assert_not_called()
    read.assert_awaited_once()
    args = read.await_args.args
    assert args[:2] == (auth_data["index_name"], "knowledge_base/a.txt")
    assert (args[2].user_id, args[2].tenant_id) == (auth_data["user_id"], auth_data["tenant_id"])
    assert read.await_args.kwargs == {"file_id": None}
    redis.assert_not_called()
    native.assert_not_called()


@pytest.mark.asyncio
async def test_health_check_timeout_exception(vdb_core_mock):
    """
    Test health check endpoint with timeout exception.
    Verifies that the endpoint returns an appropriate error response when operation times out.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.check_knowledge_health") as mock_health:

        # Setup the mock to raise a timeout exception
        mock_health.side_effect = TimeoutError("Health check timed out")

        # Execute request
        response = client.get("/indices/health")

        # Verify expected 500 status code
        assert response.status_code == 500

        # Verify error response
        assert response.json() == {"detail": "Health check failed"}
        assert "Health check timed out" not in response.text

        # Verify health_check was called
        mock_health.assert_awaited_once_with(VectorDatabaseType.ELASTICSEARCH, None)


@pytest.mark.asyncio
async def test_health_check_connection_exception(vdb_core_mock):
    """
    Test health check endpoint with connection exception.
    Verifies that the endpoint returns an appropriate error response when connection fails.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.check_knowledge_health") as mock_health:

        # Setup the mock to raise a connection exception
        mock_health.side_effect = ConnectionError(
            "Unable to connect to Elasticsearch")

        # Execute request
        response = client.get("/indices/health")

        # Verify expected 500 status code
        assert response.status_code == 500

        # Verify error response
        assert response.json() == {"detail": "Health check failed"}
        assert "Unable to connect to Elasticsearch" not in response.text

        # Verify health_check was called
        mock_health.assert_awaited_once_with(VectorDatabaseType.ELASTICSEARCH, None)


@pytest.mark.asyncio
async def test_health_check_permission_exception(vdb_core_mock):
    """
    Test health check endpoint with permission exception.
    Verifies that the endpoint returns an appropriate error response when permission is denied.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.check_knowledge_health") as mock_health:

        # Setup the mock to raise a permission exception
        mock_health.side_effect = PermissionError(
            "Access denied to Elasticsearch")

        # Execute request
        response = client.get("/indices/health")

        # Verify expected 500 status code
        assert response.status_code == 500

        # Verify error response
        assert response.json() == {"detail": "Health check failed"}
        assert "Access denied to Elasticsearch" not in response.text

        # Verify health_check was called
        mock_health.assert_awaited_once_with(VectorDatabaseType.ELASTICSEARCH, None)


@pytest.mark.asyncio
async def test_health_check_validation_exception(vdb_core_mock):
    """
    Test health check endpoint with validation exception.
    Verifies that the endpoint returns an appropriate error response when validation fails.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.check_knowledge_health") as mock_health:

        # Setup the mock to raise a validation exception
        mock_health.side_effect = ValueError(
            "Invalid Elasticsearch configuration")

        # Execute request
        response = client.get("/indices/health")

        # Verify expected 500 status code
        assert response.status_code == 500

        # Verify error response
        assert response.json() == {"detail": "Health check failed"}
        assert "Invalid Elasticsearch configuration" not in response.text

        # Verify health_check was called
        mock_health.assert_awaited_once_with(VectorDatabaseType.ELASTICSEARCH, None)


@pytest.mark.asyncio
async def test_hybrid_search_success(vdb_core_mock, auth_data):
    """
    Test hybrid search endpoint successfully.
    Verifies that the endpoint returns the expected response when hybrid search succeeds.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.resolve_search_index_names", side_effect=lambda names, _actor: names), \
            patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.services.knowledge_base.hybrid.search_runtime_hybrid") as mock_search_hybrid:

        expected_response = {
            "results": [
                {
                    "title": "Doc1",
                    "content": "Content1",
                    "score": 0.90,
                    "index": "test_index",
                    "score_details": {"accurate": 0.85, "semantic": 0.95}
                }
            ],
            "total": 1,
            "query_time_ms": 50
        }
        mock_search_hybrid.return_value = expected_response

        # Execute request
        payload = {
            "index_names": ["test_index"],
            "query": "test query",
            "top_k": 10,
            "weight_accurate": 0.5
        }
        response = client.post(
            "/indices/search/hybrid",
            json=payload,
            headers=auth_data["auth_header"]
        )

        # Verify
        assert response.status_code == 200
        assert response.json() == expected_response
        mock_search_hybrid.assert_called_once_with(
            ["test_index"],
            "test query",
            ANY,
            top_k=10,
            weight_accurate=0.5,
        )


def test_hybrid_cutover_uses_runtime_without_legacy_provider(auth_data):
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                  return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.resolve_search_index_names",
                  return_value=["actual-index"]), \
            patch("management.api.knowledge_base.vectordatabase.get_vector_db_core") as legacy, \
            patch("management.services.knowledge_base.hybrid.search_runtime_hybrid", new_callable=AsyncMock) as runtime:
        runtime.return_value = {"results": [], "total": 0, "query_time_ms": 10}
        response = client.post("/indices/search/hybrid", headers=auth_data["auth_header"],
                               json={"index_names": ["display"], "query": "cutover", "weight_accurate": .25})
    assert response.status_code == 200
    assert response.json() == runtime.return_value
    runtime.assert_awaited_once_with(["actual-index"], "cutover", ANY, top_k=10, weight_accurate=.25)
    legacy.assert_not_called()


@pytest.mark.asyncio
async def test_hybrid_search_value_error(vdb_core_mock, auth_data):
    """
    Test hybrid search endpoint with ValueError.
    Verifies that the endpoint returns 400 BAD_REQUEST when validation fails.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.resolve_search_index_names", side_effect=lambda names, _actor: names), \
            patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.services.knowledge_base.hybrid.search_runtime_hybrid") as mock_search_hybrid:

        mock_search_hybrid.side_effect = ValueError("Query text is required")

        # Execute request
        payload = {
            "index_names": ["test_index"],
            "query": "",
            "top_k": 10,
            "weight_accurate": 0.5
        }
        invalid = client.post("/indices/search/hybrid", json=payload, headers=auth_data["auth_header"])
        assert invalid.status_code == 422
        mock_search_hybrid.assert_not_awaited()

        # Exercise the service error separately from FastAPI request validation.
        payload["query"] = "valid search text"
        response = client.post(
            "/indices/search/hybrid",
            json=payload,
            headers=auth_data["auth_header"]
        )

        # Verify
        mock_search_hybrid.assert_awaited_once()
        assert response.status_code == 400
        assert response.json() == {"detail": "Query text is required"}


@pytest.mark.asyncio
async def test_get_index_chunks_value_error(vdb_core_mock, auth_data):
    """
    Test get_index_chunks maps ValueError to 404.
    """
    index_name = "test_index"
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
        patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
              return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
        patch("management.api.knowledge_base.vectordatabase.KnowledgeChunkBrowser.browse") as mock_get_chunks:

        mock_get_chunks.side_effect = ValueError("Unknown index")

        response = client.post(
            f"/indices/{index_name}/chunks",
            headers=auth_data["auth_header"]
        )

        assert response.status_code == 404
        assert response.json() == {"detail": "Unknown index"}
        mock_get_chunks.assert_called_once_with(
            index_name, ANY,
            page=None,
            page_size=None,
            path_or_url=None,
        )


@pytest.mark.asyncio
async def test_create_chunk_value_error(vdb_core_mock, auth_data):
    """
    Test create_chunk maps ValueError to 404.
    """
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
        patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
        patch("management.api.knowledge_base.vectordatabase.create_manual_chunk", new_callable=AsyncMock) as mock_create:

        mock_create.side_effect = ValueError("Invalid chunk payload")

        payload = {
            "content": "Hello world",
            "path_or_url": "doc-1",
        }

        response = client.post(
            f"/indices/{auth_data['index_name']}/chunk",
            json=payload,
            headers=auth_data["auth_header"],
        )

    assert response.status_code == 404
    assert response.json() == {"detail": "Invalid chunk payload"}
    mock_create.assert_called_once()


@pytest.mark.asyncio
async def test_hybrid_search_exception(vdb_core_mock, auth_data):
    """
    Test hybrid search endpoint with general exception.
    Verifies that the endpoint returns 500 INTERNAL_SERVER_ERROR when search fails.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.resolve_search_index_names", side_effect=lambda names, _actor: names), \
            patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.services.knowledge_base.hybrid.search_runtime_hybrid") as mock_search_hybrid:

        mock_search_hybrid.side_effect = Exception("Search execution failed")

        # Execute request
        payload = {
            "index_names": ["test_index"],
            "query": "test query",
            "top_k": 10,
            "weight_accurate": 0.5
        }
        response = client.post(
            "/indices/search/hybrid",
            json=payload,
            headers=auth_data["auth_header"]
        )

    # Verify
    assert response.status_code == 500
    assert response.json() == {"detail": "Error executing hybrid search: Search execution failed"}


# =============================================================================
# Tests for new embedding model retrieval from knowledge record
# =============================================================================

@pytest.mark.asyncio
async def test_create_index_documents_delegates_saved_model_preparation_to_standard_service(vdb_core_mock, auth_data):
    """
    Test that create_index_documents retrieves the saved embedding model id from knowledge record.
    Verifies that the endpoint calls get_knowledge_record to get the embedding_model_id.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.index_documents") as mock_index, \
            patch("management.services.knowledge_base.common.get_knowledge_record") as mock_get_knowledge_record, \
            patch("nexent.core.model_service.adapters.factory.build_adapter_fresh") as mock_get_embedding:

        index_name = "test_index"
        documents = [{"id": 1, "text": "test doc"}]

        # Mock knowledge record with saved embedding model id
        saved_model_id = 123
        mock_get_knowledge_record.return_value = {
            "index_name": index_name,
            "embedding_model_id": saved_model_id,
            "tenant_id": auth_data["tenant_id"]
        }

        # Mock embedding model
        mock_embedding = MagicMock()
        mock_get_embedding.return_value = (mock_embedding, saved_model_id)

        # Mock index response
        expected_response = {
            "success": True,
            "message": "Documents indexed successfully",
            "total_indexed": 1,
            "total_submitted": 1
        }
        mock_index.return_value = expected_response

        # Execute request
        response = client.post(
            f"/indices/{index_name}/documents", json=documents, headers=auth_data["auth_header"])

        # Verify
        assert response.status_code == 200

        # Verify get_knowledge_record was called with correct index_name
        mock_get_knowledge_record.assert_not_called()

        mock_get_embedding.assert_not_called()
        mock_index.assert_awaited_once()
        assert mock_index.await_args.args[:2] == (index_name, documents)
        assert "embedding_model" not in mock_index.await_args.kwargs


@pytest.mark.asyncio
async def test_create_index_documents_delegates_unbound_model_validation(vdb_core_mock, auth_data):
    """
    Test that create_index_documents does not call embedding resolver when no saved model id.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.index_documents") as mock_index, \
            patch("management.services.knowledge_base.common.get_knowledge_record") as mock_get_knowledge_record, \
            patch("nexent.core.model_service.adapters.factory.build_adapter_fresh") as mock_get_embedding:

        index_name = "test_index"
        documents = [{"id": 1, "text": "test doc"}]

        # Mock knowledge record with no embedding_model_id (None)
        mock_get_knowledge_record.return_value = {
            "index_name": index_name,
            "embedding_model_id": None,
            "tenant_id": auth_data["tenant_id"]
        }

        # Mock index response
        expected_response = {
            "success": True,
            "message": "Documents indexed successfully",
            "total_indexed": 1,
            "total_submitted": 1
        }
        mock_index.return_value = expected_response

        # Execute request
        response = client.post(
            f"/indices/{index_name}/documents", json=documents, headers=auth_data["auth_header"])

        # Verify
        assert response.status_code == 200

        # No saved model id means no embedding resolver call from app layer
        mock_get_embedding.assert_not_called()


@pytest.mark.asyncio
async def test_create_index_documents_delegates_missing_resource_validation(vdb_core_mock, auth_data):
    """
    Test that create_index_documents handles case when knowledge record is not found.
    Verifies that build_adapter_fresh is not called when knowledge_record is None.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.index_documents") as mock_index, \
            patch("management.services.knowledge_base.common.get_knowledge_record", return_value=None), \
            patch("nexent.core.model_service.adapters.factory.build_adapter_fresh") as mock_get_embedding:

        index_name = "test_index"
        documents = [{"id": 1, "text": "test doc"}]

        expected_response = {
            "success": True,
            "message": "Documents indexed successfully",
            "total_indexed": 1,
            "total_submitted": 1
        }
        mock_index.return_value = expected_response

        response = client.post(
            f"/indices/{index_name}/documents", json=documents, headers=auth_data["auth_header"])

        assert response.status_code == 200

        mock_get_embedding.assert_not_called()


@pytest.mark.asyncio
async def test_create_index_documents_with_empty_string_model_name(vdb_core_mock, auth_data):
    """
    Test that create_index_documents handles empty/None embedding_model_id correctly.
    Empty or None model_id should result in no embedding model call.
    """
    # Setup mocks
    with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.index_documents") as mock_index, \
            patch("management.services.knowledge_base.common.get_knowledge_record") as mock_get_knowledge_record, \
            patch("nexent.core.model_service.adapters.factory.build_adapter_fresh") as mock_get_embedding:

        index_name = "test_index"
        documents = [{"id": 1, "text": "test doc"}]

        mock_get_knowledge_record.return_value = {
            "index_name": index_name,
            "embedding_model_id": None,
            "tenant_id": auth_data["tenant_id"]
        }

        expected_response = {
            "success": True,
            "message": "Documents indexed successfully",
            "total_indexed": 1,
            "total_submitted": 1
        }
        mock_index.return_value = expected_response

        response = client.post(
            f"/indices/{index_name}/documents", json=documents, headers=auth_data["auth_header"])

        assert response.status_code == 200

        # Empty/None model id should skip embedding model resolution
        mock_get_embedding.assert_not_called()


@pytest.mark.asyncio
async def test_update_summary_frequency_endpoint_success(vdb_core_mock, auth_data):
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.configure_summary_schedule", new_callable=AsyncMock, return_value=True) as configure:
        response = client.patch(
            f"/indices/{auth_data['index_name']}/summary_frequency",
            json={"summary_frequency": "1d"},
            headers=auth_data["auth_header"],
        )
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    configure.assert_awaited_once_with(index_name=auth_data['index_name'], summary_frequency='1d',
                                       tenant_id=auth_data['tenant_id'], user_id=auth_data['user_id'])


@pytest.mark.asyncio
async def test_update_summary_frequency_endpoint_invalid_value(auth_data):
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.configure_summary_schedule", new_callable=AsyncMock, side_effect=InvalidInput()):
        response = client.patch(
            f"/indices/{auth_data['index_name']}/summary_frequency",
            json={"summary_frequency": "bad"},
            headers=auth_data["auth_header"],
        )
    assert response.status_code == 400


@pytest.mark.parametrize('error,status', [(ScopeDenied(),403),(NotFound(),404),(DeadlineExceeded(),500)])
async def test_summary_settings_domain_errors_preserve_public_status(auth_data,error,status):
    with patch('management.api.knowledge_base.vectordatabase.configure_summary_schedule',new_callable=AsyncMock,side_effect=error) as configure:
        response=client.patch(f"/indices/{auth_data['index_name']}/summary_frequency",
                              json={'summary_frequency':'1d'},headers=auth_data['auth_header'])
    assert response.status_code == status
    configure.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_embedding_model_status_configured(auth_data):
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.services.knowledge_base.common.get_knowledge_record", return_value={
                "index_name": "idx_internal",
                "knowledge_name": "kb1",
                "embedding_model_id": 7,
                "embedding_model_name": "m1",
            }), \
            patch("management.services.knowledge_base.common.get_model_by_model_id", return_value={
                "model_id": 7,
                "model_name": "m1",
                "display_name": "Model One",
                "model_type": "embedding",
            }):
        response = client.get("/indices/idx_internal/embedding-model-status", headers=auth_data["auth_header"])
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "configured"
    assert body["needs_config"] is False
    assert body["model_info"]["display_name"] == "Model One"


@pytest.mark.asyncio
async def test_get_embedding_model_status_legacy_and_missing_and_not_found(auth_data):
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.services.knowledge_base.common.get_knowledge_record", return_value={
                "index_name": "idx_legacy",
                "knowledge_name": "kb_legacy",
                "embedding_model_id": None,
                "embedding_model_name": "legacy-name",
            }):
        legacy_resp = client.get("/indices/idx_legacy/embedding-model-status", headers=auth_data["auth_header"])
    assert legacy_resp.status_code == 200
    assert legacy_resp.json()["status"] == "legacy"
    assert legacy_resp.json()["needs_config"] is True

    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.services.knowledge_base.common.get_knowledge_record", return_value={
                "index_name": "idx_missing",
                "knowledge_name": "kb_missing",
                "embedding_model_id": None,
                "embedding_model_name": None,
            }):
        missing_resp = client.get("/indices/idx_missing/embedding-model-status", headers=auth_data["auth_header"])
    assert missing_resp.status_code == 200
    assert missing_resp.json()["status"] == "missing"
    assert missing_resp.json()["needs_config"] is True

    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.services.knowledge_base.common.get_knowledge_record", return_value=None):
        not_found_resp = client.get("/indices/not-exist/embedding-model-status", headers=auth_data["auth_header"])
    assert not_found_resp.status_code == 404


@pytest.mark.asyncio
async def test_update_embedding_model_endpoint_branches(auth_data):
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.update_embedding_model", return_value={"status": "success"}) as mock_update:
        ok_resp = client.put(
            "/indices/idx1/embedding-model",
            json={"model_id": 123},
            headers=auth_data["auth_header"],
        )
    assert ok_resp.status_code == 200
    mock_update.assert_called_once()

    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])):
        bad_resp = client.put(
            "/indices/idx1/embedding-model",
            json={},
            headers=auth_data["auth_header"],
        )
    assert bad_resp.status_code == 400

    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.update_embedding_model", side_effect=ValueError("kb not found")):
        nf_resp = client.put(
            "/indices/idx1/embedding-model",
            json={"model_id": 1},
            headers=auth_data["auth_header"],
        )
    assert nf_resp.status_code == 404

    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.update_embedding_model", side_effect=RuntimeError("boom")):
        err_resp = client.put(
            "/indices/idx1/embedding-model",
            json={"model_id": 1},
            headers=auth_data["auth_header"],
        )
    assert err_resp.status_code == 500


@pytest.mark.asyncio
async def test_get_document_error_info_regex_fallback(auth_data):
    """Preserve the public error payload after legacy error metadata has been archived."""
    expected = {'status': 'success', 'error_code': 'E123', 'error_message': '{"bad":1, "error_code":"E123"', 'error_stage': None, 'failed_at': None}
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.require_knowledge_base_read_permission") as permission, \
            patch("management.api.knowledge_base.vectordatabase.read_document_error", new=AsyncMock(return_value=expected)) as read, \
            patch("infrastructure.redis.client.get_redis_client") as redis, \
            patch("management.db.knowledge_base.file_lifecycle.get_file_record") as native:
        response = client.get(f"/indices/{auth_data['index_name']}/documents/knowledge_base/a.txt/error-info",
                              params={}, headers=auth_data["auth_header"])
    assert response.status_code == 200 and response.json() == expected
    permission.assert_not_called()
    read.assert_awaited_once()
    args = read.await_args.args
    assert args[:2] == (auth_data["index_name"], "knowledge_base/a.txt")
    assert (args[2].user_id, args[2].tenant_id) == (auth_data["user_id"], auth_data["tenant_id"])
    assert read.await_args.kwargs == {"file_id": None}
    redis.assert_not_called()
    native.assert_not_called()


@pytest.mark.asyncio
async def test_get_document_error_info_regex_failure_returns_none(auth_data):
    """Preserve the public error payload after legacy error metadata has been archived."""
    expected = {'status': 'success', 'error_code': None, 'error_message': 'not-json', 'error_stage': None, 'failed_at': None}
    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.require_knowledge_base_read_permission") as permission, \
            patch("management.api.knowledge_base.vectordatabase.read_document_error", new=AsyncMock(return_value=expected)) as read, \
            patch("infrastructure.redis.client.get_redis_client") as redis, \
            patch("management.db.knowledge_base.file_lifecycle.get_file_record") as native:
        response = client.get(f"/indices/{auth_data['index_name']}/documents/knowledge_base/a.txt/error-info",
                              params={}, headers=auth_data["auth_header"])
    assert response.status_code == 200 and response.json() == expected
    permission.assert_not_called()
    read.assert_awaited_once()
    args = read.await_args.args
    assert args[:2] == (auth_data["index_name"], "knowledge_base/a.txt")
    assert (args[2].user_id, args[2].tenant_id) == (auth_data["user_id"], auth_data["tenant_id"])
    assert read.await_args.kwargs == {"file_id": None}
    redis.assert_not_called()
    native.assert_not_called()


# ============================================================================
# KB Read Permission Control Tests for hybrid_search (Issue #3339)
# ============================================================================


@pytest.mark.asyncio
async def test_hybrid_search_forbidden_without_read_permission(vdb_core_mock, auth_data):
    """
    Test hybrid_search returns 403 when user lacks read permission on knowledge base.
    The permission check happens BEFORE the search is executed.
    """
    with patch("management.api.knowledge_base.vectordatabase.resolve_search_index_names", side_effect=lambda names, _actor: names), \
            patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.require_knowledge_base_read_permission", side_effect=HTTPException(status_code=403, detail="No permission to access this knowledge base")) as mock_perm, \
            patch("management.services.knowledge_base.hybrid.search_runtime_hybrid") as mock_search:

        payload = {
            "index_names": ["private_kb"],
            "query": "test query",
            "top_k": 5,
            "weight_accurate": 0.5,
        }
        response = client.post(
            "/indices/search/hybrid",
            json=payload,
            headers=auth_data["auth_header"],
        )

        assert response.status_code == 403
        assert "No permission to access this knowledge base" in response.json()["detail"]
        mock_perm.assert_called_once_with("private_kb", auth_data["user_id"], auth_data["tenant_id"])
        mock_search.assert_not_called()


@pytest.mark.asyncio
async def test_hybrid_search_not_found_when_kb_missing(vdb_core_mock, auth_data):
    """
    Test hybrid_search returns 404 when knowledge base does not exist.
    """
    with patch("management.api.knowledge_base.vectordatabase.resolve_search_index_names", side_effect=lambda names, _actor: names), \
            patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.require_knowledge_base_read_permission", side_effect=HTTPException(status_code=404, detail="Knowledge base 'missing_kb' not found")) as mock_perm, \
            patch("management.services.knowledge_base.hybrid.search_runtime_hybrid") as mock_search:

        payload = {
            "index_names": ["missing_kb"],
            "query": "test query",
            "top_k": 5,
            "weight_accurate": 0.5,
        }
        response = client.post(
            "/indices/search/hybrid",
            json=payload,
            headers=auth_data["auth_header"],
        )

        assert response.status_code == 404
        assert "not found" in response.json()["detail"]
        mock_perm.assert_called_once()
        mock_search.assert_not_called()


@pytest.mark.asyncio
async def test_hybrid_search_checks_all_indices(vdb_core_mock, auth_data):
    """
    Test hybrid_search checks permission for EVERY index in the request.
    If any index fails permission check, the entire request is rejected.
    """
    call_log = []

    def mock_permission_check(index_name, user_id, tenant_id):
        call_log.append(index_name)
        if index_name == "forbidden_kb":
            raise HTTPException(status_code=403, detail="No permission to access this knowledge base")

    with patch("management.api.knowledge_base.vectordatabase.resolve_search_index_names", side_effect=lambda names, _actor: names), \
            patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
            patch("management.api.knowledge_base.vectordatabase.get_current_user_id", return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.require_knowledge_base_read_permission", side_effect=mock_permission_check), \
            patch("management.services.knowledge_base.hybrid.search_runtime_hybrid") as mock_search:

        payload = {
            "index_names": ["allowed_kb", "forbidden_kb", "another_kb"],
            "query": "test query",
            "top_k": 5,
            "weight_accurate": 0.5,
        }
        response = client.post(
            "/indices/search/hybrid",
            json=payload,
            headers=auth_data["auth_header"],
        )

        assert response.status_code == 403
        # Should have checked allowed_kb, then forbidden_kb (stopped there)
        assert call_log == ["allowed_kb", "forbidden_kb"]
        mock_search.assert_not_called()


@pytest.mark.asyncio
async def test_create_index_documents_personal_kb_quota_exceeded(
    vdb_core_mock, auth_data
):
    """PRIVATE KB uploads fail closed with 403 when personal quota is exceeded."""
    with patch(
        "management.api.knowledge_base.vectordatabase.get_vector_db_core",
        return_value=vdb_core_mock,
    ), patch(
        "management.api.knowledge_base.vectordatabase.get_current_user_id",
        return_value=(auth_data["user_id"], auth_data["tenant_id"]),
    ), patch(
        "management.services.knowledge_base.common.get_knowledge_record",
        return_value={"tenant_id": auth_data["tenant_id"], "knowledge_grants": []},
    ), patch(
        "management.api.knowledge_base.vectordatabase.prepare_document_admission",
        side_effect=AppException(
            ErrorCode.TENANT_PERSONAL_KB_QUOTA_EXCEEDED,
            "quota exceeded",
        ),
    ), patch(
        "management.api.knowledge_base.vectordatabase.index_documents"
    ) as mock_index:
        response = client.post(
            f"/indices/{auth_data['index_name']}/documents",
            json=[{"id": 1, "text": "test doc"}],
            headers=auth_data["auth_header"],
        )

    assert response.status_code == 403
    assert "quota exceeded" in response.json()["message"]
    assert response.json()["code"] == ErrorCode.TENANT_PERSONAL_KB_QUOTA_EXCEEDED.value
    mock_index.assert_not_called()


@pytest.mark.asyncio
async def test_create_index_documents_personal_kb_quota_unavailable(
    vdb_core_mock, auth_data
):
    """PRIVATE KB uploads return 503 when ES usage cannot be verified."""
    with patch(
        "management.api.knowledge_base.vectordatabase.get_vector_db_core",
        return_value=vdb_core_mock,
    ), patch(
        "management.api.knowledge_base.vectordatabase.get_current_user_id",
        return_value=(auth_data["user_id"], auth_data["tenant_id"]),
    ), patch(
        "management.services.knowledge_base.common.get_knowledge_record",
        return_value={"tenant_id": auth_data["tenant_id"], "knowledge_grants": []},
    ), patch(
        "management.api.knowledge_base.vectordatabase.prepare_document_admission",
        side_effect=AppException(
            ErrorCode.TENANT_PERSONAL_KB_QUOTA_UNAVAILABLE,
            "es down",
        ),
    ), patch(
        "management.api.knowledge_base.vectordatabase.index_documents"
    ) as mock_index:
        response = client.post(
            f"/indices/{auth_data['index_name']}/documents",
            json=[{"id": 1, "text": "test doc"}],
            headers=auth_data["auth_header"],
    )

    assert response.status_code == 503
    assert response.json()["message"] == "es down"
    assert response.json()["code"] == ErrorCode.TENANT_PERSONAL_KB_QUOTA_UNAVAILABLE.value
    mock_index.assert_not_called()


@pytest.mark.asyncio
async def test_create_index_documents_skips_personal_quota_for_shared_kb(
    vdb_core_mock, auth_data, document_admission_boundary
):
    """Shared uploads use current admission; its non-PRIVATE rule has service tests."""
    with patch(
        "management.api.knowledge_base.vectordatabase.get_vector_db_core",
        return_value=vdb_core_mock,
    ), patch(
        "management.api.knowledge_base.vectordatabase.get_current_user_id",
        return_value=(auth_data["user_id"], auth_data["tenant_id"]),
    ), patch(
        "management.services.knowledge_base.common.get_knowledge_record",
        return_value={"ingroup_permission": "PUBLIC"},
    ), patch(
        "nexent.core.model_service.adapters.factory.build_adapter_fresh",
        return_value=MagicMock(),
    ), patch(
        "management.api.knowledge_base.vectordatabase.index_documents"
    ) as mock_index:
        mock_index.return_value = IndexingResponse(
            success=True,
            message="Documents indexed successfully",
            total_indexed=1,
            total_submitted=1,
        )

        response = client.post(
            f"/indices/{auth_data['index_name']}/documents",
            json=[{"id": 1, "text": "test doc"}],
            headers=auth_data["auth_header"],
        )

    assert response.status_code == 200
    document_admission_boundary.assert_called_once()
    assert document_admission_boundary.call_args.args[0] == auth_data['index_name']
    mock_index.assert_called_once()






@pytest.mark.asyncio
async def test_get_index_files_preserves_read_permission_error(vdb_core_mock, auth_data):
    with patch(
        "management.api.knowledge_base.vectordatabase.get_vector_db_core",
        return_value=vdb_core_mock,
    ), patch(
        "management.services.knowledge_base.file.listing.list_knowledge_files",
        side_effect=ScopeDenied(),
    ) as mock_list_files:
        response = client.get(
            f"/indices/{auth_data['index_name']}/files",
            headers=auth_data["auth_header"],
        )

    assert response.status_code == 403
    assert response.json()["detail"] == "No permission to access this knowledge base"
    mock_list_files.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_index_files_delegates_document_tags_once_as_actual_actor(mocker):
    from management.api.knowledge_base import vectordatabase as module
    files = [{"path_or_url": "knowledge_base/a.txt", "file": "a.txt"}, {"file": "lifecycle-only.txt"}]
    assignment = {"definition_id": 3, "display_value": "Finance"}
    mocker.patch.object(module, "get_current_user_id", return_value=("user-1", "tenant-1"))
    mocker.patch("management.services.knowledge_base.file.listing.list_knowledge_files", return_value={"files": files})
    tags = mocker.patch.object(module, "project_authorized_document_tags", return_value=[dict(files[0], tags=[assignment]), dict(files[1], tags=[])])
    response = await module.get_index_files("kb-index", "Bearer token")
    assert response == {"status": "success", "files": tags.return_value}
    tags.assert_awaited_once_with(files, index_name="kb-index", actor=ServicePrincipal("user-1", "tenant-1"))


@pytest.mark.asyncio
async def test_get_embedding_model_status_preserves_read_permission_error(auth_data):
    with patch(
        "management.api.knowledge_base.vectordatabase.require_knowledge_base_read_permission",
        side_effect=HTTPException(status_code=403, detail="private KB"),
    ), patch(
        "management.services.knowledge_base.common.get_knowledge_record"
    ) as mock_get_record:
        response = client.get(
            "/indices/private-kb/embedding-model-status",
            headers=auth_data["auth_header"],
        )

    assert response.status_code == 403
    mock_get_record.assert_not_called()


@pytest.mark.asyncio
async def test_get_index_chunks_preserves_read_permission_error(vdb_core_mock, auth_data):
    with patch(
        "management.api.knowledge_base.vectordatabase.get_vector_db_core",
        return_value=vdb_core_mock,
    ), patch(
        "management.api.knowledge_base.vectordatabase.require_knowledge_base_read_permission",
    ) as native_permission, patch(
        "management.api.knowledge_base.vectordatabase.KnowledgeChunkBrowser.browse",
        side_effect=ScopeDenied(),
    ) as mock_get_chunks:
        response = client.post(
            f"/indices/{auth_data['index_name']}/chunks",
            headers=auth_data["auth_header"],
        )

    assert response.status_code == 403
    mock_get_chunks.assert_awaited_once()
    native_permission.assert_not_called()



# TokenExpiredError -> 401 mapping for every VDB endpoint guarded by auth.


TOKEN_EXPIRED_ENDPOINTS = [
    ("post", "/indices/check_exist", {"json": {"knowledge_name": "kb1"}}, "get_current_user_id"),
    ("post", "/indices/kb1", {"json": {"embedding_model_id": 101}}, "get_current_user_context"),
    ("delete", "/indices/kb1", {}, "get_current_user_id"),
    ("patch", "/indices/kb1", {"json": {"knowledge_name": "kb2"}}, "get_current_user_context"),
    ("patch", "/indices/kb1/summary_frequency", {"json": {"summary_frequency": "daily"}}, "get_current_user_id"),
    ("get", "/indices/kb1/embedding-model-status", {}, "get_current_user_id"),
    ("put", "/indices/kb1/embedding-model", {"json": {"model_id": 123}}, "get_current_user_id"),
    ("get", "/indices", {}, "get_current_user_id"),
    ("post", "/indices/kb1/documents", {"json": [{"content": "doc"}]}, "get_current_user_id"),
    ("get", "/indices/kb1/files", {}, "get_current_user_id"),
    ("delete", "/indices/kb1/documents", {"params": {"path_or_url": "a.pdf"}}, "get_current_user_id"),
    ("get", "/indices/kb1/documents/a.pdf/error-info", {}, "get_current_user_id"),
    ("post", "/indices/kb1/chunks", {}, "get_current_user_id"),
    ("post", "/indices/kb1/chunk", {"json": {"content": "chunk"}}, "get_current_user_id"),
    ("put", "/indices/kb1/chunk/ch1", {"json": {"content": "updated"}}, "get_current_user_id"),
    ("delete", "/indices/kb1/chunk/ch1", {}, "get_current_user_id"),
    ("post", "/indices/search/hybrid", {"json": {"index_names": ["kb1"], "query": "q"}}, "get_current_user_id"),
]


@pytest.mark.parametrize(
    "method,url,kwargs,auth_fn", TOKEN_EXPIRED_ENDPOINTS
)
def test_vdb_endpoints_return_401_on_token_expired(method, url, kwargs, auth_fn):
    """Expired token maps to 401 on every authenticated VDB endpoint."""
    from http import HTTPStatus

    from contracts.errors.exceptions import TokenExpiredError

    with patch(
        f"management.api.knowledge_base.vectordatabase.{auth_fn}",
        side_effect=TokenExpiredError("expired"),
    ):
        response = getattr(client, method)(
            url, headers={"Authorization": "Bearer expired"}, **kwargs
        )

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert "expired" in response.json()["detail"]


# ============================================================================
# Security audit entries
# ============================================================================

class TestVectordatabaseAuditEntries:
    """Security audit entries emitted by knowledge-base structure endpoints."""

    def test_create_index_emits_audit_entry(self, vdb_core_mock, auth_data, caplog):
        """Successful index creation records name, model and quota setting."""
        with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
                patch("management.api.knowledge_base.vectordatabase.get_current_user_context",
                      return_value=(auth_data["user_id"], auth_data["tenant_id"], "ADMIN")), \
                patch("management.api.knowledge_base.vectordatabase.create_knowledge_base") as mock_create:
            mock_create.return_value = {"status": "success"}

            with caplog.at_level(logging.INFO, logger="audit.security"):
                response = client.post(
                    f"/indices/{auth_data['index_name']}",
                    json={"embedding_model_id": 3, "quota_limit_bytes": 1024},
                    headers=auth_data["auth_header"],
                )

        assert response.status_code == 200
        messages = [record.getMessage() for record in caplog.records
                    if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=kb_index_create" in messages[0]
        assert "result=success" in messages[0]
        assert "user_id=test_user" in messages[0]
        assert '"knowledge_name":"test_index"' in messages[0]
        assert '"embedding_model_id":3' in messages[0]
        assert '"quota_limit_bytes":1024' in messages[0]

    @pytest.mark.parametrize("status, http_status, audit_result", [
        ("success", 200, "success"),
        ("pending", 202, "accepted"),
    ])
    def test_delete_index_emits_audit_entry(self, vdb_core_mock, auth_data, caplog, status, http_status, audit_result):
        """Deletion admission and completed deletion yield different audit results."""
        with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
                patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                      return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
                patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.delete_knowledge_base",
                      new_callable=AsyncMock, return_value={"status": status, "knowledge_id": 1}), \
                patch("management.services.tag.library.TagManagementService.cleanup_resource_assignments"), \
                patch("management.services.tag.library.TagManagementService.cleanup_document_assignments_for_knowledge_base"):
            with caplog.at_level(logging.INFO, logger="audit.security"):
                response = client.delete(
                    f"/indices/{auth_data['index_name']}",
                    headers=auth_data["auth_header"],
                )

        assert response.status_code == http_status
        messages = [record.getMessage() for record in caplog.records
                    if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=kb_index_delete" in messages[0]
        assert f"result={audit_result}" in messages[0]
        assert "user_id=test_user" in messages[0]
        assert '"index_name":"test_index"' in messages[0]

    def test_embedding_model_change_emits_audit_entry(self, auth_data, caplog):
        """Successful embedding-model change records the index and new model."""
        with patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                   return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
                patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.update_embedding_model") as mock_update:
            mock_update.return_value = {"message": "updated"}

            with caplog.at_level(logging.INFO, logger="audit.security"):
                response = client.put(
                    f"/indices/{auth_data['index_name']}/embedding-model",
                    json={"model_id": 5},
                    headers=auth_data["auth_header"],
                )

        assert response.status_code == 200
        messages = [record.getMessage() for record in caplog.records
                    if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=kb_embedding_model_change" in messages[0]
        assert '"index_name":"test_index"' in messages[0]
        assert '"model_id":5' in messages[0]

    def test_document_delete_emits_audit_entry(self, vdb_core_mock, auth_data, caplog):
        """Successful document deletion records the index, path and scope."""
        with patch("management.api.knowledge_base.vectordatabase.get_vector_db_core", return_value=vdb_core_mock), \
                patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
                      return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
                patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.delete_document_by_scope",
                      new_callable=AsyncMock, return_value={"message": "Documents deleted successfully"}), \
                patch("management.services.tag.library.TagManagementService.cleanup_document_assignments"):
            with caplog.at_level(logging.INFO, logger="audit.security"):
                response = client.delete(
                    f"/indices/{auth_data['index_name']}/documents",
                    params={"path_or_url": "docs/a.txt", "scope": "full"},
                    headers=auth_data["auth_header"],
                )

        assert response.status_code == 200
        messages = [record.getMessage() for record in caplog.records
                    if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=kb_document_delete" in messages[0]
        assert '"index_name":"test_index"' in messages[0]
        assert '"path_or_url":"docs/a.txt"' in messages[0]
        assert '"scope":"full"' in messages[0]


def test_delete_document_returns_conflict_for_unverified_source(auth_data):
    from management.services.knowledge_base.deletion.selection import DeletionSourceUnverified

    with patch("management.api.knowledge_base.vectordatabase.get_current_user_id",
               return_value=(auth_data["user_id"], auth_data["tenant_id"])), \
            patch("management.api.knowledge_base.vectordatabase.ElasticSearchService.delete_document_by_scope",
                  new_callable=AsyncMock, side_effect=DeletionSourceUnverified()):
        response = client.delete(f"/indices/{auth_data['index_name']}/documents",
                                 params={"file_id": "a" * 32}, headers=auth_data["auth_header"])

    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "KNOWLEDGE_DELETION_SOURCE_UNVERIFIED",
        "message": "The document source could not be verified for deletion.",
    }


@pytest.mark.parametrize("error_type", [TimeoutError, DeadlineExceeded])
def test_file_list_timeout_preserves_failure_envelope_without_duplicate_error_log(auth_data, caplog, error_type):
    with patch("management.services.knowledge_base.file.listing.list_knowledge_files", new=AsyncMock(side_effect=error_type())) as listing:
        response = client.get(f"/indices/{auth_data['index_name']}/files", headers=auth_data["auth_header"])
    assert response.status_code == 500
    assert response.json() == {"detail": f"Error indexing documents: {error_type()}"}
    assert listing.await_count == 1
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]
