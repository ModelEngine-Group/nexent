# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for management.api.skill.skill module.
"""
from test.common.contract_stubs import install_shared_contract_stub
from test.common.contract_stubs import install_business_constant_stubs, install_business_contract_stubs
from contracts import skill as skill_app_management_skill_skill_skill
# Resolve ownership exceptions before this endpoint suite replaces environment modules.
from contracts.errors.exceptions import AgentRunAlreadyActiveError  # noqa: F401
import sys
import os
import io
import json
import types
import zipfile

# Add backend path for imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../backend"))

import pytest
from unittest.mock import patch, MagicMock, AsyncMock
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

# Define SkillInstanceInfoRequest inline to avoid import chain issues
class SkillInstanceInfoRequest(BaseModel):
    skill_id: int
    agent_id: int
    enabled: bool = True
    version_no: int = 0

# Mock external dependencies before any imports
boto3_mock = MagicMock()
sys.modules['boto3'] = boto3_mock

# Create nexent module hierarchy
nexent_mock = types.ModuleType('nexent')
nexent_core_mock = types.ModuleType('nexent.core')
nexent_core_agents_mock = types.ModuleType('nexent.core.agents')
nexent_core_agents_agent_model_mock = types.ModuleType('nexent.core.agents.contracts.config')
nexent_core_models_mock = types.ModuleType('nexent.core.models')
nexent_core_models_prompt_cache_mock = types.ModuleType('nexent.core.models.prompt_cache')
nexent_skills_mock = types.ModuleType('nexent.skills')
nexent_skills_mock.__path__ = []  # Required for submodule lookups
nexent_skills_skill_manager_mock = types.ModuleType('nexent.skills.skill_manager')
nexent_storage_mock = types.ModuleType('nexent.storage')
nexent_storage_storage_client_factory_mock = types.ModuleType('nexent.storage.storage_client_factory')
nexent_storage_minio_config_mock = types.ModuleType('nexent.storage.minio_config')

sys.modules['nexent'] = nexent_mock
sys.modules['nexent.core'] = nexent_core_mock
sys.modules['nexent.core.agents'] = nexent_core_agents_mock
sys.modules['nexent.core.agents.contracts.config'] = nexent_core_agents_agent_model_mock
sys.modules['nexent.core.models'] = nexent_core_models_mock
sys.modules['nexent.core.models.prompt_cache'] = nexent_core_models_prompt_cache_mock
sys.modules['nexent.skills'] = nexent_skills_mock
sys.modules['nexent.skills.skill_manager'] = nexent_skills_skill_manager_mock
sys.modules['nexent.storage'] = nexent_storage_mock
sys.modules['nexent.storage.storage_client_factory'] = nexent_storage_storage_client_factory_mock
sys.modules['nexent.storage.minio_config'] = nexent_storage_minio_config_mock

# Set attributes on nexent_mock for proper submodule resolution
setattr(nexent_mock, 'skills', nexent_skills_mock)
nexent_core_models_prompt_cache_mock.resolve_prompt_cache_profile = (
    lambda provider: {"mode": "openai_automatic"} if provider == "openai" else None
)

# Mock ToolConfig from agent_model
nexent_core_agents_agent_model_mock.ToolConfig = type('ToolConfig', (), {})

# ModelConfig mock that accepts kwargs
class MockModelConfig:
    def __init__(
        self,
        cite_name: str = None,
        api_key: str = None,
        model_name: str = None,
        url: str = None,
        temperature: float = None,
        top_p: float = None,
        ssl_verify: bool = None,
        model_factory: str = None,
        **kwargs
    ):
        self.cite_name = cite_name
        self.api_key = api_key
        self.model_name = model_name
        self.url = url
        self.temperature = temperature
        self.top_p = top_p
        self.ssl_verify = ssl_verify
        self.model_factory = model_factory
        self.prompt_cache = kwargs.get("prompt_cache")

nexent_core_agents_agent_model_mock.ModelConfig = MockModelConfig

# Set up storage mocks
storage_client_mock = MagicMock()
nexent_storage_storage_client_factory_mock.create_storage_client_from_config = MagicMock(return_value=storage_client_mock)

# Set up MinIOStorageConfig mock properly
class MockMinIOStorageConfig:
    def validate(self):
        pass
nexent_storage_minio_config_mock.MinIOStorageConfig = MockMinIOStorageConfig

# Mock SkillManager
class MockSkillManager:
    def __init__(self, local_skills_dir=None, **kwargs):
        self.local_skills_dir = local_skills_dir
nexent_skills_mock.SkillManager = MockSkillManager

# Mock consts
consts_mock = types.ModuleType('consts')
consts_exceptions_mock = types.ModuleType('contracts.errors.exceptions')
consts_model_mock = types.ModuleType('contracts.agent')
consts_const_mock = types.ModuleType('contracts.constants.environment')
consts_agent_mock = types.ModuleType('contracts.constants.constants')
consts_agent_mock.SAFE_AGENT_STREAM_ERROR_MESSAGE = "Agent execution failed. Please try again later."
sys.modules['consts'] = consts_mock
install_shared_contract_stub(consts_agent_mock, 'agent_constants')
install_shared_contract_stub(consts_exceptions_mock, 'exceptions')
install_business_contract_stubs(consts_model_mock)
sys.modules['contracts.constants.environment'] = consts_const_mock
install_business_constant_stubs(consts_const_mock)
consts_const_mock.MODEL_CONFIG_MAPPING = {"llm": "llm_model"}
consts_const_mock.APP_VERSION = "v2.0.2"
consts_const_mock.ENABLE_AGENT_WORKBENCH = False
consts_const_mock.STREAMABLE_CONTENT_TYPES = frozenset(["text/event-stream"])

# Keep permission dependencies inert in endpoint tests that exercise legacy
# authentication and stream behavior rather than RBAC itself.
permissions_mock = types.ModuleType("permissions")
permissions_depends_mock = types.ModuleType("permissions.depends")
permissions_models_mock = types.ModuleType("permissions.models")
permissions_resource_access_mock = types.ModuleType("permissions.resource_access")
permissions_resource_access_mock.resource_read_tenant = lambda request, *, shared=False: None
permissions_depends_mock.require = lambda _permission: (lambda: None)
permissions_models_mock.CurrentUser = object
sys.modules["permissions"] = permissions_mock
sys.modules["permissions.depends"] = permissions_depends_mock
sys.modules["permissions.models"] = permissions_models_mock
sys.modules["permissions.resource_access"] = permissions_resource_access_mock

# The Skill routes hand a request's ``grant`` field and the caller's access to
# these two collaborators. Both are replaced: this suite exercises routing,
# not the grant table, which has its own suites. Every skill counts as visible.
services_skill_access_mock = types.ModuleType("infrastructure.skill_access")
services_skill_access_mock.skill_grant_items = MagicMock(return_value=None)
services_skill_access_mock.grant_request_items = MagicMock(side_effect=lambda grant: [(i.group_id, i.action) for i in grant.items])
sys.modules["infrastructure.skill_access"] = services_skill_access_mock
services_skill_permission_mock = types.ModuleType("management.services.skill.permission")
services_skill_permission_mock.skill_access = MagicMock(return_value="edit")
sys.modules["management.services.skill.permission"] = services_skill_permission_mock

class SkillException(Exception):
    pass
class AppException(Exception):
    pass
consts_exceptions_mock.AppException = AppException
consts_exceptions_mock.SkillException = SkillException
consts_exceptions_mock.ForbiddenError = type('ForbiddenError', (Exception,), {})
class RunModelControlsError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)

consts_exceptions_mock.RunModelControlsError = RunModelControlsError
consts_exceptions_mock.UnauthorizedError = type('UnauthorizedError', (Exception,), {})

# Use real Pydantic model for SkillInstanceInfoRequest
consts_model_mock.BaseModel = BaseModel
consts_model_mock.SkillInstanceInfoRequest = SkillInstanceInfoRequest

# Add mock Pydantic models for all required imports
from pydantic import Field
from typing import Any, Dict, List, Optional

class MockSkillCreateRequest(BaseModel):
    name: str
    description: str
    content: str
    tool_ids: Optional[List[int]] = []
    tool_names: Optional[List[str]] = []
    tags: Optional[List[str]] = []
    source: Optional[str] = "custom"
    config_schemas: Optional[Dict[str, Any]] = None
    config_values: Optional[Dict[str, Any]] = None
    files: Optional[List[Dict[str, str]]] = None
    grant: Optional[Dict[str, Any]] = None
    group_ids: Optional[List[int]] = None
    ingroup_permission: Optional[str] = None

class MockSkillFileData(BaseModel):
    path: str
    content: str

class MockSkillUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    content: Optional[str] = None
    tool_ids: Optional[List[int]] = None
    tool_names: Optional[List[str]] = None
    tags: Optional[List[str]] = None
    source: Optional[str] = None
    config_schemas: Optional[Dict[str, Any]] = None
    config_values: Optional[Dict[str, Any]] = None
    files: Optional[List[MockSkillFileData]] = None
    grant: Optional[Dict[str, Any]] = None
    group_ids: Optional[List[int]] = None
    ingroup_permission: Optional[str] = None

class MockSkillResponse(BaseModel):
    skill_id: Optional[int] = None
    name: Optional[str] = None
    description: Optional[str] = None
    content: Optional[str] = None

class MockNL2SkillRunRequest(BaseModel):
    query: str
    request_id: Optional[str] = None
    history: Optional[List[Dict[str, str]]] = None
    minio_files: Optional[List[Dict[str, Any]]] = None
    conversation_id: Optional[int] = None
    persist_history: bool = False
    workbench_config: Optional[Dict[str, Any]] = None
    retry_user_message_id: Optional[int] = None
    retry_message_index: Optional[int] = None
    draft_snapshot: Optional[Dict[str, Any]] = None
    language: Optional[str] = None

consts_model_mock.SkillCreateRequest = MockSkillCreateRequest
consts_model_mock.SkillUpdateRequest = MockSkillUpdateRequest
consts_model_mock.SkillResponse = MockSkillResponse
consts_model_mock.NL2SkillRunRequest = MockNL2SkillRunRequest

# Mock services
services_mock = types.ModuleType('services')
services_mock.__path__ = [
    os.path.join(os.path.dirname(__file__), "../../../backend/services")
]  # Keep real service submodules importable
services_skill_service_mock = types.ModuleType('management.services.skill.service')
services_creation_history_mock = types.ModuleType('management.services.conversation.creation_history')
services_asset_owner_visibility_mock = types.ModuleType('management.services.permission.asset_owner')
services_agent_draft_permission_mock = types.ModuleType('management.services.agent.authorization')
sys.modules['services'] = services_mock
sys.modules['management.services.skill.service'] = services_skill_service_mock
sys.modules['management.services.skill.transfer'] = services_skill_service_mock
sys.modules['management.services.conversation.creation_history'] = services_creation_history_mock
sys.modules['management.services.permission.asset_owner'] = services_asset_owner_visibility_mock
sys.modules['management.services.agent.authorization'] = services_agent_draft_permission_mock
setattr(services_mock, 'skill_service', services_skill_service_mock)
setattr(services_mock, 'workbench_creation_history_service', services_creation_history_mock)
setattr(services_mock, 'asset_owner_visibility', services_asset_owner_visibility_mock)


class AgentDraftEditError(Exception):
    def __init__(self, code):
        self.code = code


class ResourceBindingError(Exception):
    def __init__(self, code):
        self.code = code


services_agent_draft_permission_mock.AgentDraftEditError = AgentDraftEditError
services_agent_draft_permission_mock.ResourceBindingError = ResourceBindingError
consts_exceptions_mock.AgentDraftEditError = AgentDraftEditError
consts_exceptions_mock.ResourceBindingError = ResourceBindingError
services_agent_draft_permission_mock.require_agent_draft_edit = MagicMock()

class MockSkillService:
    def __init__(self):
        self.repository = MagicMock()
        self.skill_manager = MagicMock()
services_skill_service_mock.SkillService = MockSkillService
services_skill_service_mock.UnsupportedSkillFilePreview = type(
    "UnsupportedSkillFilePreview", (SkillException,), {}
)
services_skill_service_mock.get_skill_manager = MagicMock()
services_skill_service_mock.update_skill_list = MagicMock()
services_skill_service_mock.get_official_skills_with_status = MagicMock(return_value=[])
services_skill_service_mock.install_skills_from_zip_for_tenant = MagicMock(return_value=[])
services_creation_history_mock.prepare_creation_history = MagicMock(return_value=(42, 1))
services_creation_history_mock.persist_creation_stream = MagicMock()


def setup_function():
    """Restore module-level service stubs after tests that isolate imports."""
    sys.modules['services'] = services_mock
    sys.modules['management.services.skill.service'] = services_skill_service_mock
    sys.modules['management.services.skill.transfer'] = services_skill_service_mock
    sys.modules['management.services.conversation.creation_history'] = services_creation_history_mock
    sys.modules['management.services.permission.asset_owner'] = services_asset_owner_visibility_mock
    sys.modules['management.services.agent.authorization'] = services_agent_draft_permission_mock
    sys.modules['management.services.skill.permission'] = services_skill_permission_mock
    sys.modules['infrastructure.skill_access'] = services_skill_access_mock
# Keeps the legacy ASSET_OWNER visibility stub permissive for every detail route.
services_asset_owner_visibility_mock.can_view_skill = MagicMock(return_value=True)

# Mock utils
utils_mock = types.ModuleType('utils')
utils_mock.__path__ = []  # Empty __path__ to make it a namespace package
utils_auth_utils_mock = types.ModuleType('management.services.permission.identity.session')
utils_config_utils_mock = types.ModuleType('management.services.configuration.tenant.settings')
sys.modules['utils'] = utils_mock
sys.modules['management.services.permission.identity.session'] = utils_auth_utils_mock
sys.modules['management.services.configuration.tenant.settings'] = utils_config_utils_mock
utils_auth_utils_mock.get_current_user_id = MagicMock(return_value=("user123", "tenant123"))
utils_auth_utils_mock.get_current_user_info = MagicMock(return_value=("user123", "tenant123", "zh"))
utils_config_utils_mock.tenant_config_manager = MagicMock()
utils_config_utils_mock.get_model_name_from_config = MagicMock(return_value="gpt-4")
# Set management.services.configuration.tenant.settings as attribute for attribute-based imports
setattr(utils_mock, 'config_utils', utils_config_utils_mock)

# Mock management.services.agent.prompt
utils_prompt_template_utils_mock = types.ModuleType('management.services.agent.prompt')
sys.modules['management.services.agent.prompt'] = utils_prompt_template_utils_mock
utils_prompt_template_utils_mock.get_nl2skill_prompt_template = MagicMock(return_value={
    "system_prompt": "You are a skill creator",
    "user_prompt": "Create a skill"
})

# Mock agents module
agents_mock = types.ModuleType('agents')
agents_skill_creation_agent_mock = types.ModuleType('agents.skill_creation_agent')
sys.modules['agents'] = agents_mock
sys.modules['agents.skill_creation_agent'] = agents_skill_creation_agent_mock
agents_skill_creation_agent_mock.create_simple_skill_from_request = MagicMock()

# Mock nexent.core.utils
nexent_core_utils_mock = types.ModuleType('nexent.core.utils')
nexent_core_utils_observer_mock = types.ModuleType('nexent.core.utils.observer')
sys.modules['nexent.core.utils'] = nexent_core_utils_mock
sys.modules['nexent.core.utils.observer'] = nexent_core_utils_observer_mock
nexent_core_utils_observer_mock.MessageObserver = type('MessageObserver', (), {})

# Mock database
database_mock = types.ModuleType('database')
database_skill_db_mock = types.ModuleType('management.db.skill.repository')
sys.modules['database'] = database_mock
sys.modules['management.db.skill.repository'] = database_skill_db_mock

# Set up MinIOStorageConfig mock properly
class MockMinIOStorageConfig:
    def validate(self):
        pass
nexent_storage_minio_config_mock.MinIOStorageConfig = MockMinIOStorageConfig

# Skip redundant patches - mocks are already set up via sys.modules
# These patches would fail because the modules are already mocked

# The HTTP suite controls orchestration; persistence is exercised in creator service UT and D5.
creator_execution_mock = types.ModuleType("management.services.conversation.creator_execution")
async def start_creation_turn_boundary(request, *, stream_factory, **kwargs):
    return await stream_factory(request, None), 42
creator_execution_mock.start_creation_turn = start_creation_turn_boundary
sys.modules["management.services.conversation.creator_execution"] = creator_execution_mock

# Now import the app module
from management.api.skill import skill as skill_app
from contracts.constants import constants as skill_app_management_skill_skill


# ===== List Skills Endpoint Tests =====
class TestListSkillsEndpoint:
    """Test GET /skills endpoint."""

    def test_list_skills_success(self, mocker):
        """Test successful listing of skills."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.list_visible_skills.return_value = [
                    {"skill_id": 1, "name": "skill1", "description": "Desc1"},
                    {"skill_id": 2, "name": "skill2", "description": "Desc2"}
                ]

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get("/skills", headers={"Authorization": "Bearer token123"})

                assert response.status_code == 200
                data = response.json()
                assert "skills" in data
                assert len(data["skills"]) == 2

    def test_operations_list_exposes_skill_metadata_without_config(self, mocker):
        mocker.patch.object(skill_app, "get_current_user_id", return_value=("actor", "tenant"))
        mocker.patch.object(skill_app, "resource_read_tenant", return_value="tenant")
        service = mocker.patch.object(skill_app, "SkillService").return_value
        service.list_skills.return_value = [{"skill_id": 1, "name": "Example", "config_values": {"key": "hidden"}}]
        app = FastAPI()
        app.include_router(skill_app.router)

        response = TestClient(app).get("/skills", params={"tenant_id": "tenant"})

        assert response.status_code == 200
        item = response.json()["skills"][0]
        assert item["name"] == "Example" and "config_values" not in item
        service.list_visible_skills.assert_not_called()

    def test_list_skills_empty(self, mocker):
        """Test listing skills when none exist."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.list_visible_skills.return_value = []

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get("/skills", headers={"Authorization": "Bearer token123"})

                assert response.status_code == 200
                data = response.json()
                assert data["skills"] == []

    def test_list_skills_error(self, mocker):
        """Test listing skills when service throws exception."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.list_visible_skills.side_effect = SkillException("Database error")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get("/skills", headers={"Authorization": "Bearer token123"})

            assert response.status_code == 500

    def test_list_skills_super_admin_with_tenant_id(self, mocker):
        """Test super admin listing skills for a specific tenant via tenant_id query param."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("super_user", "super_tenant")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.list_visible_skills.return_value = [
                    {"skill_id": 10, "name": "admin_skill", "description": "Admin desc"}
                ]

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills?tenant_id=target_tenant",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200
                data = response.json()
                assert "skills" in data
                assert len(data["skills"]) == 1
                # Verify the service was called with the target tenant_id, not super_tenant
                mock_service.list_visible_skills.assert_called_once_with(
                    tenant_id="target_tenant",
                    user_id="super_user",
                    include_content=False,
                )


# ===== Create Skill Endpoint Tests =====
class TestCreateSkillEndpoint:
    """Test POST /skills endpoint."""

    @pytest.mark.asyncio
    async def test_create_skill_preserves_app_exception(self, mocker):
        """Quota exceptions must reach the global AppException handler."""
        mocker.patch(
            "management.api.skill.skill.get_current_user_id",
            return_value=("user123", "tenant123"),
        )
        mock_service = mocker.patch("management.api.skill.skill.SkillService").return_value
        mock_service.create_skill.side_effect = AppException("quota", "limit reached")

        request = skill_app.SkillCreateRequest(
            name="skill",
            description="description",
            content="# Skill",
        )
        with pytest.raises(AppException):
            await skill_app.create_skill(request=request, http_request=None, authorization="token")

    def test_create_skill_success(self, mocker):
        """Test successful skill creation."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.repository.get_tool_ids_by_names.return_value = []
                mock_service.create_skill.return_value = {
                    "skill_id": 1,
                    "name": "new_skill",
                    "description": "A new skill"
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.post(
                    "/skills",
                    json={
                        "name": "new_skill",
                        "description": "A new skill",
                        "content": "# Content"
                    },
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 201
                data = response.json()
                assert data["name"] == "new_skill"

    def test_create_skill_with_tool_names(self, mocker):
        """Test skill creation with tool_names returns 500 (NotImplementedError)."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.post(
                    "/skills",
                    json={
                        "name": "tool_skill",
                        "description": "With tools",
                        "content": "# Content",
                        "tool_names": ["tool1", "tool2"]
                    },
                    headers={"Authorization": "Bearer token123"}
                )

                # Tool names are not supported - returns 500 via NotImplementedError
                assert response.status_code == 500

    def test_create_skill_already_exists(self, mocker):
        """Test skill creation when skill already exists."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.create_skill.side_effect = SkillException("Skill 'test' already exists")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.post(
                    "/skills",
                    json={
                        "name": "test",
                        "description": "Test skill",
                        "content": "# Test skill"
                    },
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 409

    def test_create_skill_unauthorized(self, mocker):
        """Test skill creation with invalid auth."""
        from management.api.skill.skill import UnauthorizedError
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.side_effect = UnauthorizedError("Invalid token")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.post(
                "/skills",
                json={
                    "name": "test",
                    "description": "Test skill",
                    "content": "# Test skill"
                },
                headers={"Authorization": "Bearer invalid"}
            )

            assert response.status_code == 401

    def test_create_skill_validation_error(self, mocker):
        """Test skill creation with invalid data."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.create_skill.side_effect = SkillException("Validation failed")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.post(
                    "/skills",
                    json={
                        "name": "test",
                        "description": "Test",
                        "content": "# Test"
                    },
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 400

    def test_create_skill_hands_the_requested_grant_to_the_service(self, mocker):
        """The request's ``grant`` field is converted once and reaches the service as ``grant_items``."""
        mocker.patch("management.api.skill.skill.get_current_user_id", return_value=("user123", "tenant123"))
        service = mocker.patch("management.api.skill.skill.SkillService").return_value
        service.create_skill.return_value = {"skill_id": 1, "name": "new_skill"}
        convert = mocker.patch.object(skill_app, "skill_grant_items", return_value=[(7, "edit"), (8, "view")])
        grant = {"scope": "groups", "items": [{"group_id": 7, "action": "edit"}, {"group_id": 8, "action": "view"}]}
        app = FastAPI()
        app.include_router(skill_app.router)

        response = TestClient(app).post(
            "/skills",
            json={"name": "new_skill", "description": "A new skill", "content": "# Content", "grant": grant},
            headers={"Authorization": "Bearer token123"},
        )

        assert response.status_code == 201
        convert.assert_called_once()
        assert convert.call_args.args[0].grant == grant
        service.create_skill.assert_called_once_with(
            {
                "name": "new_skill",
                "description": "A new skill",
                "content": "# Content",
                "tool_ids": [],
                "tags": [],
                "source": "custom",
                "config_schemas": None,
                "config_values": None,
                "files": [],
            },
            tenant_id="tenant123",
            user_id="user123",
            grant_items=[(7, "edit"), (8, "view")],
        )

    def test_create_skill_without_grant_fields_states_no_grant(self, mocker):
        """A request without ``grant`` or the legacy group fields leaves the grants to the service."""
        mocker.patch("management.api.skill.skill.get_current_user_id", return_value=("user123", "tenant123"))
        service = mocker.patch("management.api.skill.skill.SkillService").return_value
        service.create_skill.return_value = {"skill_id": 1, "name": "new_skill"}
        convert = mocker.patch.object(skill_app, "skill_grant_items", return_value=None)
        app = FastAPI()
        app.include_router(skill_app.router)

        response = TestClient(app).post(
            "/skills",
            json={"name": "new_skill", "description": "A new skill", "content": "# Content"},
            headers={"Authorization": "Bearer token123"},
        )

        assert response.status_code == 201
        convert.assert_called_once()
        assert convert.call_args.args[0].grant is None
        assert service.create_skill.call_args.kwargs["grant_items"] is None


# ===== Create Skill From File Endpoint Tests =====
class TestCreateSkillFromFileEndpoint:
    """Test POST /skills/upload endpoint."""

    @pytest.mark.asyncio
    async def test_upload_preserves_app_exception(self, mocker):
        """Upload quota and file-size errors must not be converted to HTTP 500."""
        mocker.patch(
            "management.api.skill.skill.get_current_user_id",
            return_value=("user123", "tenant123"),
        )
        mock_service = mocker.patch("management.api.skill.skill.SkillService").return_value
        mock_service.create_skill_from_file.side_effect = AppException("quota", "limit reached")

        from fastapi import UploadFile

        upload = UploadFile(filename="skill.md", file=io.BytesIO(b"content"))
        with pytest.raises(AppException):
            await skill_app.create_skill_from_file(
                file=upload, grant=None, http_request=None, authorization="token"
            )

    def test_upload_md_file_success(self, mocker):
        """Test successful skill upload from MD file."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.create_skill_from_file.return_value = {
                    "skill_id": 1,
                    "name": "uploaded_skill"
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                content = b"""---
name: uploaded_skill
description: Uploaded skill
---
# Content
"""
                response = client.post(
                    "/skills/upload",
                    files={"file": ("test.md", content, "text/markdown")},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 201
                data = response.json()
                assert data["name"] == "uploaded_skill"

    def test_upload_passes_the_form_grant_to_the_service(self, mocker):
        """The multipart ``grant`` field is parsed as JSON, converted and handed to the service."""
        mocker.patch("management.api.skill.skill.get_current_user_id", return_value=("user123", "tenant123"))
        service = mocker.patch("management.api.skill.skill.SkillService").return_value
        service.create_skill_from_file.return_value = {"skill_id": 1, "name": "uploaded_skill"}
        convert = mocker.patch.object(skill_app, "grant_request_items", return_value=[(7, "view")])
        app = FastAPI()
        app.include_router(skill_app.router)

        response = TestClient(app).post(
            "/skills/upload",
            files={"file": ("test.md", b"---\nname: uploaded_skill\n---\n# Content", "text/markdown")},
            data={"grant": json.dumps({"scope": "groups", "items": [{"group_id": 7, "action": "view"}]})},
            headers={"Authorization": "Bearer token123"},
        )

        assert response.status_code == 201
        # The form field was parsed into the shared grant request before it was converted.
        convert.assert_called_once()
        assert convert.call_args.args[0].model_dump() == {
            "scope": "groups", "items": [{"group_id": 7, "action": "view"}],
        }
        assert service.create_skill_from_file.call_args.kwargs["grant_items"] == [(7, "view")]

    @pytest.mark.parametrize(
        "grant",
        [
            "{not json",
            json.dumps({"scope": "all"}),
            json.dumps({"scope": "groups", "items": [{"group_id": "seven", "action": "edit"}]}),
            json.dumps({
                "scope": "groups",
                "items": [{"group_id": 7, "action": "view"}, {"group_id": 7, "action": "edit"}],
            }),
        ],
    )
    def test_upload_rejects_an_invalid_grant_before_any_file_is_read(self, mocker, grant):
        """An invalid grant answers 422 before the service parses or writes the upload."""
        mocker.patch("management.api.skill.skill.get_current_user_id", return_value=("user123", "tenant123"))
        service = mocker.patch("management.api.skill.skill.SkillService").return_value
        app = FastAPI()
        app.include_router(skill_app.router)

        response = TestClient(app).post(
            "/skills/upload",
            files={"file": ("test.md", b"---\nname: uploaded_skill\n---\n# Content", "text/markdown")},
            data={"grant": grant},
            headers={"Authorization": "Bearer token123"},
        )

        assert response.status_code == 422
        service.create_skill_from_file.assert_not_called()

    def test_upload_zip_file_success(self, mocker):
        """Test successful skill upload from ZIP file."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.create_skill_from_file.return_value = {
                    "skill_id": 1,
                    "name": "zip_skill"
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                # Create a ZIP file
                zip_buffer = io.BytesIO()
                with zipfile.ZipFile(zip_buffer, 'w') as zf:
                    zf.writestr("SKILL.md", "---\nname: zip_skill\ndescription: ZIP skill\n---\n# Content")
                zip_buffer.seek(0)

                response = client.post(
                    "/skills/upload",
                    files={"file": ("skill.zip", zip_buffer.getvalue(), "application/zip")},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 201

    def test_upload_with_skill_name_override(self, mocker):
        """Test skill upload with name override."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.create_skill_from_file.return_value = {
                    "skill_id": 1,
                    "name": "custom_name"
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                content = b"---\nname: original\ndescription: Original\n---\n# Content"
                response = client.post(
                    "/skills/upload",
                    files={"file": ("test.md", content, "text/markdown")},
                    data={"skill_name": "custom_name"},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 201


# ===== Get Skill Endpoint Tests =====
class TestGetSkillEndpoint:
    """Test GET /skills/{skill_name} endpoint."""

    def test_get_skill_success(self, mocker):
        """Test successful skill retrieval."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            mock_service = MagicMock()
            mock_service_class.return_value = mock_service
            mock_service.get_skill.return_value = {
                "skill_id": 1,
                "name": "test_skill",
                "description": "Test skill"
            }

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/test_skill")

            assert response.status_code == 200
            data = response.json()
            assert data["name"] == "test_skill"

    def test_get_skill_not_found(self, mocker):
        """Test skill not found."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            mock_service = MagicMock()
            mock_service_class.return_value = mock_service
            mock_service.get_skill.return_value = None

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/nonexistent")

            assert response.status_code == 404


class TestAssetOwnerSkillVisibility:
    """Test ASSET_OWNER skill visibility enforcement at the app layer."""

    def test_get_skill_file_tree_denied_for_non_asset_owner_tenant(self, mocker):
        """Non-asset-owner callers receive a denial payload for asset-owner skills."""
        asset_owner_tenant_id = "asset_owner_tenant_id"

        with patch("management.api.skill.skill.can_view_skill", return_value=False), \
             patch("management.api.skill.skill.get_current_user_id", return_value=("user123", "regular_tenant")), \
             patch("management.api.skill.skill.SkillService") as mock_service_class:
            mock_service = MagicMock()
            mock_service_class.return_value = mock_service
            mock_service.get_skill_visibility_metadata.return_value = {
                "tenant_id": asset_owner_tenant_id,
            }

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/ao_skill/files")

            assert response.status_code == 200
            assert response.json() == {"content": "您无权限查看"}
            mock_service.get_skill_file_tree.assert_not_called()


# ===== Update Skill Endpoint Tests =====
class TestUpdateSkillEndpoint:
    """Test PUT /skills/{skill_name} endpoint."""

    def test_update_skill_success(self, mocker):
        """Test successful skill update."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.repository.get_tool_ids_by_names.return_value = []
                mock_service.update_skill.return_value = {
                    "skill_id": 1,
                    "name": "updated_skill",
                    "description": "Updated description"
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.put(
                    "/skills/updated_skill",
                    json={"description": "Updated description"},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200

    def test_update_skill_not_found(self, mocker):
        """Test update non-existent skill."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.repository.get_tool_ids_by_names.return_value = []
                mock_service.update_skill.side_effect = SkillException("Skill not found: nonexistent")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.put(
                    "/skills/nonexistent",
                    json={"description": "Updated"},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 404

    def test_update_skill_no_fields(self, mocker):
        """Test update with no fields to update."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                # Set up update_skill to return a serializable dict
                mock_service.update_skill.return_value = {"name": "test_skill", "updated": True}

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.put(
                    "/skills/test_skill",
                    json={},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 400


# ===== Delete Skill Endpoint Tests =====
class TestDeleteSkillEndpoint:
    """Test DELETE /skills/{skill_name} endpoint."""

    def test_delete_skill_maps_authorization_denial_to_403(self, mocker):
        mocker.patch.object(skill_app, "get_current_user_id", return_value=("viewer", "tenant123"))
        service = mocker.patch.object(skill_app, "SkillService").return_value
        service.delete_skill.side_effect = skill_app.ForbiddenError("Not authorized to delete this skill")
        audit = mocker.patch.object(skill_app, "record_security_event")
        app = FastAPI()
        app.include_router(skill_app.router)

        response = TestClient(app).delete(
            "/skills/protected-skill", headers={"Authorization": "Bearer test-session"}
        )

        assert response.status_code == 403
        assert response.json()["detail"] == "Not authorized to delete this skill"
        service.delete_skill.assert_called_once_with("protected-skill", tenant_id="tenant123", user_id="viewer")
        audit.assert_not_called()

    def test_delete_skill_success(self, mocker):
        """Test successful skill deletion."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.delete_skill.return_value = True

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.delete(
                    "/skills/skill_to_delete",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200

    def test_delete_skill_not_found(self, mocker):
        """Test delete non-existent skill."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.delete_skill.side_effect = SkillException("Skill not found")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.delete(
                    "/skills/nonexistent",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 400


# ===== Get Skill File Tree Endpoint Tests =====
class TestGetSkillFileTreeEndpoint:
    """Test GET /skills/{skill_name}/files endpoint."""

    async def test_file_tree_only_loads_visibility_metadata(self, mocker):
        mocker.patch.object(skill_app, "get_current_user_id", return_value=("user", "tenant"))
        service = mocker.Mock()
        service.get_skill_visibility_metadata.return_value = {"tenant_id": "tenant"}
        service.get_skill_file_tree.return_value = {"name": "demo", "type": "directory", "children": []}
        mocker.patch.object(skill_app, "SkillService", return_value=service)

        response = await skill_app.get_skill_file_tree("demo", authorization="token")

        assert response.status_code == 200
        service.get_skill_visibility_metadata.assert_called_once_with("demo")
        service.get_skill.assert_not_called()

    def test_get_file_tree_success(self, mocker):
        """Test successful file tree retrieval."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            mock_service = MagicMock()
            mock_service_class.return_value = mock_service
            mock_service.get_skill_visibility_metadata.return_value = {"tenant_id": "tenant123"}
            mock_service.get_skill_file_tree.return_value = {
                "name": "test_skill",
                "type": "directory",
                "children": [
                    {"name": "SKILL.md", "type": "file"},
                    {"name": "scripts", "type": "directory"}
                ]
            }

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/test_skill/files")

            assert response.status_code == 200

    def test_get_file_tree_not_found(self, mocker):
        """Test file tree for non-existent skill."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            mock_service = MagicMock()
            mock_service_class.return_value = mock_service
            mock_service.get_skill_visibility_metadata.return_value = {"tenant_id": "tenant123"}
            mock_service.get_skill_file_tree.return_value = None

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/nonexistent/files")

            assert response.status_code == 404


# ===== Get Skill File Content Endpoint Tests =====
class TestGetSkillFileContentEndpoint:
    """Test GET /skills/{skill_name}/files/{file_path} endpoint."""

    def test_get_file_content_success(self, mocker):
        """Test successful file content retrieval."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            mock_service = MagicMock()
            mock_service_class.return_value = mock_service
            mock_service.get_skill_file_content.return_value = "# README content"

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/test_skill/files/README.md")

            assert response.status_code == 200
            data = response.json()
            assert "content" in data

    def test_get_file_content_not_found(self, mocker):
        """Test file content for non-existent file."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            mock_service = MagicMock()
            mock_service_class.return_value = mock_service
            mock_service.get_skill_file_content.return_value = None

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/test_skill/files/nonexistent.md")

            assert response.status_code == 404


# ===== Update Skill From File Endpoint Tests =====
class TestUpdateSkillFromFileEndpoint:
    """Test PUT /skills/{skill_name}/upload endpoint."""

    @pytest.mark.asyncio
    async def test_update_upload_preserves_app_exception(self, mocker):
        """Update uploads must preserve structured file-size errors."""
        mocker.patch(
            "management.api.skill.skill.get_current_user_id",
            return_value=("user123", "tenant123"),
        )
        mock_service = mocker.patch("management.api.skill.skill.SkillService").return_value
        mock_service.update_skill_from_file.side_effect = AppException("file", "too large")

        from fastapi import UploadFile

        upload = UploadFile(filename="skill.md", file=io.BytesIO(b"content"))
        with pytest.raises(AppException):
            await skill_app.update_skill_from_file(
                skill_name="skill",
                file=upload,
                authorization="token", http_request=None,
            )

    def test_update_skill_from_md_success(self, mocker):
        """Test successful skill update from MD file."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill_from_file.return_value = {
                    "skill_id": 1,
                    "name": "updated_skill"
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                content = b"""---
name: updated_skill
description: Updated description
---
# Content
"""
                response = client.put(
                    "/skills/updated_skill/upload",
                    files={"file": ("test.md", content, "text/markdown")},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200

    def test_update_skill_not_found(self, mocker):
        """Test update from file for non-existent skill."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill_from_file.side_effect = SkillException("Skill not found: nonexistent")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                content = b"---\nname: test\ndescription: Test\n---"
                response = client.put(
                    "/skills/nonexistent/upload",
                    files={"file": ("test.md", content, "text/markdown")},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 404

    def test_update_skill_from_file_forbidden(self, mocker):
        from management.api.skill.skill import ForbiddenError

        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill_from_file.side_effect = ForbiddenError(
                    "Not authorized"
                )

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)
                response = client.put(
                    "/skills/test/upload",
                    files={"file": ("test.md", b"# Skill", "text/markdown")},
                    headers={"Authorization": "Bearer token123"},
                )

                assert response.status_code == 403


# ===== Update Skill Instance Endpoint Tests =====
class TestUpdateSkillInstanceEndpoint:
    """Test POST /skills/instance/update endpoint."""

    @pytest.mark.asyncio
    @patch('management.api.skill.skill.require_agent_draft_edit')
    async def test_update_instance_success(self, mock_require_edit, mocker):
        """Test successful skill instance update."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.list_visible_skills.return_value = [
                    {"skill_id": 1, "name": "test_skill"}
                ]
                mock_service.create_or_update_skill_instance.return_value = {
                    "skill_id": 1,
                    "agent_id": 1
                }

                response = await skill_app.update_skill_instance(
                    SkillInstanceInfoRequest(
                        skill_id=1,
                        agent_id=1,
                        enabled=True,
                    ),
                    authorization="Bearer token123", http_request=None,
                )

                assert response.status_code == 200
                data = json.loads(response.body)
                assert "instance" in data

    @pytest.mark.asyncio
    @patch('management.api.skill.skill.require_agent_draft_edit')
    async def test_update_instance_skill_not_found(self, mock_require_edit, mocker):
        """Test update instance for non-existent skill."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.list_visible_skills.return_value = []

                with pytest.raises(skill_app.HTTPException) as exc_info:
                    await skill_app.update_skill_instance(
                        SkillInstanceInfoRequest(
                            skill_id=999,
                            agent_id=1,
                            enabled=True,
                        ),
                        authorization="Bearer token123", http_request=None,
                    )

                assert exc_info.value.status_code == 404
                assert exc_info.value.detail["code"] == "resource_not_visible"


# ===== List Skill Instances Endpoint Tests =====
class TestListSkillInstancesEndpoint:
    """Test GET /skills/instance/list endpoint."""

    def test_list_instances_success(self, mocker):
        """Test successful skill instances listing."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.list_skill_instances.return_value = [
                    {"skill_id": 1, "agent_id": 1, "enabled": True}
                ]
                mock_service.get_skill_by_id.return_value = {
                    "skill_id": 1,
                    "name": "test_skill",
                    "description": "Test",
                    "content": "# Test",
                    "params": {}
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/instance/list?agent_id=1",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200
                data = response.json()
                assert "instances" in data

    def test_list_instances_empty(self, mocker):
        """Test listing instances when none exist."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.list_skill_instances.return_value = []

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/instance/list?agent_id=1",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200


# ===== Get Skill Instance Endpoint Tests =====
class TestGetSkillInstanceEndpoint:
    """Test GET /skills/instance endpoint."""

    def test_get_instance_success(self, mocker):
        """Test successful skill instance retrieval."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.get_skill_instance.return_value = {
                    "skill_id": 1,
                    "agent_id": 1,
                    "enabled": True,
                    "version_no": 0
                }
                mock_service.get_skill_by_id.return_value = {
                    "skill_id": 1,
                    "name": "test_skill",
                    "description": "Test",
                    "content": "# Test",
                    "params": {}
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/instance?agent_id=1&skill_id=1",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200

    def test_get_instance_not_found(self, mocker):
        """Test instance not found."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                # Return None for not found
                mock_service.get_skill_instance.return_value = None

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/instance?agent_id=1&skill_id=999",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 404


# ===== Error Handling Tests =====
class TestErrorHandling:
    """Test error handling scenarios."""

    def test_unexpected_error_in_list_skills(self, mocker):
        """Test unexpected error handling in list_skills."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.list_visible_skills.side_effect = Exception("Unexpected error")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get("/skills", headers={"Authorization": "Bearer token123"})

            assert response.status_code == 500
            assert "Internal server error" in response.json()["detail"]

    def test_unexpected_error_in_get_skill(self, mocker):
        """Test unexpected error handling in get_skill."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            mock_service = MagicMock()
            mock_service_class.return_value = mock_service
            mock_service.get_skill.side_effect = SkillException("Error")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/test_skill")

            assert response.status_code == 500

    def test_unauthorized_in_create(self, mocker):
        """Test unauthorized error in create_skill."""
        from management.api.skill.skill import UnauthorizedError
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.side_effect = UnauthorizedError("No token")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.post(
                "/skills",
                json={"name": "test", "description": "Test", "content": "# Test"},
                headers={"Authorization": "Bearer invalid"}
            )

            assert response.status_code == 401


    def test_get_instance_not_found(self, mocker):
        """Test instance not found."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                # Return None for not found
                mock_service.get_skill_instance.return_value = None

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/instance?agent_id=1&skill_id=999",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 404


# ===== Update Skill Instance Endpoint Additional Tests =====
class TestUpdateSkillInstanceEndpointExtended:
    """Additional tests for POST /skills/instance/update endpoint."""

    @pytest.mark.asyncio
    @patch('management.api.skill.skill.require_agent_draft_edit')
    async def test_update_instance_validation_error(self, mock_require_edit, mocker):
        """Test update instance with validation error."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.list_visible_skills.return_value = [
                    {"skill_id": 1, "name": "test_skill"}
                ]
                mock_service.create_or_update_skill_instance.side_effect = SkillException("Validation failed")

                with pytest.raises(skill_app.HTTPException) as exc_info:
                    await skill_app.update_skill_instance(
                        SkillInstanceInfoRequest(
                            skill_id=1,
                            agent_id=1,
                            enabled=True,
                        ),
                        authorization="Bearer token123", http_request=None,
                    )

                assert exc_info.value.status_code == 400

    def test_update_instance_unauthorized(self, mocker):
        """Test update instance without authorization."""
        from management.api.skill.skill import UnauthorizedError
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.side_effect = UnauthorizedError("No token")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.post(
                "/skills/instance/update",
                json={
                    "skill_id": 1,
                    "agent_id": 1,
                    "enabled": True
                },
                headers={"Authorization": "Bearer invalid"}
            )

            assert response.status_code == 401


# ===== List Skill Instances Endpoint Additional Tests =====
class TestListSkillInstancesEndpointExtended:
    """Additional tests for GET /skills/instance/list endpoint."""

    def test_list_instances_with_skill_info(self, mocker):
        """Test listing instances with enriched skill info."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.list_skill_instances.return_value = [
                    {"skill_id": 1, "agent_id": 1, "enabled": True}
                ]
                mock_service.get_skill_by_id.return_value = {
                    "skill_id": 1,
                    "name": "skill1",
                    "description": "Desc",
                    "content": "# Content",
                    "params": {}
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/instance/list?agent_id=1",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200
                data = response.json()
                assert "instances" in data
                assert len(data["instances"]) == 1
                # Verify enrichment
                instance = data["instances"][0]
                assert instance.get("skill_name") == "skill1"

    def test_list_instances_with_version(self, mocker):
        """Test listing instances with specific version."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.list_skill_instances.return_value = [
                    {"skill_id": 1, "agent_id": 1, "version_no": 5}
                ]
                mock_service.get_skill_by_id.return_value = {
                    "skill_id": 1,
                    "name": "skill1",
                    "description": "Desc",
                    "content": "# Content",
                    "params": {}
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/instance/list?agent_id=1&version_no=5",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200


# ===== Get Skill Instance Endpoint Additional Tests =====
class TestGetSkillInstanceEndpointExtended:
    """Additional tests for GET /skills/instance endpoint."""

    def test_get_instance_with_enrichment(self, mocker):
        """Test instance retrieval with skill info enrichment."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.get_skill_instance.return_value = {
                    "skill_instance_id": 1,
                    "skill_id": 1,
                    "agent_id": 1,
                    "enabled": True,
                    "version_no": 0,
                    "config_values": {"instance_key": "instance_value"}
                }
                mock_service.get_skill_by_id.return_value = {
                    "skill_id": 1,
                    "name": "test_skill",
                    "description": "Test description",
                    "content": "# Test content",
                    "config_schemas": [{"name": "key", "type": "string"}],
                    "config_values": {"template_key": "template_value"}
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/instance?agent_id=1&skill_id=1",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200
                data = response.json()
                # Verify enrichment
                assert data.get("skill_name") == "test_skill"
                assert data.get("skill_description") == "Test description"
                assert data.get("skill_content") == "# Test content"
                assert data.get("config_schemas") == [{"name": "key", "type": "string"}]
                # Template defaults are returned together with saved per-agent values.
                assert data.get("config_values") == {
                    "template_key": "template_value",
                    "instance_key": "instance_value",
                }

    def test_get_instance_unauthorized(self, mocker):
        """Test instance retrieval without authorization."""
        from management.api.skill.skill import UnauthorizedError
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.side_effect = UnauthorizedError("No token")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get(
                "/skills/instance?agent_id=1&skill_id=1",
                headers={"Authorization": "Bearer invalid"}
            )

            assert response.status_code == 401


# ===== Error Handling Extended Tests =====
class TestErrorHandlingExtended:
    """Additional error handling test scenarios."""

    def test_skill_exception_409_in_create(self, mocker):
        """Test SkillException with 'already exists' returns 409."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.create_skill.side_effect = SkillException("Skill 'duplicate' already exists")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.post(
                    "/skills",
                    json={
                        "name": "duplicate",
                        "description": "Test",
                        "content": "# Test"
                    },
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 409

    def test_skill_exception_409_in_upload(self, mocker):
        """Test SkillException with 'already exists' in upload returns 409."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.create_skill_from_file.side_effect = SkillException("Skill 'zip_skill' already exists")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                content = b"---\nname: zip_skill\ndescription: Desc\n---"
                response = client.post(
                    "/skills/upload",
                    files={"file": ("test.md", content, "text/markdown")},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 409

    def test_unexpected_error_in_get_skill_instance(self, mocker):
        """Test unexpected error in get_skill_instance."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.get_skill_instance.side_effect = Exception("Unexpected error")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/instance?agent_id=1&skill_id=1",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 500

    def test_unexpected_error_in_list_instances(self, mocker):
        """Test unexpected error in list_skill_instances."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.list_skill_instances.side_effect = Exception("Unexpected error")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/instance/list?agent_id=1",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 500


# ===== Update Skill Endpoint Additional Tests =====
class TestUpdateSkillEndpointExtended:
    """Additional tests for PUT /skills/{skill_name} endpoint - field update variations."""

    def test_update_skill_with_tool_ids_and_tool_names(self, mocker):
        """Test update with both tool_ids and tool_names (both are ignored - returns 400)."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.put(
                    "/skills/test_skill",
                    json={"tool_ids": [1, 2], "tool_names": ["tool3", "tool4"]},
                    headers={"Authorization": "Bearer token123"}
                )

                # Tool_ids/tool_names are not handled - returns 400
                assert response.status_code == 400

    def test_update_skill_with_tool_names_only(self, mocker):
        """Test update with only tool_names (returns 400 - not supported)."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.put(
                    "/skills/test_skill",
                    json={"tool_names": ["tool5", "tool6"]},
                    headers={"Authorization": "Bearer token123"}
                )

                # Tool_names not supported - returns 400
                assert response.status_code == 400

    def test_update_skill_with_tags(self, mocker):
        """Test update skill with tags field."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill.return_value = {
                    "skill_id": 1,
                    "name": "test_skill",
                    "tags": ["tag1", "tag2"]
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.put(
                    "/skills/test_skill",
                    json={"tags": ["tag1", "tag2"]},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200

    def test_update_skill_with_source(self, mocker):
        """Test update skill with source field."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill.return_value = {
                    "skill_id": 1,
                    "name": "test_skill",
                    "source": "partner"
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.put(
                    "/skills/test_skill",
                    json={"source": "partner"},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200

    def test_update_skill_with_config_values(self, mocker):
        """Test update skill with config_values field."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill.return_value = {
                    "skill_id": 1,
                    "name": "test_skill",
                    "config_values": {"key": "value"}
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.put(
                    "/skills/test_skill",
                    json={"config_values": {"key": "value"}},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200

    def test_update_skill_unauthorized(self, mocker):
        """Test update skill without authorization."""
        from management.api.skill.skill import UnauthorizedError
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.side_effect = UnauthorizedError("No token")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.put(
                "/skills/test_skill",
                json={"description": "Updated"},
                headers={"Authorization": "Bearer invalid"}
            )

            assert response.status_code == 401

    def test_update_skill_service_exception(self, mocker):
        """Test update skill with generic SkillException (non-404)."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill.side_effect = SkillException("Update failed")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.put(
                    "/skills/test_skill",
                    json={"description": "Updated"},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 400

    def test_update_skill_unexpected_error(self, mocker):
        """Test update skill with unexpected error."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill.side_effect = Exception("Unexpected error")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.put(
                    "/skills/test_skill",
                    json={"description": "Updated"},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 500


# ===== Delete Skill Endpoint Additional Tests =====
class TestDeleteSkillEndpointExtended:
    """Additional tests for DELETE /skills/{skill_name} endpoint."""

    def test_delete_skill_unauthorized(self, mocker):
        """Test delete skill without authorization."""
        from management.api.skill.skill import UnauthorizedError
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.side_effect = UnauthorizedError("No token")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.delete(
                "/skills/test_skill",
                headers={"Authorization": "Bearer invalid"}
            )

            assert response.status_code == 401

    def test_delete_skill_unexpected_error(self, mocker):
        """Test delete skill with unexpected error."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.delete_skill.side_effect = Exception("Unexpected error")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.delete(
                    "/skills/test_skill",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 500


# ===== Get Skill Endpoint Additional Tests =====
class TestGetSkillEndpointExtended:
    """Additional tests for GET /skills/{skill_name} endpoint."""

    def test_get_skill_service_exception(self, mocker):
        """Test get skill with SkillException."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            mock_service = MagicMock()
            mock_service_class.return_value = mock_service
            mock_service.get_skill.side_effect = SkillException("Service error")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/test_skill")

            assert response.status_code == 500

    def test_get_skill_unexpected_error(self, mocker):
        """Test get skill with unexpected error."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            mock_service = MagicMock()
            mock_service_class.return_value = mock_service
            mock_service.get_skill.side_effect = Exception("Unexpected error")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/test_skill")

            assert response.status_code == 500


# ===== Get Skill File Tree Endpoint Additional Tests =====
class TestGetSkillFileTreeEndpointExtended:
    """Additional tests for GET /skills/{skill_name}/files endpoint."""

    def test_get_file_tree_service_exception(self, mocker):
        """Test file tree with SkillException."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            mock_service = MagicMock()
            mock_service_class.return_value = mock_service
            mock_service.get_skill_visibility_metadata.return_value = {"tenant_id": "tenant123"}
            mock_service.get_skill_file_tree.side_effect = SkillException("Service error")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/test_skill/files")

            assert response.status_code == 500

    def test_get_file_tree_unexpected_error(self, mocker):
        """Test file tree with unexpected error."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            mock_service = MagicMock()
            mock_service_class.return_value = mock_service
            mock_service.get_skill_visibility_metadata.return_value = {"tenant_id": "tenant123"}
            mock_service.get_skill_file_tree.side_effect = Exception("Unexpected error")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/test_skill/files")

            assert response.status_code == 500


# ===== Get Skill File Content Endpoint Additional Tests =====
class TestGetSkillFileContentEndpointExtended:
    """Additional tests for GET /skills/{skill_name}/files/{file_path} endpoint."""

    def test_get_file_content_service_exception(self, mocker):
        """Test file content with SkillException."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            mock_service = MagicMock()
            mock_service_class.return_value = mock_service
            mock_service.get_skill_file_content.side_effect = SkillException("Service error")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/test_skill/files/README.md")

            assert response.status_code == 500

    def test_get_file_content_unexpected_error(self, mocker):
        """Test file content with unexpected error."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            mock_service = MagicMock()
            mock_service_class.return_value = mock_service
            mock_service.get_skill_file_content.side_effect = Exception("Unexpected error")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/test_skill/files/README.md")

            assert response.status_code == 500

    def test_get_file_content_traversal_returns_forbidden(self):
        """Unsafe file paths should map to HTTP 403 without leaking local paths."""
        from management.api.skill.skill import ForbiddenError

        with patch("management.api.skill.skill.get_current_user_id", return_value=("user-1", "tenant-1")), \
                patch("management.api.skill.skill.SkillService") as mock_service_class:
            mock_service = MagicMock()
            mock_service_class.return_value = mock_service
            mock_service.get_skill.return_value = {"name": "test_skill", "tenant_id": "tenant-1"}
            mock_service.get_skill_file_content.side_effect = ForbiddenError("Unsafe local skill path")

            app = FastAPI()
            app.include_router(skill_app.router)
            response = TestClient(app).get("/skills/test_skill/files/scripts/secret.txt")

        assert response.status_code == 403
        assert response.json()["detail"] == "Unsafe local skill path"


# ===== Update Skill From File Endpoint Additional Tests =====
class TestUpdateSkillFromFileEndpointExtended:
    """Additional tests for PUT /skills/{skill_name}/upload endpoint."""

    def test_update_from_zip_file(self, mocker):
        """Test update skill from ZIP file."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill_from_file.return_value = {
                    "skill_id": 1,
                    "name": "updated_skill"
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                zip_buffer = io.BytesIO()
                with zipfile.ZipFile(zip_buffer, 'w') as zf:
                    zf.writestr("SKILL.md", "---\nname: updated_skill\ndescription: Updated\n---\n# Content")
                zip_buffer.seek(0)

                response = client.put(
                    "/skills/updated_skill/upload",
                    files={"file": ("skill.zip", zip_buffer.getvalue(), "application/zip")},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200

    def test_update_from_file_unauthorized(self, mocker):
        """Test update from file without authorization."""
        from management.api.skill.skill import UnauthorizedError
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.side_effect = UnauthorizedError("No token")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            content = b"---\nname: test\ndescription: Test\n---"
            response = client.put(
                "/skills/test/upload",
                files={"file": ("test.md", content, "text/markdown")},
                headers={"Authorization": "Bearer invalid"}
            )

            assert response.status_code == 401

    def test_update_from_file_service_exception(self, mocker):
        """Test update from file with generic SkillException."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill_from_file.side_effect = SkillException("Update failed")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                content = b"---\nname: test\ndescription: Test\n---"
                response = client.put(
                    "/skills/test/upload",
                    files={"file": ("test.md", content, "text/markdown")},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 400

    def test_update_from_file_unexpected_error(self, mocker):
        """Test update from file with unexpected error."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill_from_file.side_effect = Exception("Unexpected error")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                content = b"---\nname: test\ndescription: Test\n---"
                response = client.put(
                    "/skills/test/upload",
                    files={"file": ("test.md", content, "text/markdown")},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 500


# ===== Create Skill From File Endpoint Additional Tests =====
class TestCreateSkillFromFileEndpointExtended:
    """Additional tests for POST /skills/upload endpoint."""

    def test_upload_unauthorized(self, mocker):
        """Test upload without authorization."""
        from management.api.skill.skill import UnauthorizedError
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.side_effect = UnauthorizedError("No token")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            content = b"---\nname: test\ndescription: Test\n---"
            response = client.post(
                "/skills/upload",
                files={"file": ("test.md", content, "text/markdown")},
                headers={"Authorization": "Bearer invalid"}
            )

            assert response.status_code == 401

    def test_upload_service_exception(self, mocker):
        """Test upload with generic SkillException."""
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.create_skill_from_file.side_effect = SkillException("Upload failed")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                content = b"---\nname: test\ndescription: Test\n---"
                response = client.post(
                    "/skills/upload",
                    files={"file": ("test.md", content, "text/markdown")},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 400

    def test_upload_unexpected_error(self, mocker):
        """Test upload with unexpected error."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.create_skill_from_file.side_effect = Exception("Unexpected error")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                content = b"---\nname: test\ndescription: Test\n---"
                response = client.post(
                    "/skills/upload",
                    files={"file": ("test.md", content, "text/markdown")},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 500


# ===== Create Skill Endpoint Additional Tests =====
class TestCreateSkillEndpointExtended:
    """Additional tests for POST /skills endpoint."""

    def test_create_skill_unexpected_error(self, mocker):
        """Test create skill with unexpected error."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.create_skill.side_effect = Exception("Unexpected error")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.post(
                    "/skills",
                    json={
                        "name": "test",
                        "description": "Test",
                        "content": "# Test"
                    },
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 500


# ===== Update Skill Instance Endpoint Error Handling Tests =====
class TestUpdateSkillInstanceEndpointErrorHandling:
    """Error handling tests for POST /skills/instance/update endpoint."""

    @pytest.mark.asyncio
    async def test_update_instance_http_exception_propagation(self):
        """Test HTTPException is propagated unchanged."""
        expected_exception = skill_app.HTTPException(
            status_code=409,
            detail="Conflict",
        )

        with patch(
            'management.api.skill.skill.get_current_user_id',
            side_effect=expected_exception,
        ):
            with pytest.raises(skill_app.HTTPException) as exc_info:
                await skill_app.update_skill_instance(
                    SkillInstanceInfoRequest(
                        skill_id=1,
                        agent_id=1,
                        enabled=True,
                    ),
                    authorization="Bearer token123", http_request=None,
                )

        assert exc_info.value is expected_exception

    @pytest.mark.asyncio
    @patch('management.api.skill.skill.require_agent_draft_edit')
    async def test_update_instance_unexpected_error(self, mock_require_edit, mocker):
        """Test update instance with unexpected error."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.list_visible_skills.side_effect = Exception(
                    "Unexpected error"
                )

                with pytest.raises(skill_app.HTTPException) as exc_info:
                    await skill_app.update_skill_instance(
                        SkillInstanceInfoRequest(
                            skill_id=1,
                            agent_id=1,
                            enabled=True,
                        ),
                        authorization="Bearer token123", http_request=None,
                    )

                assert exc_info.value.status_code == 500
                assert exc_info.value.detail == "Internal server error"


# ===== List Skill Instances Endpoint Error Handling Tests =====
class TestListSkillInstancesEndpointErrorHandling:
    """Error handling tests for GET /skills/instance/list endpoint."""

    def test_list_instances_unauthorized(self, mocker):
        """Test list instances without authorization."""
        from management.api.skill.skill import UnauthorizedError
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.side_effect = UnauthorizedError("No token")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get(
                "/skills/instance/list?agent_id=1",
                headers={"Authorization": "Bearer invalid"}
            )

            assert response.status_code == 401


# ===== Get Skill Instance Endpoint Error Handling Tests =====
class TestGetSkillInstanceEndpointErrorHandling:
    """Error handling tests for GET /skills/instance endpoint."""

    def test_get_instance_http_exception_propagation(self, mocker):
        """Test HTTPException is propagated when instance not found."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.get_skill_instance.return_value = None

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/instance?agent_id=1&skill_id=999",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 404

    def test_get_instance_http_exception_from_service(self, mocker):
        """Test HTTPException from service layer is propagated."""
        from fastapi import HTTPException as FastAPIHTTPException
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.get_skill_instance.side_effect = FastAPIHTTPException(status_code=403, detail="Forbidden")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/instance?agent_id=1&skill_id=1",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 403


# ===== Update Skill Field Edge Case Tests =====
class TestUpdateSkillFieldEdgeCases:
    """Edge case tests for update skill field handling."""

    def test_update_skill_with_content_field(self, mocker):
        """Test update skill with content field (line 399)."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill.return_value = {
                    "skill_id": 1,
                    "name": "test_skill",
                    "content": "# Updated content"
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.put(
                    "/skills/test_skill",
                    json={"content": "# Updated content"},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200

    def test_update_skill_with_tool_ids_only(self, mocker):
        """Test update skill with tool_ids only (returns 400 - not supported)."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.put(
                    "/skills/test_skill",
                    json={"tool_ids": [1, 2]},
                    headers={"Authorization": "Bearer token123"}
                )

                # Tool_ids not supported in update - returns 400
                assert response.status_code == 400


# ===== List Official Skills Endpoint Tests =====
class TestListOfficialSkillsEndpoint:
    """Test GET /skills/official endpoint."""

    def test_list_official_skills_success(self, mocker):
        """Test successful listing of official skills."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.get_official_skills_with_status') as mock_func:
                mock_func.return_value = [
                    {"skill_id": 1, "name": "skill1", "source": "official", "status": "installable"},
                    {"skill_id": 2, "name": "skill2", "source": "official", "status": "installed"}
                ]

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/official",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200
                data = response.json()
                assert "skills" in data
                assert len(data["skills"]) == 2
                mock_func.assert_called_once_with(tenant_id="tenant123")

    def test_list_official_skills_empty(self, mocker):
        """Test listing official skills when none available."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.get_official_skills_with_status') as mock_func:
                mock_func.return_value = []

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/official",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200
                data = response.json()
                assert data["skills"] == []

    def test_list_official_skills_unauthorized(self, mocker):
        """Test listing official skills without auth returns 500 (no explicit UnauthorizedError handler)."""
        from management.api.skill.skill import UnauthorizedError
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.side_effect = UnauthorizedError("No token")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/official")

            # Endpoint returns 500 because it doesn't catch UnauthorizedError explicitly
            assert response.status_code == 500

    def test_list_official_skills_super_admin_with_tenant_id(self, mocker):
        """Test super admin listing official skills for a specific tenant via tenant_id query param."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("super_user", "super_tenant")
            with patch('management.api.skill.skill.get_official_skills_with_status') as mock_func:
                mock_func.return_value = [
                    {"skill_id": 1, "name": "admin_skill", "source": "official", "status": "installable"}
                ]

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/official?tenant_id=target_tenant",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200
                data = response.json()
                assert "skills" in data
                assert len(data["skills"]) == 1
                # Verify the function was called with the target tenant_id, not super_tenant
                mock_func.assert_called_once_with(tenant_id="target_tenant")

    def test_list_official_skills_error(self, mocker):
        """Test listing official skills with error."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.get_official_skills_with_status') as mock_func:
                mock_func.side_effect = Exception("Database error")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/official",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 500


# ===== Install Skills Endpoint Tests =====
class TestInstallSkillsEndpoint:
    """Test POST /skills/install endpoint."""

    @pytest.mark.asyncio
    async def test_install_skills_preserves_app_exception(self, mocker):
        """Official Skill installation must preserve tenant quota errors."""
        mocker.patch(
            "management.api.skill.skill.get_current_user_id",
            return_value=("user123", "tenant123"),
        )
        mocker.patch(
            "management.api.skill.skill.install_skills_from_zip_for_tenant",
            side_effect=AppException("quota", "limit reached"),
        )

        request = skill_app_management_skill_skill_skill.InstallSkillsRequest(skill_names=["skill"])
        with pytest.raises(AppException):
            await skill_app.install_skills(request=request, http_request=None, authorization="token")

    def test_install_skills_success(self, mocker):
        """Test successful skill installation."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.install_skills_from_zip_for_tenant') as mock_install:
                mock_install.return_value = ["skill1", "skill2"]

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.post(
                    "/skills/install",
                    json={"skill_names": ["skill1", "skill2"], "locale": "zh"},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200
                data = response.json()
                assert data["message"] == "Skills installed successfully"
                assert data["installed"] == ["skill1", "skill2"]
                assert data["total"] == 2
                mock_install.assert_called_once()
                call_kwargs = mock_install.call_args
                assert call_kwargs.kwargs["tenant_id"] == "tenant123"
                assert call_kwargs.kwargs["user_id"] == "user123"

    def test_install_skills_empty_list(self, mocker):
        """Test installing empty skill list."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.install_skills_from_zip_for_tenant') as mock_install:
                mock_install.return_value = []

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.post(
                    "/skills/install",
                    json={"skill_names": []},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200
                data = response.json()
                assert data["total"] == 0

    def test_install_skills_unauthorized(self, mocker):
        """Test installing skills without auth returns 500 (no explicit UnauthorizedError handler)."""
        from management.api.skill.skill import UnauthorizedError
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.side_effect = UnauthorizedError("No token")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.post(
                "/skills/install",
                json={"skill_names": ["skill1"]}
            )

            # Endpoint returns 500 because it doesn't catch UnauthorizedError explicitly
            assert response.status_code == 500

    def test_install_skills_super_admin_with_tenant_id(self, mocker):
        """Test super admin installing skills for a specific tenant via tenant_id query param."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("super_user", "super_tenant")
            with patch('management.api.skill.skill.install_skills_from_zip_for_tenant') as mock_install:
                mock_install.return_value = ["skill1"]

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.post(
                    "/skills/install?tenant_id=target_tenant",
                    json={"skill_names": ["skill1"], "locale": "en"},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200
                data = response.json()
                assert data["message"] == "Skills installed successfully"
                assert data["installed"] == ["skill1"]
                # Verify the function was called with the target tenant_id, not super_tenant
                mock_install.assert_called_once()
                call_kwargs = mock_install.call_args
                assert call_kwargs.kwargs["tenant_id"] == "target_tenant"
                assert call_kwargs.kwargs["user_id"] == "super_user"

    def test_install_skills_error(self, mocker):
        """Test installing skills with error."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.install_skills_from_zip_for_tenant') as mock_install:
                mock_install.side_effect = Exception("Installation failed")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.post(
                    "/skills/install",
                    json={"skill_names": ["skill1"]},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 500


# ===== Scan Skill Endpoint Tests =====
class TestScanSkillEndpoint:
    """Test GET /skills/scan_skill endpoint."""

    def test_scan_skill_success(self, mocker):
        """Test successful skill scan."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            async def mock_update(*args, **kwargs):
                return None
            with patch('management.api.skill.skill.update_skill_list', side_effect=mock_update):
                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/scan_skill",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200
                data = response.json()
                assert data["status"] == "success"
                assert "message" in data

    def test_scan_skill_unauthorized(self, mocker):
        """Test scanning skills without auth returns 500 (no explicit UnauthorizedError handler)."""
        from management.api.skill.skill import UnauthorizedError
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.side_effect = UnauthorizedError("No token")

            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)

            response = client.get("/skills/scan_skill")

            # Endpoint returns 500 because it doesn't catch UnauthorizedError explicitly
            assert response.status_code == 500

    def test_scan_skill_error(self, mocker):
        """Test scanning skills with error."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.services.skill.transfer.update_skill_list', new_callable=AsyncMock) as mock_update:
                mock_update.side_effect = Exception("Scan failed")

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.get(
                    "/skills/scan_skill",
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 500


# ===== Update Skill Instance with config_values merge tests =====
class TestUpdateSkillInstanceWithConfigMerge:
    """Test config_values merge in update skill instance."""

    @pytest.mark.asyncio
    @patch('management.api.skill.skill.require_agent_draft_edit')
    async def test_update_instance_with_config_values_merge(self, mock_require_edit, mocker):
        """Test instance update with config_values merges with template defaults (lines 368-371)."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                skill = {
                    "skill_id": 1,
                    "name": "test_skill",
                    "description": "Test",
                    "content": "# Test",
                    "config_schemas": [{"name": "key1", "type": "string"}],
                    "config_values": {"template_key": "template_value"}
                }
                mock_service.list_visible_skills.return_value = [skill]
                mock_service.create_or_update_skill_instance.return_value = {
                    "skill_id": 1,
                    "agent_id": 1,
                    "enabled": True,
                    "config_values": {"instance_key": "instance_value"}
                }

                response = await skill_app.update_skill_instance(
                    SkillInstanceInfoRequest(
                        skill_id=1,
                        agent_id=1,
                        enabled=True,
                    ),
                    authorization="Bearer token123", http_request=None,
                )

                assert response.status_code == 200
                data = json.loads(response.body)
                assert "instance" in data
                assert data["instance"]["config_values"] == {
                    "template_key": "template_value",
                    "instance_key": "instance_value",
                }


# ===== Update Skill with config_schemas tests =====
class TestUpdateSkillWithConfigSchemas:
    """Test update skill with config_schemas field."""

    def test_update_skill_with_config_schemas(self, mocker):
        """Test update skill with config_schemas (line 482)."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill.return_value = {
                    "skill_id": 1,
                    "name": "test_skill",
                    "config_schemas": {"param1": {"type": "string"}}
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.put(
                    "/skills/test_skill",
                    json={"config_schemas": {"param1": {"type": "string"}}},
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200


# ===== Update Skill with files tests =====
class TestUpdateSkillWithFiles:
    """Test update skill with files field."""

    def test_update_skill_with_files(self, mocker):
        """Test update skill with files (line 486)."""
        with patch('management.api.skill.skill.SkillService') as mock_service_class:
            with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
                mock_auth.return_value = ("user123", "tenant123")
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill.return_value = {
                    "skill_id": 1,
                    "name": "test_skill"
                }

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                response = client.put(
                    "/skills/test_skill",
                    json={
                        "files": [
                            {"path": "script.py", "content": "# script content"}
                        ]
                    },
                    headers={"Authorization": "Bearer token123"}
                )

                assert response.status_code == 200


# ===== Build Model Config From Tenant Tests =====
class TestGetSkillByIdEndpoint:
    def test_get_skill_by_id_success(self, mocker):
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.get_skill_by_id.return_value = {
                    "skill_id": 1, "name": "test_skill", "description": "A test skill"
                }
                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)
                response = client.get("/skills/1", headers={"Authorization": "Bearer token123"})
                assert response.status_code == 200
                assert response.json()["name"] == "test_skill"
                mock_service_class.assert_called_once_with(tenant_id="tenant123")
                mock_service.get_skill_by_id.assert_called_once_with(1, tenant_id="tenant123")

    def test_get_skill_by_id_not_found(self, mocker):
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.get_skill_by_id.return_value = None
                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)
                response = client.get("/skills/1", headers={"Authorization": "Bearer token123"})
                assert response.status_code == 404

    def test_get_skill_by_id_skill_exception(self, mocker):
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.get_skill_by_id.side_effect = SkillException("Internal error")
                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)
                response = client.get("/skills/1", headers={"Authorization": "Bearer token123"})
                assert response.status_code == 500

    def test_get_skill_by_id_unexpected_error(self, mocker):
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.get_skill_by_id.side_effect = Exception("Unexpected error")
                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)
                response = client.get("/skills/1", headers={"Authorization": "Bearer token123"})
                assert response.status_code == 500


# ===== Asset Owner Skill Visibility Tests =====
class TestAssetOwnerSkillVisibility:
    """Test asset owner skill view denial helper function."""

    def test_asset_owner_skill_view_denied_response_returns_json_when_cannot_view(self, mocker):
        """Test _asset_owner_skill_view_denied_response returns denial JSON when tenant cannot view."""
        with patch('management.api.skill.skill.can_view_skill') as mock_can_view:
            mock_can_view.return_value = False  # Cannot view

            from management.api.skill.skill import _asset_owner_skill_view_denied_response
            skill = {"tenant_id": "other_tenant"}
            result = _asset_owner_skill_view_denied_response(skill, "my_tenant")

            assert result is not None
            # The response should contain "content" key with Chinese text for "No permission to view"
            import json
            response_data = json.loads(result.body)
            assert "content" in response_data

    def test_asset_owner_skill_view_denied_response_returns_none_when_can_view(self, mocker):
        """Test _asset_owner_skill_view_denied_response returns None when tenant can view."""
        with patch('management.api.skill.skill.can_view_skill') as mock_can_view:
            mock_can_view.return_value = True  # Can view

            from management.api.skill.skill import _asset_owner_skill_view_denied_response
            skill = {"tenant_id": "other_tenant"}
            result = _asset_owner_skill_view_denied_response(skill, "my_tenant")

            assert result is None

    def test_asset_owner_skill_view_denied_response_returns_none_when_skill_none(self, mocker):
        """Test _asset_owner_skill_view_denied_response returns None when skill is None."""
        from management.api.skill.skill import _asset_owner_skill_view_denied_response
        result = _asset_owner_skill_view_denied_response(None, "my_tenant")
        assert result is None

    def test_asset_owner_skill_view_denied_returns_none_when_same_tenant(self, mocker):
        """Test _asset_owner_skill_view_denied_response returns None when tenants match."""
        from management.api.skill.skill import _asset_owner_skill_view_denied_response
        skill = {"tenant_id": "same_tenant"}
        result = _asset_owner_skill_view_denied_response(skill, "same_tenant")
        assert result is None


# ===== Build Skill Update Data Tests =====
class TestBuildSkillUpdateData:
    """Test _build_skill_update_data helper function."""

    def test_build_skill_update_data_with_all_fields(self, mocker):
        """Test _build_skill_update_data with all fields provided."""
        from management.api.skill.skill import _build_skill_update_data

        mock_file_data = MagicMock()
        mock_file_data.model_dump.return_value = {"path": "test.py", "content": "code"}

        request = MagicMock()
        request.name = "new_name"
        request.description = "new description"
        request.content = "# new content"
        request.tags = ["tag1", "tag2"]
        request.source = "partner"
        request.config_schemas = {"key": "value"}
        request.config_values = {"param": "val"}
        request.files = [mock_file_data]
        request.group_ids = [10, 20]
        request.ingroup_permission = "READ_ONLY"

        result = _build_skill_update_data(request)

        assert result["name"] == "new_name"
        assert result["description"] == "new description"
        assert result["content"] == "# new content"
        assert result["tags"] == ["tag1", "tag2"]
        assert result["source"] == "partner"
        assert result["config_schemas"] == {"key": "value"}
        assert result["config_values"] == {"param": "val"}
        assert result["files"] == [{"path": "test.py", "content": "code"}]
        assert result["group_ids"] == [10, 20]
        assert result["ingroup_permission"] == "READ_ONLY"

    def test_build_skill_update_data_with_partial_fields(self, mocker):
        """Test _build_skill_update_data with only some fields provided."""
        from management.api.skill.skill import _build_skill_update_data

        request = MagicMock()
        request.name = None
        request.description = "only description"
        request.content = None
        request.tags = None
        request.source = None
        request.config_schemas = None
        request.config_values = None
        request.files = None
        request.group_ids = None
        request.ingroup_permission = None

        result = _build_skill_update_data(request)

        assert "name" not in result
        assert result["description"] == "only description"
        assert "content" not in result

    def test_build_skill_update_data_with_empty_files(self, mocker):
        """Test _build_skill_update_data when files is an empty list (still gets included)."""
        from management.api.skill.skill import _build_skill_update_data

        request = MagicMock()
        request.name = "test"
        request.description = "desc"
        request.content = "content"
        request.tags = []
        request.source = "custom"
        request.config_schemas = None
        request.config_values = None
        request.files = []  # Empty list is not None, so it gets included
        request.group_ids = None
        request.ingroup_permission = None

        result = _build_skill_update_data(request)

        # Empty list is still included because None check passes
        assert result["files"] == []


# ===== Get Skill File Tree Asset Owner Tests =====
class TestGetSkillFileTreeAssetOwner:
    """Test asset owner denial in get_skill_file_tree endpoint."""

    def test_get_file_tree_denied_for_non_asset_owner(self, mocker):
        """Test file tree access denied when tenant cannot view skill."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.get_skill_visibility_metadata.return_value = {"tenant_id": "other_tenant"}

                with patch('management.api.skill.skill.can_view_skill') as mock_can_view:
                    mock_can_view.return_value = False

                    app = FastAPI()
                    app.include_router(skill_app.router)
                    client = TestClient(app)

                    response = client.get(
                        "/skills/test_skill/files",
                        headers={"Authorization": "Bearer token123"}
                    )

                    assert response.status_code == 200
                    assert response.json() == {"content": "您无权限查看"}


# ===== Get Skill File Content Asset Owner Tests =====
class TestGetSkillFileContentAssetOwner:
    """Test asset owner denial in get_skill_file_content endpoint."""

    def test_get_file_content_denied_for_non_asset_owner(self, mocker):
        """Test file content access denied when tenant cannot view skill."""
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.get_skill.return_value = {"tenant_id": "other_tenant"}

                with patch('management.api.skill.skill.can_view_skill') as mock_can_view:
                    mock_can_view.return_value = False

                    app = FastAPI()
                    app.include_router(skill_app.router)
                    client = TestClient(app)

                    response = client.get(
                        "/skills/test_skill/files/readme.md",
                        headers={"Authorization": "Bearer token123"}
                    )

                    assert response.status_code == 200
                    assert response.json() == {"content": "您无权限查看"}


    def test_update_skill_by_id_success(self, mocker):
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill_by_id.return_value = {
                    "skill_id": 1, "name": "updated_skill", "description": "Updated"
                }
                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)
                response = client.put(
                    "/skills/1", json={"description": "Updated"},
                    headers={"Authorization": "Bearer token123"}
                )
                assert response.status_code == 200
                assert response.json()["description"] == "Updated"
                mock_service_class.assert_called_once_with(tenant_id="tenant123")
                mock_service.update_skill_by_id.assert_called_once_with(
                    1,
                    {"description": "Updated"},
                    tenant_id="tenant123",
                    user_id="user123",
                )

    def test_update_skill_by_id_no_fields(self, mocker):
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)
                response = client.put(
                    "/skills/1", json={},
                    headers={"Authorization": "Bearer token123"}
                )
                assert response.status_code == 400

    def test_update_skill_by_id_not_found(self, mocker):
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill_by_id.side_effect = SkillException("Skill not found: 999")
                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)
                response = client.put(
                    "/skills/1", json={"description": "Updated"},
                    headers={"Authorization": "Bearer token123"}
                )
                assert response.status_code == 404

    def test_update_skill_by_id_skill_exception_generic(self, mocker):
        from management.api.skill.skill import SkillException
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill_by_id.side_effect = SkillException("Update failed")
                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)
                response = client.put(
                    "/skills/1", json={"description": "Updated"},
                    headers={"Authorization": "Bearer token123"}
                )
                assert response.status_code == 400

    def test_update_skill_by_id_forbidden(self, mocker):
        from management.api.skill.skill import ForbiddenError
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill_by_id.side_effect = ForbiddenError("Not authorized")
                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)
                response = client.put(
                    "/skills/1", json={"description": "Updated"},
                    headers={"Authorization": "Bearer token123"}
                )
                assert response.status_code == 403

    def test_update_skill_by_id_unauthorized(self, mocker):
        from management.api.skill.skill import UnauthorizedError
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.side_effect = UnauthorizedError("Invalid token")
            app = FastAPI()
            app.include_router(skill_app.router)
            client = TestClient(app)
            response = client.put(
                "/skills/1", json={"description": "Updated"},
                headers={"Authorization": "Bearer invalid"}
            )
            assert response.status_code == 401

    def test_update_skill_by_id_unexpected_error(self, mocker):
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill_by_id.side_effect = Exception("Unexpected error")
                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)
                response = client.put(
                    "/skills/1", json={"description": "Updated"},
                    headers={"Authorization": "Bearer token123"}
                )
                assert response.status_code == 500

    def test_update_skill_by_id_with_multiple_fields(self, mocker):
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.update_skill_by_id.return_value = {
                    "skill_id": 1, "name": "updated_skill",
                    "description": "Updated", "content": "# Content",
                    "tags": ["tag1"], "source": "partner",
                    "config_schemas": {"key": "val"},
                    "config_values": {"key": "val"},
                    "files": [{"path": "a.py", "content": "code"}]
                }
                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)
                response = client.put(
                    "/skills/1",
                    json={
                        "name": "updated_skill",
                        "description": "Updated",
                        "content": "# Content",
                        "tags": ["tag1"],
                        "source": "partner",
                        "config_schemas": {"key": "val"},
                        "config_values": {"key": "val"},
                        "files": [{"path": "a.py", "content": "code"}]
                    },
                    headers={"Authorization": "Bearer token123"}
                )
                assert response.status_code == 200
                mock_service.update_skill_by_id.assert_called_once_with(
                    1,
                    {
                        "name": "updated_skill",
                        "description": "Updated",
                        "content": "# Content",
                        "tags": ["tag1"],
                        "source": "partner",
                        "config_schemas": {"key": "val"},
                        "config_values": {"key": "val"},
                        "files": [{"path": "a.py", "content": "code"}],
                    },
                    tenant_id="tenant123",
                    user_id="user123",
                )


class TestSkillAppCoverageGaps:
    def test_asset_owner_view_denied_response(self):
        with patch('management.api.skill.skill.can_view_skill', return_value=False):
            response = skill_app._asset_owner_skill_view_denied_response(
                {"tenant_id": "owner-tenant"}, "requester-tenant"
            )

        assert response.media_type == "application/json"
        assert response.body.decode() == '{"content":"您无权限查看"}'

    def test_asset_owner_view_allowed_and_missing_skill(self):
        with patch('management.api.skill.skill.can_view_skill', return_value=True):
            assert skill_app._asset_owner_skill_view_denied_response(
                {"tenant_id": "owner-tenant"}, "requester-tenant"
            ) is None
        assert skill_app._asset_owner_skill_view_denied_response(None, "requester-tenant") is None

    def test_build_skill_update_data_includes_non_null_fields_and_files(self):
        request = skill_app.SkillUpdateRequest(
            name="renamed",
            description="description",
            tags=["tag"],
            files=[{"path": "README.md", "content": "content"}],
        )

        assert skill_app._build_skill_update_data(request) == {
            "name": "renamed",
            "description": "description",
            "tags": ["tag"],
            "files": [{"path": "README.md", "content": "content"}],
        }

    def test_build_skill_update_data_includes_all_supported_fields(self):
        request = skill_app.SkillUpdateRequest(
            name="new-name",
            grant={"scope": "groups", "items": [{"group_id": 1, "action": "edit"}]},
            group_ids=[1],
            ingroup_permission="read",
            config_schemas={"key": {"type": "string"}},
            config_values={"key": "value"},
        )

        result = skill_app._build_skill_update_data(request)

        assert result == {
            "name": "new-name",
            "grant": {"scope": "groups", "items": [{"group_id": 1, "action": "edit"}]},
            "group_ids": [1],
            "ingroup_permission": "read",
            "config_schemas": {"key": {"type": "string"}},
            "config_values": {"key": "value"},
        }


class TestSkillAppRequestDataCoverage:
    def test_build_skill_update_data_omits_none_fields_and_keeps_empty_files(self):
        request = skill_app.SkillUpdateRequest(files=[])

        assert skill_app._build_skill_update_data(request) == {"files": []}


class TestSkillAppRemainingExceptionMappings:
    """Cover endpoint-specific status mappings and early not-found returns."""

    @pytest.mark.asyncio
    async def test_create_skill_from_file_maps_forbidden_to_403(self, mocker):
        mocker.patch.object(
            skill_app, "get_current_user_id", side_effect=skill_app.ForbiddenError("denied")
        )
        upload = MagicMock()

        with pytest.raises(skill_app.HTTPException) as exc_info:
            await skill_app.create_skill_from_file(file=upload, http_request=None, authorization="token")

        assert exc_info.value.status_code == 403
        assert exc_info.value.detail == "denied"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("endpoint", "service_method"),
        [
            (skill_app.get_skill_file_tree, "get_skill_file_tree"),
            (skill_app.get_skill_file_content, "get_skill_file_content"),
        ],
    )
    async def test_file_endpoints_return_404_when_skill_is_missing(
        self, mocker, endpoint, service_method
    ):
        mocker.patch.object(skill_app, "get_current_user_id", return_value=("user", "tenant"))
        service = MagicMock()
        service.get_skill.return_value = None
        service.get_skill_visibility_metadata.return_value = None
        mocker.patch.object(skill_app, "SkillService", return_value=service)

        kwargs = {"skill_name": "missing", "http_request": None, "authorization": "token"}
        if endpoint is skill_app.get_skill_file_content:
            kwargs["file_path"] = "README.md"
        with pytest.raises(skill_app.HTTPException) as exc_info:
            await endpoint(**kwargs)

        assert exc_info.value.status_code == 404
        getattr(service, service_method).assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("endpoint", "error", "expected_status"),
        [
            (skill_app.get_skill_file_tree, skill_app.UnauthorizedError("unauthorized"), 401),
            (skill_app.get_skill_file_tree, skill_app.ForbiddenError("forbidden"), 403),
            (skill_app.get_skill_file_content, skill_app.UnauthorizedError("unauthorized"), 401),
            (
                skill_app.get_skill_file_content,
                skill_app.UnsupportedSkillFilePreview("unsupported"),
                415,
            ),
        ],
    )
    async def test_file_endpoints_map_expected_errors(
        self, mocker, endpoint, error, expected_status
    ):
        mocker.patch.object(skill_app, "get_current_user_id", side_effect=error)

        kwargs = {"skill_name": "demo", "http_request": None, "authorization": "token"}
        if endpoint is skill_app.get_skill_file_content:
            kwargs["file_path"] = "README.md"
        with pytest.raises(skill_app.HTTPException) as exc_info:
            await endpoint(**kwargs)

        assert exc_info.value.status_code == expected_status
        assert exc_info.value.detail == str(error)

    @pytest.mark.asyncio
    async def test_update_skill_maps_forbidden_to_403(self, mocker):
        mocker.patch.object(
            skill_app, "get_current_user_id", side_effect=skill_app.ForbiddenError("denied")
        )

        with pytest.raises(skill_app.HTTPException) as exc_info:
            await skill_app.update_skill(
                skill_name="demo",
                request=skill_app.SkillUpdateRequest(description="updated"),
                authorization="token", http_request=None,
            )

        assert exc_info.value.status_code == 403



def test_export_visible_skill_returns_an_attachment(mocker):
    mocker.patch.object(skill_app, "get_current_user_id", return_value=("owner", "tenant"))
    service = mocker.patch.object(skill_app, "SkillService").return_value
    service.export_visible_skill.return_value = b"zip payload"
    app = FastAPI()
    app.include_router(skill_app.router)

    response = TestClient(app).get("/skills/7/export")

    assert response.status_code == 200
    assert response.content == b"zip payload"
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == 'attachment; filename="skill-7.zip"'
    assert response.headers["cache-control"] == "no-store"
    service.export_visible_skill.assert_called_once_with(7, "owner", "tenant")


# ===== Security Audit Entries =====
class TestSkillAuditEntries:
    """Security audit entries emitted by skill management endpoints."""

    def test_create_emits_audit_entry_without_content(self, mocker, caplog):
        """Successful create records name/source, never the skill body."""
        import logging
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.create_skill.return_value = {"skill_id": 5, "name": "my-skill"}

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                with caplog.at_level(logging.INFO, logger="audit.security"):
                    response = client.post(
                        "/skills",
                        headers={"Authorization": "Bearer token123"},
                        json={"name": "my-skill", "description": "desc",
                              "content": "secret skill body"},
                    )

        assert response.status_code == 201
        messages = [record.getMessage() for record in caplog.records
                    if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=skill_create" in messages[0]
        assert "result=success" in messages[0]
        assert "user_id=user123" in messages[0]
        assert '"skill_name":"my-skill"' in messages[0]
        assert '"source":"custom"' in messages[0]
        assert "secret skill body" not in messages[0]

    def test_upload_emits_audit_entry_without_file_content(self, mocker, caplog):
        """Successful upload records filename/source, never the file bytes."""
        import logging
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service
                mock_service.create_skill_from_file.return_value = {"skill_id": 6}

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                with caplog.at_level(logging.INFO, logger="audit.security"):
                    response = client.post(
                        "/skills/upload",
                        headers={"Authorization": "Bearer token123"},
                        files={"file": ("SKILL.md", b"secret file body", "text/markdown")},
                        data={"skill_name": "file-skill"},
                    )

        assert response.status_code == 201
        messages = [record.getMessage() for record in caplog.records
                    if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=skill_upload" in messages[0]
        assert '"filename":"SKILL.md"' in messages[0]
        assert '"skill_name":"file-skill"' in messages[0]
        assert "secret file body" not in messages[0]

    def test_delete_emits_audit_entry(self, mocker, caplog):
        """Successful delete records the removed skill name."""
        import logging
        with patch('management.api.skill.skill.get_current_user_id') as mock_auth:
            mock_auth.return_value = ("user123", "tenant123")
            with patch('management.api.skill.skill.SkillService') as mock_service_class:
                mock_service = MagicMock()
                mock_service_class.return_value = mock_service

                app = FastAPI()
                app.include_router(skill_app.router)
                client = TestClient(app)

                with caplog.at_level(logging.INFO, logger="audit.security"):
                    response = client.delete(
                        "/skills/old-skill",
                        headers={"Authorization": "Bearer token123"},
                    )

        assert response.status_code == 200
        messages = [record.getMessage() for record in caplog.records
                    if record.name == "audit.security"]
        assert len(messages) == 1
        assert "event=skill_delete" in messages[0]
        assert '"skill_name":"old-skill"' in messages[0]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
