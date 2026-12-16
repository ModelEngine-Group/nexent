# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for northbound_base_app module.

Tests cover FastAPI application configuration, CORS middleware, router inclusion,
and basic A2A endpoint routing and error handling.
"""
import asyncio
import os
import sys
import types
import unittest
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

from test.common.contract_stubs import (
    install_business_constant_stubs,
    install_business_contract_stubs,
    install_shared_contract_stub,
)

# ---------------------------------------------------------------------------
# Path setup
# ---------------------------------------------------------------------------
current_dir = os.path.dirname(os.path.abspath(__file__))
backend_dir = os.path.abspath(os.path.join(current_dir, '../../../backend'))
sys.path.insert(0, backend_dir)

# ---------------------------------------------------------------------------
# BLOCK 1: Mock the entire 'services' package to prevent deep imports
# ---------------------------------------------------------------------------
services_pkg = types.ModuleType("services")
services_pkg.__path__ = [os.path.join(backend_dir, "services")]
sys.modules['services'] = services_pkg

# NorthboundContext stub - minimal dataclass for type compatibility
@dataclass
class NorthboundContext:
    """Minimal stub of NorthboundContext for testing."""
    request_id: str
    tenant_id: str
    user_id: str
    authorization: str
    token_id: int = 0

# Stub the Northbound service operations used by the router.
northbound_service_module = types.ModuleType("management.services.northbound")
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
northbound_service_module.process_uploaded_knowledge_for_northbound = AsyncMock()
northbound_service_module.create_knowledge_base_for_northbound = AsyncMock()
northbound_service_module.list_knowledge_chunks_for_northbound = AsyncMock()
northbound_service_module.delete_knowledge_base_for_northbound = AsyncMock()
northbound_service_module.list_knowledge_files_for_northbound = AsyncMock()
northbound_service_module.list_knowledge_indices_for_northbound = AsyncMock()
northbound_service_module.delete_knowledge_document_for_northbound = AsyncMock()
sys.modules['management.services.northbound'] = northbound_service_module

# management.services.agent.a2a.service - stub with a2a_server_service object and exceptions
a2a_service_module = types.ModuleType("management.services.agent.a2a.service")
a2a_service_module.EndpointNotFoundError = type("EndpointNotFoundError", (Exception,), {})
a2a_service_module.AgentNotEnabledError = type("AgentNotEnabledError", (Exception,), {})
a2a_service_module.TaskNotFoundError = type("TaskNotFoundError", (Exception,), {})
a2a_service_module.UnsupportedOperationError = type("UnsupportedOperationError", (Exception,), {})
a2a_service_module.A2AServerServiceError = type("A2AServerServiceError", (Exception,), {})
sys.modules['management.services.agent.a2a.service'] = a2a_service_module

# Create a proper mock service instance with all methods
a2a_server_service_mock = MagicMock()
a2a_server_service_mock.handle_message_send = AsyncMock()
a2a_server_service_mock.handle_message_stream = MagicMock(return_value=iter([]))
a2a_server_service_mock.get_agent_card = MagicMock()
a2a_server_service_mock.get_task = MagicMock()
a2a_service_module.a2a_server_service = a2a_server_service_mock

# management.services.file.service - stub used by northbound_knowledge_app
file_mgmt_module = types.ModuleType("management.services.file.service")
file_mgmt_module.upload_to_minio = AsyncMock()
file_mgmt_module.upload_files_impl = AsyncMock()
file_mgmt_module.get_file_url_impl = AsyncMock()
file_mgmt_module.list_files_impl = AsyncMock()
file_mgmt_module.check_file_access = MagicMock(return_value=True)
file_mgmt_module.check_file_access_batch = MagicMock(return_value={})
file_mgmt_module.resolve_minio_upload_folder = MagicMock(return_value="attachments")
sys.modules["management.services.file.service"] = file_mgmt_module

file_download_module = types.ModuleType("management.services.file.download")
file_download_module.read_download = AsyncMock()
file_download_module.open_download = AsyncMock()
sys.modules["management.services.file.download"] = file_download_module

file_reads_module = types.ModuleType("infrastructure.file_reads")
file_reads_module.read_attachment_size = MagicMock(return_value=0)
sys.modules[file_reads_module.__name__] = file_reads_module

# infrastructure.redis.legacy_task_state - stub to avoid importing redis dependency
redis_service_module = types.ModuleType("infrastructure.redis.legacy_task_state")
redis_service_module.get_redis_service = MagicMock()
sys.modules["infrastructure.redis.legacy_task_state"] = redis_service_module

# management.services.knowledge_base.service - stub to avoid heavy SDK imports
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
        return {"indices": []}

vectordb_service_module.ElasticSearchService = _ElasticSearchServiceStub
vectordb_service_module.KnowledgeBaseNeedsModelConfigError = KnowledgeBaseNeedsModelConfigError
vectordb_service_module.get_vector_db_core = MagicMock()
sys.modules["management.services.knowledge_base.service"] = vectordb_service_module

# management.db.knowledge_base.repository - stub used by northbound_knowledge_app
database_pkg = types.ModuleType("database")
database_pkg.__path__ = [os.path.join(backend_dir, "database")]
sys.modules["database"] = database_pkg

knowledge_db_module = types.ModuleType("management.db.knowledge_base.repository")
knowledge_db_module.get_index_name_by_knowledge_name = MagicMock(
    side_effect=lambda name, tenant_id: f"resolved_{name}"
)
sys.modules["management.db.knowledge_base.repository"] = knowledge_db_module

# ---------------------------------------------------------------------------
# BLOCK 2: Mock minimal consts modules needed by apps layer
# ---------------------------------------------------------------------------
consts_module = types.ModuleType("consts")
consts_module.__path__ = [os.path.join(backend_dir, "consts")]
sys.modules['consts'] = consts_module

# contracts.agent - only exceptions and AgentRequest needed by apps
class HybridSearchRequest(BaseModel):
    query: str = Field(..., min_length=1)
    index_names: list = Field(..., min_length=1)
    top_k: int = Field(10, ge=1, le=100)
    weight_accurate: float = Field(0.5, ge=0.0, le=1.0)

consts_model_module = types.ModuleType("contracts.agent")
consts_model_module.LimitExceededError = type("LimitExceededError", (Exception,), {})
consts_model_module.UnauthorizedError = type("UnauthorizedError", (Exception,), {})
consts_model_module.SignatureValidationError = type("SignatureValidationError", (Exception,), {})
consts_model_module.AgentRequest = type("AgentRequest", (), {})
consts_model_module.ProcessParams = type("ProcessParams", (), {})
consts_model_module.HybridSearchRequest = HybridSearchRequest
consts_module.model = consts_model_module
install_business_contract_stubs(consts_model_module)

# contracts.errors.exceptions
consts_exceptions_module = types.ModuleType("contracts.errors.exceptions")
consts_exceptions_module.AppException = type("AppException", (Exception,), {})
consts_exceptions_module.LimitExceededError = consts_model_module.LimitExceededError
consts_exceptions_module.UnauthorizedError = consts_model_module.UnauthorizedError
consts_exceptions_module.SignatureValidationError = consts_model_module.SignatureValidationError
consts_exceptions_module.MemoryPreparationException = type("MemoryPreparationException", (Exception,), {})
consts_exceptions_module.AgentRunException = type("AgentRunException", (Exception,), {})
consts_exceptions_module.NotFoundException = type("NotFoundException", (Exception,), {})
consts_exceptions_module.UnsupportedFileTypeException = type("UnsupportedFileTypeException", (Exception,), {})
consts_exceptions_module.FileTooLargeException = type("FileTooLargeException", (Exception,), {})
consts_module.exceptions = consts_exceptions_module
install_shared_contract_stub(consts_exceptions_module, 'exceptions')

# contracts.constants.environment - stub used by northbound_knowledge_app
consts_const_module = types.ModuleType("contracts.constants.environment")
consts_const_module.MINIO_ENDPOINT = "http://minio:9000"
consts_const_module.ASSET_OWNER_TENANT_ID = "asset_owner_tenant_id"

class VectorDatabaseType:
    ELASTICSEARCH = "elasticsearch"

consts_const_module.VectorDatabaseType = VectorDatabaseType
sys.modules["contracts.constants.environment"] = consts_const_module
install_business_constant_stubs(consts_const_module)
consts_const_module.RUNTIME_THREAD_SHUTDOWN_GRACE_SECONDS = 5
consts_const_module.CONFIG_SERVICE_NAME = "nexent-config"
consts_const_module.GATEWAY_MANAGEMENT_URL = "http://localhost:5010"
consts_const_module.GATEWAY_RUNTIME_URL = "http://localhost:5014"
consts_const_module.GATEWAY_NORTHBOUND_URL = "http://localhost:5010"


class _ManagerState:
    CREATED = "created"
    RUNNING = "running"
    CLOSED = "closed"


class _ManagedTaskSpec:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class _NorthboundThreadManager:
    def __init__(self):
        self.state = _ManagerState.CREATED

    def start(self):
        self.state = _ManagerState.RUNNING

    async def run(self, _lane, _spec, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    async def shutdown(self, timeout):
        self.state = _ManagerState.CLOSED

    def snapshot(self):
        return {
            "service_name": "config",
            "active_count": 0,
            "queued_count": 0,
        }


concurrency_module = types.ModuleType("nexent.core.concurrency")
concurrency_module.run_blocking = AsyncMock()
concurrency_module.ManagedTaskSpec = _ManagedTaskSpec
concurrency_module.ManagerState = _ManagerState
concurrency_module.set_default_thread_manager = MagicMock()
concurrency_module.clear_default_thread_manager = MagicMock()
sys.modules["nexent.core.concurrency"] = concurrency_module

thread_lifecycle_module = types.ModuleType("management.thread_management")
thread_lifecycle_module.config_thread_manager = _NorthboundThreadManager()
sys.modules["management.thread_management"] = thread_lifecycle_module

runtime_state_module = types.ModuleType("infrastructure.redis.run_state")
runtime_state_module.runtime_state_service = MagicMock()
runtime_state_module.creator_runtime_state_service = MagicMock()
sys.modules["infrastructure.redis.run_state"] = runtime_state_module

# ---------------------------------------------------------------------------
# BLOCK 3: Mock remaining dependencies referenced by northbound_app
# ---------------------------------------------------------------------------
# Mock management.api.northbound - provides the _get_northbound_context helper
northbound_app_router = APIRouter()

@northbound_app_router.get("/dummy")
async def _dummy_route():
    return {"msg": "ok"}

northbound_app_module = types.ModuleType("management.api.northbound")
northbound_app_module.router = northbound_app_router

# _get_northbound_context helper used by a2a endpoints
async def _get_northbound_context_fake(request):
    """Return a fake NorthboundContext extracted from dummy headers."""
    return NorthboundContext(
        request_id="test-req-id",
        tenant_id=request.headers.get("X-Tenant-ID", "default"),
        user_id=request.headers.get("X-User-ID", "test_user"),
        authorization=request.headers.get("Authorization", "Bearer token"),
        token_id=0
    )

northbound_app_module._get_northbound_context = _get_northbound_context_fake
sys.modules['management.services.permission.identity.northbound'] = northbound_app_module
northbound_app_module.get_northbound_context = _get_northbound_context_fake

# Mock management.api.file.file_management - used by northbound_knowledge_app
file_management_app_module = types.ModuleType("management.api.file.file_management")
file_management_app_module.build_content_disposition_header = MagicMock(
    return_value='attachment; filename="file.txt"'
)
sys.modules["management.api.file.file_management"] = file_management_app_module

# Mock infrastructure.web.server.app_factory (imported by northbound_base_app)
app_factory_module = types.ModuleType("infrastructure.web.server.app_factory")

# Import real register_exception_handlers to apply to the app
try:
    from infrastructure.web.server.app_factory import (
        register_exception_handlers as _real_register_exception_handlers,
    )
except Exception:
    _real_register_exception_handlers = None

def register_exception_handlers(app):
    """Mock register_exception_handlers that adds exception handlers."""
    from fastapi import HTTPException
    from fastapi.responses import JSONResponse
    from starlette.exceptions import HTTPException as StarletteHTTPException

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request, exc):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    @app.exception_handler(Exception)
    async def generic_exception_handler(request, exc):
        # Re-raise HTTPException so FastAPI's own handler deals with it
        if isinstance(exc, HTTPException):
            raise exc
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})

app_factory_module.register_exception_handlers = register_exception_handlers
app_factory_module.create_app = None  # placeholder
sys.modules['infrastructure.web.server.app_factory'] = app_factory_module

# Provide a real create_app function that returns a FastAPI app
def _create_app_impl(title, description="", version="1.0.0", root_path="/api",
                     cors_origins=None, cors_methods=None, enable_monitoring=True,
                     lifespan=None, gateway_identity_audience=None):
    """Minimal implementation of create_app for testing."""
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware

    app = FastAPI(
        title=title,
        description=description,
        version=version,
        root_path=root_path,
        lifespan=lifespan,
    )

    # Add CORS middleware (simplified)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins or ["*"],
        allow_credentials=True,
        allow_methods=cors_methods or ["GET", "POST", "PUT", "DELETE"],
        allow_headers=["*"],
    )

    # Register exception handlers (equivalent to real app_factory behavior)
    register_exception_handlers(app)

    return app

app_factory_module.create_app = _create_app_impl

database_a2a_module = types.ModuleType("management.db.a2a.repository")
database_a2a_module.PROTOCOL_HTTP_JSON = "http+json"
database_a2a_module.PROTOCOL_JSONRPC = "jsonrpc"
sys.modules['management.db.a2a.repository'] = database_a2a_module

# Mock management.services.permission.identity.session (referenced by northbound_app._get_northbound_context)
auth_utils_module = types.ModuleType("management.services.permission.identity.session")
auth_utils_module.validate_bearer_token = MagicMock(return_value=(True, {"user_id": "test", "tenant_id": "test"}))
auth_utils_module.generate_session_jwt = MagicMock(return_value="jwt-token")
auth_utils_module.get_current_user_id = MagicMock(return_value=("test", "test"))
sys.modules['management.services.permission.identity.session'] = auth_utils_module

# Mock management.services.knowledge_base.ingestion to avoid database/storage imports
file_management_utils_module = types.ModuleType("management.services.knowledge_base.ingestion")
file_management_utils_module.trigger_data_process = AsyncMock(return_value=[])
sys.modules["management.services.knowledge_base.ingestion"] = file_management_utils_module

# ---------------------------------------------------------------------------
# Helper to build async iterators without passing keyword args through mock
# ---------------------------------------------------------------------------
async def _async_iter(items):
    """Yield items one by one; works as return_value for sync mock of async generator."""
    for item in items:
        yield item


# ---------------------------------------------------------------------------
# SAFE TO IMPORT THE TARGET MODULE
# ---------------------------------------------------------------------------
# Other business handlers share the router but are outside this test boundary.
sys.modules["management.db.identity.user_tenant"] = MagicMock()
sys.modules["management.services.permission.api_keys"] = MagicMock()
sys.modules["management.services.monitor.audit"] = MagicMock()
auth_utils_module.get_user_language = lambda request: "en"
sys.modules["infrastructure.redis.legacy_task_state"] = MagicMock()

from contracts.a2a import GatewayA2AServerSettings as A2AServerSettings
from management.api import northbound_application as northbound_base_app_module
from management.api.northbound_application import northbound_app as app


class TestNorthboundBaseApp(unittest.TestCase):
    """Unit tests covering FastAPI application configuration in northbound_base_app.py."""

    def setUp(self):
        self.client = TestClient(app)

    def test_startup_recovery_runs_a2a_and_upload_cleanup(self):
        recover_northbound_tasks = MagicMock()
        schedule_upload_cleanup = AsyncMock()
        startup_recovery_module = types.ModuleType(
            "management.recovery"
        )
        startup_recovery_module.recover_northbound_tasks = recover_northbound_tasks
        startup_recovery_module.schedule_interrupted_upload_cleanup = (
            schedule_upload_cleanup
        )

        with patch.dict(
            sys.modules,
            {"management.recovery": startup_recovery_module},
        ):
            asyncio.run(
                northbound_base_app_module.recover_northbound_tasks_on_startup()
            )

        recover_northbound_tasks.assert_called_once_with()
        self.assertEqual([c.args[0] for c in schedule_upload_cleanup.await_args_list], ["nexent-config", "nexent-northbound"])

    def test_lifespan_runs_startup_recovery(self):
        recover_on_startup = AsyncMock()

        async def exercise_lifespan():
            async with northbound_base_app_module.northbound_lifespan(None):
                pass

        with patch.object(
            northbound_base_app_module,
            "recover_northbound_tasks_on_startup",
            new=recover_on_startup,
        ), patch.object(
            northbound_base_app_module,
            "start_system_configuration",
            new=AsyncMock(),
        ), patch.object(
            northbound_base_app_module,
            "stop_system_configuration",
            new=AsyncMock(),
        ):
            asyncio.run(exercise_lifespan())

        recover_on_startup.assert_awaited_once_with([])

    def test_lifespan_stops_configuration_when_recovery_fails(self):
        recover_on_startup = AsyncMock(side_effect=RuntimeError("startup failed"))
        stop_configuration = AsyncMock()

        async def exercise_lifespan():
            async with northbound_base_app_module.northbound_lifespan(None):
                pass

        with patch.object(
            northbound_base_app_module,
            "recover_northbound_tasks_on_startup",
            new=recover_on_startup,
        ), patch.object(
            northbound_base_app_module,
            "start_system_configuration",
            new=AsyncMock(),
        ), patch.object(
            northbound_base_app_module,
            "stop_system_configuration",
            new=stop_configuration,
        ), self.assertRaisesRegex(RuntimeError, "startup failed"):
            asyncio.run(exercise_lifespan())

        stop_configuration.assert_awaited_once_with()

    # -------------------------------------------------------------------
    # Application configuration
    # -------------------------------------------------------------------
    def test_app_root_path(self):
        """The FastAPI app should be mounted under /api."""
        self.assertEqual(app.root_path, "/api")

    def test_cors_middleware_configuration(self):
        """CORS middleware must allow all origins with expected methods and headers."""
        cors_middleware = None
        for middleware in app.user_middleware:
            if middleware.cls.__name__ == "CORSMiddleware":
                cors_middleware = middleware
                break
        self.assertIsNotNone(cors_middleware, "CORSMiddleware should be registered")
        self.assertEqual(cors_middleware.kwargs.get("allow_origins"), ["*"])
        self.assertTrue(cors_middleware.kwargs.get("allow_credentials"))
        self.assertEqual(cors_middleware.kwargs.get("allow_methods"), ["GET", "POST", "PUT", "DELETE"])
        self.assertEqual(cors_middleware.kwargs.get("allow_headers"), ["*"])

    def test_router_inclusion(self):
        """The main northbound router should be included."""
        paths = app.openapi()["paths"]
        self.assertIn("/nb/v1/health", paths)
        self.assertIn("/nb/v1/knowledge/indices", paths)
        self.assertIn("/nb/a2a/{endpoint_id}/v1", paths)

    def test_thread_capacity_is_process_local_and_hidden_from_openapi(self):
        response = self.client.get("/internal/thread-capacity")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "service_name": "config",
                "active_count": 0,
                "queued_count": 0,
            },
        )
        self.assertNotIn("/internal/thread-capacity", app.openapi()["paths"])

    def test_a2a_router_inclusion(self):
        """A2A router should be registered under /nb/a2a."""
        paths = app.openapi()["paths"]
        self.assertIn("/nb/a2a/{endpoint_id}/.well-known/agent-card.json", paths)
        self.assertIn("/nb/a2a/{endpoint_id}/v1", paths)
        self.assertIn("/nb/a2a/{endpoint_id}/message:send", paths)
        self.assertIn("/nb/a2a/{endpoint_id}/message:stream", paths)
        self.assertIn("/nb/a2a/{endpoint_id}/tasks/{task_id}", paths)

    # -------------------------------------------------------------------
    # Exception handlers - delegated to app_factory which calls register_exception_handlers
    # -------------------------------------------------------------------
    def test_http_exception_handler_registration(self):
        """FastAPI's default HTTPException handler should be present."""
        # Uses starlette's HTTPException (not fastapi's)
        from starlette.exceptions import HTTPException as StarletteHTTPException
        self.assertIn(StarletteHTTPException, app.exception_handlers)
        self.assertTrue(callable(app.exception_handlers[StarletteHTTPException]))

    def test_custom_exception_handlers_registration(self):
        """Custom exception handlers for uncaught exceptions should be registered."""
        self.assertIn(Exception, app.exception_handlers)
        self.assertTrue(callable(app.exception_handlers[Exception]))

    # -------------------------------------------------------------------
    # Basic sanity endpoint
    # -------------------------------------------------------------------
    def test_northbound_health_endpoint_success(self):
        """The assembled gateway should expose the real northbound health endpoint."""
        response = self.client.get("/nb/v1/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "healthy", "service": "northbound-api"})

    # -------------------------------------------------------------------
    # A2A endpoint tests
    # -------------------------------------------------------------------
    def test_get_agent_card_success(self):
        """GET /.well-known/agent-card.json should return agent card with proper cache headers."""
        # Arrange
        test_card = {
            "name": "test-agent",
            "description": "Test agent card",
            "protocol": "a2a",
            "version": "1.0.0"
        }
        # Clear side_effect from previous test before setting return_value
        a2a_service_module.a2a_server_service.get_agent_card.side_effect = None
        a2a_service_module.a2a_server_service.get_agent_card.return_value = test_card

        # Act
        response = self.client.get("/nb/a2a/test-endpoint/.well-known/agent-card.json")

        # Assert
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["name"], "test-agent")
        self.assertIn("Cache-Control", response.headers)
        self.assertIn("ETag", response.headers)

    def test_get_agent_card_not_found(self):
        """GET /.well-known/agent-card.json returns 404 when endpoint_id is unknown."""
        # Arrange
        a2a_service_module.a2a_server_service.get_agent_card.side_effect = (
            a2a_service_module.EndpointNotFoundError("Unknown endpoint")
        )

        # Act
        response = self.client.get("/nb/a2a/unknown/.well-known/agent-card.json")

        # Assert
        self.assertEqual(response.status_code, 404)
        # Detail may be in 'detail' or 'message' depending on exception handler
        body = response.json()
        self.assertIn("unknown endpoint", str(body).lower())

    def test_jsonrpc_send_message_success(self):
        """POST /v1 with SendMessage method should invoke a2a_server_service and return JSON-RPC response."""
        # Arrange
        expected_result = {
            "message": {
                "messageId": "msg-001",
                "role": "ROLE_AGENT",
                "parts": [{"type": "text", "text": "Hello! How can I help you?", "mediaType": "text/plain"}]
            }
        }
        a2a_service_module.a2a_server_service.handle_message_send.side_effect = None
        a2a_service_module.a2a_server_service.handle_message_send.return_value = expected_result
        payload = {
            "jsonrpc": "2.0",
            "method": "SendMessage",
            "params": {
                "message": {"content": "hello"},
                "configuration": {},
                "metadata": {}
            },
            "id": "req-1"
        }

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/v1", json=payload)

        # Assert
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["jsonrpc"], "2.0")
        self.assertEqual(data["id"], "req-1")
        self.assertEqual(data["result"], expected_result)
        a2a_service_module.a2a_server_service.handle_message_send.assert_called()
        last_call = a2a_service_module.a2a_server_service.handle_message_send.call_args_list[-1]
        self.assertEqual(last_call.kwargs["endpoint_id"], "test-endpoint")
        self.assertIn("content", last_call.kwargs["message"]["message"])

    def test_jsonrpc_method_not_found(self):
        """POST /v1 with unknown method should return JSON-RPC method error."""
        # Arrange
        payload = {
            "jsonrpc": "2.0",
            "method": "UnknownMethod",
            "params": {},
            "id": "req-1"
        }

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/v1", json=payload)

        # Assert
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["jsonrpc"], "2.0")
        self.assertEqual(data["error"]["code"], -32601)
        self.assertIn("not found", data["error"]["message"].lower())

    def test_rest_message_send_success(self):
        """POST /message:send should call a2a_server_service.handle_message_send."""
        # Arrange
        expected_result = {"status": "sent"}
        a2a_service_module.a2a_server_service.handle_message_send.side_effect = None
        a2a_service_module.a2a_server_service.handle_message_send.return_value = expected_result
        message_payload = {
            "message": {"content": "test message"},
            "configuration": {},
            "metadata": {}
        }

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/message:send", json=message_payload)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), expected_result)

    def test_rest_get_task_success(self):
        """GET /tasks/{task_id} should return task details."""
        # Arrange
        expected_task = {"id": "task-123", "status": "completed"}
        # Clear side_effect from previous test before setting return_value
        a2a_service_module.a2a_server_service.get_task.side_effect = None
        a2a_service_module.a2a_server_service.get_task.return_value = expected_task

        # Act
        response = self.client.get("/nb/a2a/test-endpoint/tasks/task-123")

        # Assert
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data, expected_task)

    def test_rest_get_task_not_found(self):
        """GET /tasks/{task_id} returns 404 when task does not exist."""
        # Arrange
        a2a_service_module.a2a_server_service.get_task.side_effect = (
            a2a_service_module.TaskNotFoundError("Task not found")
        )

        # Act
        response = self.client.get("/nb/a2a/test-endpoint/tasks/missing-task")

        # Assert
        self.assertEqual(response.status_code, 404)

    def test_get_agent_card_internal_error(self):
        """GET /.well-known/agent-card.json returns 500 when the service raises unexpected exception."""
        # Arrange
        a2a_service_module.a2a_server_service.get_agent_card.side_effect = RuntimeError("unexpected db failure")

        # Act
        response = self.client.get("/nb/a2a/test-endpoint/.well-known/agent-card.json")

        # Assert
        self.assertEqual(response.status_code, 500)
        self.assertIn("Failed to get agent card", response.json()["detail"])

    def test_jsonrpc_get_task_success(self):
        """POST /v1 with GetTask method should return JSON-RPC result with task info."""
        # Arrange
        expected_result = {"id": "task-xyz", "status": "completed"}
        a2a_service_module.a2a_server_service.get_task.return_value = expected_result
        payload = {
            "jsonrpc": "2.0",
            "method": "GetTask",
            "params": {"id": "task-xyz"},
            "id": "req-task-1"
        }

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/v1", json=payload)

        # Assert
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["jsonrpc"], "2.0")
        self.assertEqual(data["id"], "req-task-1")
        self.assertEqual(data["result"], expected_result)

    def test_jsonrpc_get_task_missing_id(self):
        """POST /v1 with GetTask but missing 'id' param should return internal JSON-RPC error."""
        # Arrange
        payload = {
            "jsonrpc": "2.0",
            "method": "GetTask",
            "params": {},
            "id": "req-task-2"
        }

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/v1", json=payload)

        # Assert
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["error"]["code"], -32603)

    def test_jsonrpc_endpoint_not_found_error(self):
        """POST /v1 with SendMessage when endpoint does not exist should return JSON-RPC EndpointNotFound."""
        # Arrange
        a2a_service_module.a2a_server_service.handle_message_send.side_effect = (
            a2a_service_module.EndpointNotFoundError("endpoint not registered")
        )
        payload = {
            "jsonrpc": "2.0",
            "method": "SendMessage",
            "params": {"message": {}},
            "id": "req-err-ep"
        }

        # Act
        response = self.client.post("/nb/a2a/bad-endpoint/v1", json=payload)

        # Assert
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["error"]["code"], -32601)
        self.assertIn("not found", data["error"]["message"].lower())

    def test_jsonrpc_task_not_found_error(self):
        """POST /v1 with GetTask when task does not exist should return JSON-RPC TaskNotFound."""
        # Arrange
        a2a_service_module.a2a_server_service.get_task.side_effect = (
            a2a_service_module.TaskNotFoundError("task not found")
        )
        payload = {
            "jsonrpc": "2.0",
            "method": "GetTask",
            "params": {"id": "missing-task"},
            "id": "req-err-task"
        }

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/v1", json=payload)

        # Assert
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["error"]["code"], -32001)

    def test_jsonrpc_unsupported_operation_error(self):
        """POST /v1 with unsupported operation should return JSON-RPC UnsupportedOperation."""
        # Arrange
        a2a_service_module.a2a_server_service.handle_message_send.side_effect = (
            a2a_service_module.UnsupportedOperationError("operation not supported")
        )
        payload = {
            "jsonrpc": "2.0",
            "method": "SendMessage",
            "params": {"message": {}},
            "id": "req-err-unsupported"
        }

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/v1", json=payload)

        # Assert
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["error"]["code"], -32004)

    def test_jsonrpc_internal_error(self):
        """POST /v1 with unexpected exception should return JSON-RPC internal error."""
        # Arrange
        a2a_service_module.a2a_server_service.handle_message_send.side_effect = RuntimeError("crash")
        payload = {
            "jsonrpc": "2.0",
            "method": "SendMessage",
            "params": {"message": {}},
            "id": "req-err-internal"
        }

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/v1", json=payload)

        # Assert
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["error"]["code"], -32603)

    def test_jsonrpc_send_streaming_success(self):
        """POST /v1 with SendStreamingMessage should return streaming response with SSE headers."""
        # Arrange - use return_value to avoid generator-signature issues with keyword args
        a2a_service_module.a2a_server_service.handle_message_stream.side_effect = None
        a2a_service_module.a2a_server_service.handle_message_stream.return_value = _async_iter([
            {"statusUpdate": {"taskId": "stream-1", "status": {"state": "working"}}},
            {"statusUpdate": {"taskId": "stream-1", "status": {"state": "completed"}}},
        ])
        payload = {
            "jsonrpc": "2.0",
            "method": "SendStreamingMessage",
            "params": {"message": {}},
            "id": "req-stream"
        }

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/v1", json=payload)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "text/event-stream; charset=utf-8")
        self.assertEqual(response.headers["Cache-Control"], "no-cache")
        self.assertEqual(response.headers["X-Accel-Buffering"], "no")
        lines = [ln for ln in response.text.strip().split("\n") if ln.startswith("data: ")]
        self.assertGreaterEqual(len(lines), 2)

    def test_jsonrpc_send_streaming_internal_error(self):
        """POST /v1 with SendStreamingMessage when stream throws should yield JSON-RPC error event."""
        # Arrange
        async def fake_stream_error():
            raise RuntimeError("stream broken")
            yield  # type: ignore

        a2a_service_module.a2a_server_service.handle_message_stream.side_effect = fake_stream_error
        payload = {
            "jsonrpc": "2.0",
            "method": "SendStreamingMessage",
            "params": {"message": {}},
            "id": "req-stream-err"
        }

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/v1", json=payload)

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/event-stream", response.headers["content-type"])
        import json
        events = [json.loads(ln.replace("data: ", "")) for ln in response.text.strip().split("\n") if ln.startswith("data: ")]
        self.assertTrue(any(e.get("error", {}).get("code") == -32603 for e in events))

    def test_rest_message_send_endpoint_not_found(self):
        """POST /message:send returns 404 when endpoint is not registered."""
        # Arrange
        a2a_service_module.a2a_server_service.handle_message_send.side_effect = (
            a2a_service_module.EndpointNotFoundError("not registered")
        )

        # Act
        response = self.client.post("/nb/a2a/unknown-ep/message:send", json={"message": {}})

        # Assert
        self.assertEqual(response.status_code, 404)

    def test_rest_message_send_agent_not_enabled(self):
        """POST /message:send returns 503 when agent is not enabled."""
        # Arrange
        a2a_service_module.a2a_server_service.handle_message_send.side_effect = (
            a2a_service_module.AgentNotEnabledError("agent disabled")
        )

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/message:send", json={"message": {}})

        # Assert
        self.assertEqual(response.status_code, 503)

    def test_rest_message_send_internal_error(self):
        """POST /message:send returns 500 when unexpected error occurs."""
        # Arrange
        a2a_service_module.a2a_server_service.handle_message_send.side_effect = RuntimeError("crash")

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/message:send", json={"message": {}})

        # Assert
        self.assertEqual(response.status_code, 500)
        self.assertIn("Failed to send message", response.json()["detail"])

    def test_rest_message_stream_success(self):
        """POST /message:stream should return SSE response with correct headers."""
        # Arrange
        async def fake_stream():
            yield {"statusUpdate": {"taskId": "sse-task", "status": {"state": "working"}}}
            yield {"statusUpdate": {"taskId": "sse-task", "status": {"state": "completed"}}}

        a2a_service_module.a2a_server_service.handle_message_stream.side_effect = None
        a2a_service_module.a2a_server_service.handle_message_stream.side_effect = fake_stream

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/message:stream", json={"message": {}})

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "text/event-stream; charset=utf-8")
        self.assertEqual(response.headers["Cache-Control"], "no-cache")
        self.assertEqual(response.headers["X-Accel-Buffering"], "no")

    def test_rest_message_stream_endpoint_not_found(self):
        """POST /message:stream - EndpointNotFoundError is caught inside generate_sse and returns 200 with fail event."""
        # Arrange
        a2a_service_module.a2a_server_service.handle_message_stream.side_effect = (
            a2a_service_module.EndpointNotFoundError("not registered")
        )

        # Act
        response = self.client.post("/nb/a2a/unknown-ep/message:stream", json={"message": {}})

        # Assert
        self.assertEqual(response.status_code, 200)
        import json
        events = [json.loads(ln.replace("data: ", "")) for ln in response.text.strip().split("\n") if ln.startswith("data: ")]
        fail_events = [e for e in events if e.get("statusUpdate", {}).get("status", {}).get("state") == "TASK_STATE_FAILED"]
        self.assertTrue(len(fail_events) > 0, "Failure event should appear in SSE when endpoint not found")

    def test_rest_message_stream_agent_not_enabled(self):
        """POST /message:stream - AgentNotEnabledError is caught inside generate_sse and returns 200 with fail event."""
        # Arrange
        a2a_service_module.a2a_server_service.handle_message_stream.side_effect = (
            a2a_service_module.AgentNotEnabledError("disabled")
        )

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/message:stream", json={"message": {}})

        # Assert
        self.assertEqual(response.status_code, 200)
        import json
        events = [json.loads(ln.replace("data: ", "")) for ln in response.text.strip().split("\n") if ln.startswith("data: ")]
        fail_events = [e for e in events if e.get("statusUpdate", {}).get("status", {}).get("state") == "TASK_STATE_FAILED"]
        self.assertTrue(len(fail_events) > 0, "Failure event should appear in SSE when agent not enabled")

    def test_rest_message_stream_internal_error(self):
        """POST /message:stream - exception is caught inside generate_sse and returns 200 with fail event."""
        # Arrange
        a2a_service_module.a2a_server_service.handle_message_stream.side_effect = RuntimeError("pre-stream crash")

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/message:stream", json={"message": {}})

        # Assert
        self.assertEqual(response.status_code, 200)
        import json
        events = [json.loads(ln.replace("data: ", "")) for ln in response.text.strip().split("\n") if ln.startswith("data: ")]
        fail_events = [e for e in events if e.get("statusUpdate", {}).get("status", {}).get("state") == "TASK_STATE_FAILED"]
        self.assertTrue(len(fail_events) > 0, "Failure event should appear in SSE on internal error")

    def test_rest_message_stream_generator_error_yields_fail_event(self):
        """POST /message:stream when stream generator throws should yield failure event in SSE."""
        # Arrange
        async def fake_stream():
            yield {"statusUpdate": {"taskId": "ok-task", "status": {"state": "working"}}}
            raise RuntimeError("stream broke mid-way")

        a2a_service_module.a2a_server_service.handle_message_stream.side_effect = fake_stream

        # Act
        response = self.client.post("/nb/a2a/test-endpoint/message:stream", json={"message": {}})

        # Assert
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/event-stream", response.headers["content-type"])
        import json
        events = [json.loads(ln.replace("data: ", "")) for ln in response.text.strip().split("\n") if ln.startswith("data: ")]
        fail_events = [e for e in events if e.get("statusUpdate", {}).get("status", {}).get("state") == "TASK_STATE_FAILED"]
        self.assertTrue(len(fail_events) > 0, "Failure event should appear after stream error")

    def test_rest_get_task_internal_error(self):
        """GET /tasks/{task_id} returns 500 when unexpected exception occurs."""
        # Arrange
        a2a_service_module.a2a_server_service.get_task.side_effect = RuntimeError("db failure")

        # Act
        response = self.client.get("/nb/a2a/test-endpoint/tasks/some-task")

        # Assert
        self.assertEqual(response.status_code, 500)
        self.assertIn("Failed to get task", response.json()["detail"])


class TestA2AServerSettings(unittest.TestCase):
    """Unit tests for the A2AServerSettings Pydantic model."""

    def test_defaults(self):
        """Default values should be is_enabled=False and card_overrides=None."""
        settings = A2AServerSettings()
        self.assertEqual(settings.is_enabled, False)
        self.assertIsNone(settings.card_overrides)

    def test_is_enabled_true(self):
        """is_enabled can be set to True."""
        settings = A2AServerSettings(is_enabled=True)
        self.assertTrue(settings.is_enabled)

    def test_card_overrides_with_values(self):
        """card_overrides accepts arbitrary dict values."""
        overrides = {"name": "CustomAgent", "version": "2.0"}
        settings = A2AServerSettings(card_overrides=overrides)
        self.assertEqual(settings.card_overrides, overrides)

    def test_both_fields_set(self):
        """Both fields can be set simultaneously."""
        settings = A2AServerSettings(is_enabled=True, card_overrides={"label": "my-agent"})
        self.assertTrue(settings.is_enabled)
        self.assertEqual(settings.card_overrides["label"], "my-agent")

    def test_extra_fields_forbidden(self):
        """Pydantic raises ValidationError for unexpected fields."""
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            A2AServerSettings(foo="bar")

    def test_is_enabled_rejects_non_bool(self):
        """is_enabled must be a bool or None; strings are rejected."""
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            A2AServerSettings(is_enabled="yes")


if __name__ == "__main__":
    unittest.main()
