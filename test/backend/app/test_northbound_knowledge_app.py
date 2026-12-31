# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for northbound_knowledge_app ASSET_OWNER-scoped endpoints.
"""

from test.common.contract_stubs import install_shared_contract_stub
from test.common.contract_stubs import install_business_constant_stubs, install_business_contract_stubs
import os
import sys
import types
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

current_dir = os.path.dirname(os.path.abspath(__file__))
backend_dir = os.path.abspath(os.path.join(current_dir, "../../../backend"))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

# ---------------------------------------------------------------------------
# Stub services package (mirrors test_northbound_base_app.py)
# ---------------------------------------------------------------------------
services_pkg = types.ModuleType("services")
services_pkg.__path__ = [os.path.join(backend_dir, "services")]
sys.modules["services"] = services_pkg


@dataclass
class NorthboundContext:
    request_id: str
    tenant_id: str
    user_id: str
    authorization: str
    token_id: int = 0


northbound_service_module = types.ModuleType("management.services.northbound.service")
northbound_service_module.NorthboundContext = NorthboundContext
northbound_service_module.search_hybrid_for_northbound = AsyncMock()
northbound_service_module.get_conversation_history = MagicMock()
northbound_service_module.list_conversations = MagicMock()
northbound_service_module.resume_streaming_chat = AsyncMock()
northbound_service_module.start_streaming_chat = MagicMock()
northbound_service_module.stop_chat = MagicMock()
northbound_service_module.get_agent_info_list = MagicMock()
northbound_service_module.get_agent_info_by_name_for_northbound = MagicMock()
northbound_service_module.get_agent_knowledge_bases_for_northbound = MagicMock()
northbound_service_module.generate_conversation_title = MagicMock()
northbound_service_module.list_configured_models = MagicMock()
northbound_service_module.update_conversation_title = MagicMock()
northbound_service_module.upload_files_for_northbound = MagicMock()
northbound_service_module.list_knowledge_chunks_for_northbound = AsyncMock(return_value={"chunks": [{"id": "c1", "content": "hello"}], "total": 1})
northbound_service_module.list_knowledge_files_for_northbound = AsyncMock(return_value={"files": []})
northbound_service_module.list_knowledge_indices_for_northbound = AsyncMock(return_value={"indices": ["kb1"]})
northbound_service_module.process_uploaded_knowledge_for_northbound = AsyncMock()
northbound_service_module.delete_knowledge_document_for_northbound = AsyncMock()
northbound_service_module.delete_knowledge_base_for_northbound = AsyncMock()
northbound_service_module.create_knowledge_base_for_northbound = AsyncMock(side_effect=lambda **kw: {"index_name": kw["knowledge_name"]})
sys.modules["management.services.northbound.service"] = northbound_service_module

file_mgmt_module = types.ModuleType("management.services.file.service")
file_mgmt_module.upload_files_impl = AsyncMock()
file_mgmt_module.get_file_url_impl = AsyncMock()
file_mgmt_module.get_file_stream_impl = AsyncMock()
file_mgmt_module.check_file_access = MagicMock(return_value=True)
sys.modules["management.services.file.service"] = file_mgmt_module


vectordb_service_module = types.ModuleType("management.services.knowledge_base.service")


class KnowledgeBaseNeedsModelConfigError(Exception):
    def __init__(self, index_name: str, message: str = None):
        self.index_name = index_name
        self.message = message or (
            f"Knowledge base '{index_name}' needs an embedding model to be configured"
        )
        super().__init__(self.message)


class _ElasticSearchServiceStub:
    @staticmethod
    def list_indices(*args, **kwargs):
        return {"indices": ["kb1"]}

    @staticmethod
    def get_index_chunks(*args, **kwargs):
        return {"chunks": [{"id": "c1", "content": "hello"}], "total": 1}

    @staticmethod
    def search_hybrid(*args, **kwargs):
        return {
            "results": [{"title": "Doc1", "content": "Content1", "score": 0.9}],
            "total": 1,
        }

    @staticmethod
    async def delete_document_by_scope(index_name, path_or_url, scope, *, requested_by, tenant_id):
        return {
            "status": "success",
            "message": "Documents deleted successfully",
            "scope": scope,
            "deleted_es_count": 1,
        }

    @staticmethod
    def create_knowledge_base(*args, **kwargs):
        return {"index_name": kwargs["knowledge_name"]}

    @staticmethod
    async def list_files(*args, **kwargs):
        return {"files": []}


vectordb_service_module.ElasticSearchService = _ElasticSearchServiceStub
vectordb_service_module.KnowledgeBaseNeedsModelConfigError = (
    KnowledgeBaseNeedsModelConfigError
)
vectordb_service_module.get_vector_db_core = MagicMock()
sys.modules["management.services.knowledge_base.service"] = vectordb_service_module

database_pkg = types.ModuleType("database")
database_pkg.__path__ = [os.path.join(backend_dir, "database")]
sys.modules["database"] = database_pkg

knowledge_db_module = types.ModuleType("management.db.knowledge_base.repository")
knowledge_db_module.get_index_name_by_knowledge_name = MagicMock(
    side_effect=lambda name, tenant_id: f"resolved_{name}"
)
sys.modules["management.db.knowledge_base.repository"] = knowledge_db_module

consts_module = types.ModuleType("consts")
consts_module.__path__ = [os.path.join(backend_dir, "consts")]
sys.modules["consts"] = consts_module

consts_exceptions_module = types.ModuleType("contracts.errors.exceptions")
class AppException(Exception):
    def __init__(self, error_code, message=None, details=None):
        self.error_code = error_code
        self.message = message or str(error_code)
        self.details = details or {}
        super().__init__(self.message)

    @property
    def http_status(self):
        return 500

    def to_dict(self):
        return {
            "code": str(getattr(self.error_code, "value", self.error_code)),
            "message": self.message,
            "details": self.details or None,
        }


consts_exceptions_module.LimitExceededError = type("LimitExceededError", (Exception,), {})
consts_exceptions_module.UnauthorizedError = type("UnauthorizedError", (Exception,), {})
consts_exceptions_module.AppException = AppException
install_shared_contract_stub(consts_exceptions_module, 'exceptions')

from pydantic import BaseModel, Field  # noqa: E402


class HybridSearchRequest(BaseModel):
    query: str = Field(..., min_length=1)
    index_names: list[str] = Field(..., min_length=1)
    top_k: int = Field(10, ge=1, le=100)
    weight_accurate: float = Field(0.5, ge=0.0, le=1.0)


consts_model_module = types.ModuleType("contracts.agent.requests")
consts_model_module.ProcessParams = type(
    "ProcessParams",
    (),
    {"__init__": lambda self, **kwargs: None},
)
consts_model_module.HybridSearchRequest = HybridSearchRequest
install_business_contract_stubs(consts_model_module)

consts_const_module = types.ModuleType("contracts.constants.environment")
from contracts.constants import environment as real_environment

consts_const_module.__dict__.update(vars(real_environment))
consts_const_module.MINIO_ENDPOINT = "http://minio:9000"
consts_const_module.ASSET_OWNER_TENANT_ID = "asset_owner_tenant_id"


class VectorDatabaseType:
    ELASTICSEARCH = "elasticsearch"


consts_const_module.VectorDatabaseType = VectorDatabaseType
sys.modules["contracts.constants.environment"] = consts_const_module
install_business_constant_stubs(consts_const_module)

utils_auth_module = types.ModuleType("permission.authentication.session")
utils_auth_module.get_user_language = lambda request: "en"
utils_auth_module.generate_session_jwt = MagicMock(return_value="jwt-token")
sys.modules["permission.authentication.session"] = utils_auth_module

utils_fm_module = types.ModuleType("management.services.knowledge_base.ingestion.admission")
utils_fm_module.trigger_data_process = AsyncMock(return_value={"status": "ok"})
sys.modules["management.services.knowledge_base.ingestion.admission"] = utils_fm_module

northbound_app_module = types.ModuleType("management.api.northbound.routes")
northbound_app_module._get_northbound_context = AsyncMock()
sys.modules["permission.authentication.northbound"] = northbound_app_module
northbound_app_module.get_northbound_context = northbound_app_module._get_northbound_context

from management.api.file.http import ObjectStreamingResponse, _build_object_etag

file_management_app_module = types.ModuleType("management.api.file.http")
file_management_app_module.ObjectStreamingResponse = ObjectStreamingResponse
file_management_app_module._build_object_etag = _build_object_etag
file_management_app_module.build_storage_proxy_url = MagicMock()
file_management_app_module.build_content_disposition_header = MagicMock(
    return_value='attachment; filename="file.txt"'
)
sys.modules["management.api.file.http"] = file_management_app_module

# Other business handlers share the router but are outside this test boundary.
sys.modules["management.db.identity.user_tenant"] = MagicMock()
sys.modules["management.services.permission.api_keys"] = MagicMock()
sys.modules["web.server.security_audit"] = MagicMock()
sys.modules["management.services.a2a.service"] = MagicMock()
sys.modules["management.db.a2a.repository"] = MagicMock()

from management.api.northbound.routes import router
from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from contracts.errors.exceptions import AppException, LimitExceededError, UnauthorizedError

ASSET_CTX = NorthboundContext(
    request_id="req-1",
    tenant_id=ASSET_OWNER_TENANT_ID,
    user_id="ao_user",
    authorization="Bearer token",
)
REGULAR_CTX = NorthboundContext(
    request_id="req-2",
    tenant_id="regular_tenant",
    user_id="user1",
    authorization="Bearer token",
)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr("management.services.file.access.check_file_access", file_mgmt_module.check_file_access)
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


@pytest.fixture
def mock_northbound_context():
    with patch(
        "management.api.northbound.routes._get_northbound_context",
        new_callable=AsyncMock,
    ) as mock_ctx:
        yield mock_ctx


class TestRequireAssetOwnerContext:
    def test_non_asset_owner_tenant_returns_403(self, client, mock_northbound_context):
        mock_northbound_context.return_value = REGULAR_CTX
        response = client.get("/nb/v1/knowledge/indices")
        assert response.status_code == 403
        assert "asset administrators" in response.json()["detail"]


class TestGetListIndices:
    def test_success_for_asset_owner(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        response = client.get("/nb/v1/knowledge/indices")
        assert response.status_code == 200
        assert response.json()["indices"] == ["kb1"]

    def test_rate_limit_returns_429(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.list_knowledge_indices_for_northbound",
            side_effect=LimitExceededError("too many"),
        ):
            response = client.get("/nb/v1/knowledge/indices")
        assert response.status_code == 429

    def test_generic_error_returns_500(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.list_knowledge_indices_for_northbound",
            side_effect=RuntimeError("db down"),
        ):
            response = client.get("/nb/v1/knowledge/indices")
        assert response.status_code == 500
        assert "Error listing knowledge bases" in response.json()["detail"]


class TestCreateIndex:
    def test_creates_index_with_group_grants(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        grant = {"scope": "groups", "items": [{"group_id": 7, "action": "view"}]}
        with patch(
            "management.api.northbound.routes.create_knowledge_base_for_northbound",
            return_value={"index_name": "kb"},
        ) as create:
            response = client.post(
                "/nb/v1/knowledge/indices/kb",
                json={"embedding_model_id": 1, "grant": grant},
            )
        assert response.status_code == 200
        assert create.call_args.kwargs["grant"].model_dump(mode="json") == grant

    def test_rejects_invalid_grants_before_creating_index(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch("management.api.northbound.routes.create_knowledge_base_for_northbound") as create:
            response = client.post(
                "/nb/v1/knowledge/indices/kb",
                json={"embedding_model_id": 1, "grant": {"scope": "unknown", "items": []}},
            )
        assert response.status_code == 400
        create.assert_not_called()

    @pytest.mark.asyncio
    async def test_app_exception_is_propagated(self, mock_northbound_context):
        """Structured knowledge-limit errors must not be converted to generic errors."""
        from management.api.northbound.routes import create_new_index

        mock_northbound_context.return_value = ASSET_CTX
        app_exception = AppException("knowledge base limit reached")
        with patch(
            "management.api.northbound.routes._require_asset_owner_context",
            new_callable=AsyncMock,
            return_value=ASSET_CTX,
        ), patch(
            "management.api.northbound.routes.create_knowledge_base_for_northbound",
            side_effect=app_exception,
        ):
            with pytest.raises(AppException) as exc_info:
                await create_new_index(
                    request=MagicMock(),
                    index_name="kb1",
                    embedding_dim=768,
                    body={"embedding_model_id": 1},
                )

        assert exc_info.value is app_exception


class TestUploadFiles:
    def test_missing_file_field_returns_client_error(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        response = client.post(
            "/nb/v1/knowledge/file/upload",
            data={"index_name": "kb1"},
            files=[],
        )
        # FastAPI rejects missing required multipart file field before handler runs
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_empty_file_list_returns_400(self, mock_northbound_context):
        from management.api.northbound.routes import upload_files

        mock_northbound_context.return_value = ASSET_CTX
        request = MagicMock()
        with patch(
            "management.api.northbound.routes._require_asset_owner_context",
            new_callable=AsyncMock,
            return_value=ASSET_CTX,
        ):
            with pytest.raises(HTTPException) as exc_info:
                await upload_files(request=request, file=[], index_name="kb1")
        assert exc_info.value.status_code == 400

    @pytest.mark.asyncio
    async def test_app_exception_is_propagated(self, mock_northbound_context):
        """Structured upload errors must reach the global AppException handler unchanged."""
        from management.api.northbound.routes import upload_files

        mock_northbound_context.return_value = ASSET_CTX
        app_exception = AppException("knowledge file limit reached")
        request = MagicMock()
        upload = MagicMock()

        with patch(
            "management.api.northbound.routes._require_asset_owner_context",
            new_callable=AsyncMock,
            return_value=ASSET_CTX,
        ):
            file_mgmt_module.upload_files_impl.side_effect = app_exception
            try:
                with pytest.raises(AppException) as exc_info:
                    await upload_files(request=request, file=[upload], index_name="kb1")
            finally:
                file_mgmt_module.upload_files_impl.side_effect = None

        assert exc_info.value is app_exception

    def test_no_valid_uploads_returns_400(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        file_mgmt_module.upload_files_impl.return_value = (["err"], [], [])
        response = client.post(
            "/nb/v1/knowledge/file/upload",
            data={"index_name": "kb1"},
            files=[("file", ("test.txt", b"data", "text/plain"))],
        )
        assert response.status_code == 400
        assert "No valid files" in response.json()["detail"]


class TestGetStorageFile:
    def test_access_denied_returns_403(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        file_mgmt_module.check_file_access.return_value = False
        response = client.get("/nb/v1/knowledge/file/download/some/object")
        assert response.status_code == 403
        assert "permission" in response.json()["detail"].lower()
        file_mgmt_module.check_file_access.return_value = True


class TestDeleteDocuments:
    @pytest.mark.parametrize('denied', [True, False])
    def test_delete_permission_and_invalid_input_mapping(self, client, mock_northbound_context, denied):
        from nexent.storage.errors import ScopeDenied

        mock_northbound_context.return_value = ASSET_CTX
        with patch('management.api.northbound.routes.delete_knowledge_document_for_northbound',
                   new_callable=AsyncMock, side_effect=ScopeDenied() if denied else ValueError('Invalid scope')):
            response = client.delete('/nb/v1/knowledge/indices/kb1/documents', params={'path_or_url': 'key'})
        assert response.status_code == (403 if denied else 400)

    def test_delete_rejects_non_asset_tenant_before_service(self, client, mock_northbound_context):
        mock_northbound_context.return_value = REGULAR_CTX
        with patch('management.api.northbound.routes.delete_knowledge_document_for_northbound', new_callable=AsyncMock) as adapter:
            response = client.delete('/nb/v1/knowledge/indices/kb1/documents', params={'path_or_url': 'key'})
        assert response.status_code == 403
        adapter.assert_not_called()

    def test_full_delete_delegates_without_redis(self, client, mock_northbound_context):
        """Public route returns the service adapter result without legacy Redis access."""
        mock_northbound_context.return_value = ASSET_CTX
        expected = {"status": "success", "scope": "full", "deleted_es_count": 3}
        with patch("management.api.northbound.routes.delete_knowledge_document_for_northbound",
                   new_callable=AsyncMock, return_value=expected) as adapter, patch(
                   "infrastructure.redis.client.get_redis_client") as redis:
            response = client.delete("/nb/v1/knowledge/indices/kb1/documents",
                                     params={"path_or_url": "s3://bucket/key", "scope": "full"})
        assert response.status_code == 200 and response.json() == expected
        adapter.assert_awaited_once_with(ctx=ASSET_CTX, index_name="kb1", path_or_url="s3://bucket/key", scope="full")
        redis.assert_not_called()


class TestGetIndexChunks:
    def test_non_asset_owner_returns_403(self, client, mock_northbound_context):
        mock_northbound_context.return_value = REGULAR_CTX
        response = client.post("/nb/v1/knowledge/indices/kb1/chunks")
        assert response.status_code == 403
        assert "asset administrators" in response.json()["detail"]

    def test_success_for_asset_owner(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        response = client.post("/nb/v1/knowledge/indices/kb1/chunks")
        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 1
        assert body["chunks"][0]["id"] == "c1"

    def test_path_or_url_forbidden_returns_403(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        file_mgmt_module.check_file_access.return_value = False
        try:
            response = client.post(
                "/nb/v1/knowledge/indices/kb1/chunks",
                params={"path_or_url": "minio://path/doc.pdf"},
            )
            assert response.status_code == 403
            assert "permission" in response.json()["detail"].lower()
        finally:
            file_mgmt_module.check_file_access.return_value = True

    def test_rate_limit_returns_429(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.list_knowledge_chunks_for_northbound",
            side_effect=LimitExceededError("too many"),
        ):
            response = client.post("/nb/v1/knowledge/indices/kb1/chunks")
        assert response.status_code == 429

    def test_value_error_returns_404(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.list_knowledge_chunks_for_northbound",
            side_effect=ValueError("index not found"),
        ):
            response = client.post("/nb/v1/knowledge/indices/kb1/chunks")
        assert response.status_code == 404
        assert "index not found" in response.json()["detail"]

    def test_unauthorized_returns_401(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.list_knowledge_chunks_for_northbound",
            side_effect=UnauthorizedError("bad token"),
        ):
            response = client.post("/nb/v1/knowledge/indices/kb1/chunks")
        assert response.status_code == 401
        assert "bad token" in response.json()["detail"]

    def test_generic_error_returns_500(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.list_knowledge_chunks_for_northbound",
            side_effect=RuntimeError("es down"),
        ):
            response = client.post("/nb/v1/knowledge/indices/kb1/chunks")
        assert response.status_code == 500
        assert "Error getting chunks" in response.json()["detail"]


class TestHybridSearch:
    def test_non_asset_owner_returns_403(self, client, mock_northbound_context):
        mock_northbound_context.return_value = REGULAR_CTX
        response = client.post(
            "/nb/v1/knowledge/indices/search/hybrid",
            json={
                "query": "test",
                "index_names": ["kb1"],
            },
        )
        assert response.status_code == 403
        assert "asset administrators" in response.json()["detail"]

    def test_success_for_asset_owner(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.search_hybrid_for_northbound",
        ) as mock_search:
            mock_search.return_value = {
                "results": [{"title": "Doc1", "score": 0.9}],
                "total": 1,
            }
            response = client.post(
                "/nb/v1/knowledge/indices/search/hybrid",
                json={
                    "query": "test query",
                    "index_names": ["kb1"],
                    "top_k": 5,
                    "weight_accurate": 0.3,
                },
            )
        assert response.status_code == 200
        assert response.json()["total"] == 1
        mock_search.assert_awaited_once()
        context, payload = mock_search.await_args.args
        assert context is ASSET_CTX
        assert payload.index_names == ["kb1"]
        assert payload.query == "test query"
        assert payload.top_k == 5
        assert payload.weight_accurate == 0.3

    def test_model_config_conflict_returns_409(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.search_hybrid_for_northbound",
            side_effect=KnowledgeBaseNeedsModelConfigError("kb1", "needs model"),
        ):
            response = client.post(
                "/nb/v1/knowledge/indices/search/hybrid",
                json={
                    "query": "test",
                    "index_names": ["kb1"],
                },
            )
        assert response.status_code == 409
        detail = response.json()["detail"]
        assert detail["error_type"] == "KNOWLEDGE_BASE_NEEDS_MODEL_CONFIG"
        assert detail["index_name"] == "kb1"

    def test_rate_limit_returns_429(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.search_hybrid_for_northbound",
            side_effect=LimitExceededError("too many"),
        ):
            response = client.post(
                "/nb/v1/knowledge/indices/search/hybrid",
                json={
                    "query": "test",
                    "index_names": ["kb1"],
                },
            )
        assert response.status_code == 429

    def test_value_error_returns_400(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.search_hybrid_for_northbound",
            side_effect=ValueError("invalid query"),
        ):
            response = client.post(
                "/nb/v1/knowledge/indices/search/hybrid",
                json={
                    "query": "test",
                    "index_names": ["kb1"],
                },
            )
        assert response.status_code == 400
        assert "invalid query" in response.json()["detail"]

    def test_unauthorized_returns_401(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.search_hybrid_for_northbound",
            side_effect=UnauthorizedError("bad token"),
        ):
            response = client.post(
                "/nb/v1/knowledge/indices/search/hybrid",
                json={
                    "query": "test",
                    "index_names": ["kb1"],
                },
            )
        assert response.status_code == 401
        assert "bad token" in response.json()["detail"]

    def test_generic_error_returns_500(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.search_hybrid_for_northbound",
            side_effect=RuntimeError("search failed"),
        ):
            response = client.post(
                "/nb/v1/knowledge/indices/search/hybrid",
                json={
                    "query": "test",
                    "index_names": ["kb1"],
                },
            )
        assert response.status_code == 500
        assert "Error executing hybrid search" in response.json()["detail"]


class TestIndexManagement:
    def test_create_index_forwards_optional_settings(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.create_knowledge_base_for_northbound",
            return_value={"index_name": "kb1"},
        ) as mock_create:
            response = client.post(
                "/nb/v1/knowledge/indices/kb1",
                params={"embedding_dim": 1024},
                json={
                    "embedding_model_id": 7,
                    "ingroup_permission": True,
                    "group_ids": ["group-1"],
                    "preserve_source_file": False,
                },
            )

        assert response.status_code == 200
        assert response.json() == {"index_name": "kb1"}
        assert mock_create.call_args.kwargs["embedding_model_id"] == 7
        assert mock_create.call_args.kwargs["preserve_source_file"] is False

    @pytest.mark.parametrize("embedding_model_id", [None, True, "7"])
    def test_create_index_rejects_invalid_embedding_model_id(
        self, client, mock_northbound_context, embedding_model_id
    ):
        mock_northbound_context.return_value = ASSET_CTX

        response = client.post(
            "/nb/v1/knowledge/indices/kb1",
            json={"embedding_model_id": embedding_model_id},
        )

        assert response.status_code == 400
        assert "embedding_model_id must be an integer" in response.json()["detail"]

    @pytest.mark.parametrize(
        ("exception", "status_code"),
        [
            (LimitExceededError("limit"), 429),
            (UnauthorizedError("bad token"), 401),
            (RuntimeError("down"), 500),
        ],
    )
    def test_create_index_maps_service_errors(
        self, client, mock_northbound_context, exception, status_code
    ):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.create_knowledge_base_for_northbound",
            side_effect=exception,
        ):
            response = client.post(
                "/nb/v1/knowledge/indices/kb1", json={"embedding_model_id": 7}
            )

        assert response.status_code == status_code

    def test_delete_index_success(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.delete_knowledge_base_for_northbound",
            new_callable=AsyncMock,
            return_value={"status": "success"},
        ) as mock_delete:
            response = client.delete("/nb/v1/knowledge/indices/kb1")

        assert response.status_code == 200
        assert response.json() == {"status": "success"}
        mock_delete.assert_awaited_once()

    def test_delete_index_preserves_app_exception(self, client, mock_northbound_context):
        """EDS deletion errors keep their structured code and details."""
        mock_northbound_context.return_value = ASSET_CTX
        expected = AppException(
            "KNOWLEDGE_DELETE_BLOCKED",
            details={"index_name": "kb1", "blocking_files": []},
        )
        with patch(
            "management.api.northbound.routes.delete_knowledge_base_for_northbound",
            new_callable=AsyncMock,
            side_effect=expected,
        ):
            with pytest.raises(AppException) as exc_info:
                client.delete("/nb/v1/knowledge/indices/kb1")

        assert exc_info.value is expected

    @pytest.mark.parametrize(
        ("exception", "status_code"),
        [
            (LimitExceededError("limit"), 429),
            (UnauthorizedError("bad token"), 401),
            (RuntimeError("down"), 500),
        ],
    )
    def test_delete_index_maps_service_errors(
        self, client, mock_northbound_context, exception, status_code
    ):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.delete_knowledge_base_for_northbound",
            new_callable=AsyncMock,
            side_effect=exception,
        ):
            response = client.delete("/nb/v1/knowledge/indices/kb1")

        assert response.status_code == status_code

    def test_get_index_files_returns_service_files(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        with patch(
            "management.api.northbound.routes.list_knowledge_files_for_northbound",
            new_callable=AsyncMock,
            return_value={"files": [{"name": "guide.pdf"}]},
        ):
            response = client.get("/nb/v1/knowledge/indices/kb1/files")

        assert response.status_code == 200
        assert response.json() == {"status": "success", "files": [{"name": "guide.pdf"}]}


class TestUploadAndDownload:
    def test_upload_success_returns_created_payload(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        file_mgmt_module.upload_files_impl.reset_mock()
        file_mgmt_module.upload_files_impl.return_value = (
            [], ["docs/guide.txt"], ["guide.txt"]
        )
        northbound_service_module.process_uploaded_knowledge_for_northbound.return_value = {"status": "queued"}

        response = client.post(
            "/nb/v1/knowledge/file/upload",
            data={"index_name": "kb1"},
            files=[("file", ("guide.txt", b"hello", "text/plain"))],
        )

        assert response.status_code == 201
        assert response.json()["process_tasks"] == {"status": "queued"}
        assert file_mgmt_module.upload_files_impl.await_args.kwargs[
            "upload_owner_service"
        ] == "nexent-config"

    def test_upload_processing_error_returns_detail(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        file_mgmt_module.upload_files_impl.return_value = (
            [], ["docs/guide.txt"], ["guide.txt"]
        )
        northbound_service_module.process_uploaded_knowledge_for_northbound.return_value = {
            "status": "error", "message": "processor unavailable"
        }

        response = client.post(
            "/nb/v1/knowledge/file/upload",
            data={"index_name": "kb1"},
            files=[("file", ("guide.txt", b"hello", "text/plain"))],
        )

        assert response.status_code == 500
        assert response.json()["detail"] == "processor unavailable"

    def test_download_redirect_and_default_url(self, client, mock_northbound_context):
        mock_northbound_context.return_value = ASSET_CTX
        file_mgmt_module.get_file_url_impl.return_value = {"url": "https://files.example/guide"}

        redirect_response = client.get(
            "/nb/v1/knowledge/file/download/docs/guide.txt",
            params={"download": "redirect"},
            follow_redirects=False,
        )
        info_response = client.get("/nb/v1/knowledge/file/download/docs/guide.txt")

        assert redirect_response.status_code == 307
        assert redirect_response.headers["location"] == "https://files.example/guide"
        assert info_response.status_code == 200
        assert info_response.json()["url"] == "https://files.example/guide"

    def test_download_base64_encodes_file_content(self, client, mock_northbound_context, monkeypatch):
        mock_northbound_context.return_value = ASSET_CTX
        monkeypatch.setattr("management.api.file.delivery.read_download",
                            AsyncMock(return_value=(b"hello", "text/plain")))

        response = client.get(
            "/nb/v1/knowledge/file/download/docs/guide.txt", params={"download": "base64"}
        )

        assert response.status_code == 200
        assert response.json()["base64"] == "aGVsbG8="
        assert response.json()["content_type"] == "text/plain"

    def test_download_stream_sets_filename_headers(self, client, mock_northbound_context, monkeypatch):
        mock_northbound_context.return_value = ASSET_CTX

        async def chunks():
            yield b"hello"

        monkeypatch.setattr("management.api.file.delivery.open_download",
                            AsyncMock(return_value=(chunks(), "text/plain")))

        response = client.get(
            "/nb/v1/knowledge/file/download/docs/guide.txt", params={"download": "stream"}
        )

        assert response.status_code == 200
        assert response.content == b"hello"
        assert response.headers["content-disposition"] == 'attachment; filename="file.txt"'


class TestDeleteDocumentsCoverage:
    def test_full_delete_returns_service_envelope(self, client, mock_northbound_context):
        """Public route returns the service adapter result without legacy Redis access."""
        mock_northbound_context.return_value = ASSET_CTX
        expected = {"status": "success", "scope": "full", "deleted_es_count": 3}
        with patch("management.api.northbound.routes.delete_knowledge_document_for_northbound",
                   new_callable=AsyncMock, return_value=expected) as adapter, patch(
                   "infrastructure.redis.client.get_redis_client") as redis:
            response = client.delete("/nb/v1/knowledge/indices/kb1/documents",
                                     params={"path_or_url": "s3://bucket/key", "scope": "full"})
        assert response.status_code == 200 and response.json() == expected
        adapter.assert_awaited_once_with(ctx=ASSET_CTX, index_name="kb1", path_or_url="s3://bucket/key", scope="full")
        redis.assert_not_called()

    def test_source_only_delete_skips_redis_cleanup(self, client, mock_northbound_context):
        """Public route returns the service adapter result without legacy Redis access."""
        mock_northbound_context.return_value = ASSET_CTX
        expected = {"status": "success", "scope": "source_only", "deleted_es_count": 0}
        with patch("management.api.northbound.routes.delete_knowledge_document_for_northbound",
                   new_callable=AsyncMock, return_value=expected) as adapter, patch(
                   "infrastructure.redis.client.get_redis_client") as redis:
            response = client.delete("/nb/v1/knowledge/indices/kb1/documents",
                                     params={"path_or_url": "s3://bucket/key", "scope": "source_only"})
        assert response.status_code == 200 and response.json() == expected
        adapter.assert_awaited_once_with(ctx=ASSET_CTX, index_name="kb1", path_or_url="s3://bucket/key", scope="source_only")
        redis.assert_not_called()
