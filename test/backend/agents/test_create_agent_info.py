# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from test.common.contract_stubs import install_shared_contract_stub
from test.common.contract_stubs import install_business_contract_stubs
import asyncio
import pytest
import sys
import types
import importlib.util
from pathlib import Path
from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, patch, Mock, PropertyMock, ANY
import nexent.core.agent_names  # noqa: F401 - Load before dependency namespace stubs.
from nexent.memory import models as runtime_memory_models

# Load the real compatibility helpers before this fixture replaces SDK model packages.
import nexent.core.model_service.compatibility.legacy_config
import infrastructure.agent_tool_config
import infrastructure.model_adapter
from infrastructure import mcp_execution
from nexent.core.agents.contracts.config import ModelConfig as RuntimeModelConfig
import contracts.agentos
from contracts.errors.exceptions import ValidationError as SkillValidationError
from infrastructure.workspace_paths import create_run_workspace
from management.services.agent.preparation import evaluation_snapshot
from test.backend.configuration.helpers import system_config_snapshot

from test.common.test_mocks import bootstrap_test_env

env_state = bootstrap_test_env()
consts_const = env_state["mock_const"]
consts_const.RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS = 120
consts_const.MEMORY_QUERY_TIMEOUT_SECONDS = 9.0
consts_const.NEXENT_TOOL_FASTPATH_ENABLED = False
consts_const.NEXENT_TOOL_FASTPATH_ALLOWED_TOOLS = (
    "KnowledgeBaseSearchTool", "ReadSkillMdTool", "ReadSkillConfigTool", "AidpSearchTool",
)

# Mock contracts.agent module with HistoryItem class
from typing import List, Optional, Dict, Any
from pydantic import BaseModel

class HistoryItem(BaseModel):
    role: str
    content: str
    minio_files: Optional[List[Dict[str, Any]]] = None


class AgentHistory(BaseModel):
    role: str
    content: str


class ValidationError(Exception):
    """Mock ValidationError for testing."""
    pass


class WorkbenchError(ValidationError):
    """Safe runtime boundary error used by the generation overlay."""

    def __init__(self, code, status_code=422):
        self.code = code
        self.status_code = status_code
        super().__init__(code)


class MCPConnectionError(Exception):
    """Mock MCPConnectionError for testing."""
    pass


class NotFoundException(Exception):
    """Mock NotFoundException for testing."""
    pass


class ToolExecutionException(Exception):
    """Mock ToolExecutionException for testing."""
    pass


consts_model_module = types.ModuleType("contracts.agent")
consts_model_module.HistoryItem = HistoryItem


class MockAgentToolParamsRequest(BaseModel):
    """Mock for AgentToolParamsRequest."""
    tools: Dict[str, Dict[str, Any]] = {}


class MockToolParamsRequest(BaseModel):
    """Mock for ToolParamsRequest."""
    agents: Dict[str, MockAgentToolParamsRequest] = {}


consts_model_module.HistoryItem = HistoryItem
consts_model_module.AgentToolParamsRequest = MockAgentToolParamsRequest
consts_model_module.ToolParamsRequest = MockToolParamsRequest
install_business_contract_stubs(consts_model_module)
_catalog_stub = types.ModuleType("contracts.constants.constants")
_catalog_stub.CATALOG = {}
install_shared_contract_stub(_catalog_stub, 'model_catalog')

# Mock contracts.errors.exceptions module with ValidationError
consts_exceptions_module = types.ModuleType("contracts.errors.exceptions")
consts_exceptions_module.ValidationError = ValidationError
consts_exceptions_module.WorkbenchError = WorkbenchError
class RunModelControlsError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)

consts_exceptions_module.RunModelControlsError = RunModelControlsError
consts_exceptions_module.MCPConnectionError = MCPConnectionError
consts_exceptions_module.NotFoundException = NotFoundException
consts_exceptions_module.ToolExecutionException = ToolExecutionException
install_shared_contract_stub(consts_exceptions_module, 'exceptions')

consts_tool_labels_module = types.ModuleType("contracts.constants.constants")
consts_tool_labels_module.SYSTEM_MANAGED_TOOL_NAMES = frozenset({
    "store_memory",
    "search_memory",
    "download_from_s3",
    "upload_to_s3",
    "parallel_executor",
})
install_shared_contract_stub(consts_tool_labels_module, 'tool_labels')

# Also add model and exceptions to consts module attributes
consts_module = sys.modules.get("consts")
if consts_module:
    setattr(consts_module, "model", consts_model_module)
    setattr(consts_module, "exceptions", consts_exceptions_module)
    setattr(consts_module, "tool_labels", consts_tool_labels_module)
    setattr(
        consts_module,
        "capability_profiles",
        sys.modules["contracts.constants.constants"],
    )

# Also add model to consts module attributes (with AgentToolParamsRequest and ToolParamsRequest)
consts_module = sys.modules.get("consts")
if consts_module:
    setattr(consts_module, "model", consts_model_module)

TEST_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = TEST_ROOT.parent

# Ensure project backend package is found before test/backend
for _path in (str(PROJECT_ROOT), str(TEST_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

# Utilities ---------------------------------------------------------------
def _create_stub_module(name: str, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    sys.modules[name] = module
    return module


# Configure required constants via shared bootstrap env
consts_const.MINIO_ENDPOINT = "http://localhost:9000"
consts_const.MINIO_ACCESS_KEY = "test_access_key"
consts_const.MINIO_SECRET_KEY = "test_secret_key"
consts_const.MINIO_REGION = "us-east-1"
consts_const.MINIO_DEFAULT_BUCKET = "test-bucket"
consts_const.POSTGRES_HOST = "localhost"
consts_const.POSTGRES_USER = "test_user"
consts_const.NEXENT_POSTGRES_PASSWORD = "test_password"
consts_const.POSTGRES_DB = "test_db"
consts_const.POSTGRES_PORT = 5432
consts_const.DEFAULT_TENANT_ID = "default_tenant"
consts_const.LOCAL_MCP_SERVER = "http://localhost:5011"
consts_const.MCP_REQUEST_TIMEOUT_SECONDS = 10
consts_const.MODEL_CONFIG_MAPPING = {"llm": "llm_config"}
consts_const.LANGUAGE = {"ZH": "zh"}
consts_const.DATA_PROCESS_SERVICE = "https://example.com/data-process"
consts_const.NEXENT_SANDBOX_DEFAULT_LEVEL = "local"

# Mock utils module
utils_mock = MagicMock()
utils_mock.auth_utils = MagicMock()
utils_mock.auth_utils.get_current_user_id = MagicMock(return_value=("test_user_id", "test_tenant_id"))
utils_mock.context_utils = MagicMock()
utils_mock.context_utils.build_context_inputs = MagicMock(return_value=[])

# Add the mocked utils module to sys.modules
sys.modules['utils'] = utils_mock
sys.modules['management.services.permission.identity.session'] = utils_mock.auth_utils
sys.modules['management.services.agent.context'] = utils_mock.context_utils

# Provide a stub for the `boto3` module so that it can be imported safely even
# if the testing environment does not have it available.
boto3_mock = MagicMock()
sys.modules['boto3'] = boto3_mock
sys.modules['dotenv'] = MagicMock(load_dotenv=MagicMock())

# Mock the entire client module
client_mock = MagicMock()
client_mock.MinioClient = MagicMock()
client_mock.PostgresClient = MagicMock()
client_mock.db_client = MagicMock()
client_mock.get_db_session = MagicMock()
client_mock.as_dict = MagicMock()

# Add the mocked client module to sys.modules
sys.modules['infrastructure.rdb.client'] = client_mock
sys.modules["infrastructure.object_storage.client"] = sys.modules["infrastructure.rdb.client"]
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])
sys.modules['infrastructure.rdb.client'] = _create_stub_module(
    "infrastructure.rdb.client",
    minio_client=MagicMock(),
    postgres_client=MagicMock(),
    db_client=MagicMock(),
    get_db_session=MagicMock(),
    as_dict=MagicMock(),
)
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])

# Mock external dependencies before imports
mock_message_observer = MagicMock()
class MockAgentVerificationConfig:
    @classmethod
    def model_validate(cls, value):
        return types.SimpleNamespace(enabled=bool((value or {}).get("enabled", False)))

sys.modules['nexent.core.utils.observer'] = MagicMock(MessageObserver=mock_message_observer)
sys.modules['nexent.core.agents.contracts.config'] = _create_stub_module(
    "nexent.core.agents.contracts.config",
    AgentHistory=AgentHistory,
    ModelConfig=MagicMock(),
    AgentConfig=MagicMock(),
    ToolConfig=MagicMock(),
    ExternalA2AAgentConfig=MagicMock(),
    AgentRunInfo=MagicMock(),
    AgentVerificationConfig=MockAgentVerificationConfig,
    MessageObserver=MagicMock(),
)
sys.modules['nexent.core.agents.contracts.run'] = _create_stub_module(
    "nexent.core.agents.contracts.run", AgentHistory=AgentHistory, AgentRunInfo=MagicMock(),
)
sys.modules['nexent.core.agents.context'] = _create_stub_module(
    "nexent.core.agents.context",
    ContextManager=MagicMock(),
    ContextManagerConfig=MagicMock(),
)
sys.modules['nexent.core.agents.context'] = _create_stub_module(
    "nexent.core.agents.context",
    ContextManager=MagicMock(),
    ContextManagerConfig=MagicMock(),
    ContextProcessingMode=types.SimpleNamespace(
        PASSTHROUGH="passthrough",
        ADAPTIVE_COMPACT="adaptive_compact",
    ),
    PolicyLayers=types.SimpleNamespace(model_validate=lambda value: value),
    resolve_policy=lambda layers: types.SimpleNamespace(
        processing_mode=(layers.get("request") or {}).get("processing_mode", "passthrough")
    ),
)
sys.modules['nexent.core.agents.context'].__path__ = [
    str(Path(__file__).parents[3] / "sdk" / "nexent" / "core" / "agents" / "context")
]
sys.modules['nexent.core'].__path__ = [
    str(Path(__file__).parents[3] / "sdk" / "nexent" / "core")
]
_agents_package = _create_stub_module("nexent.core.agents")
_agents_package.__path__ = [
    str(Path(__file__).parents[3] / "sdk" / "nexent" / "core" / "agents")
]
_composer_module = importlib.import_module("nexent.core.agents.prompt")

_prompt_loader_stub = types.ModuleType("management.services.agent.prompt")

def _load_stub_prompt_bundle(*, is_manager, language, **kwargs):
    role = "manager" if is_manager else "managed"
    module = f"{role}_agent"
    return _composer_module.AgentPromptComposer.from_compatibility_templates(
        {module: {"task": "{{task}}", "report": "{{final_answer}}"},
         "final_answer": {"pre_messages": "", "post_messages": "{{task}}"}},
    ).bundle

_prompt_loader_stub.load_agent_prompt_bundle = _load_stub_prompt_bundle
sys.modules[_prompt_loader_stub.__name__] = _prompt_loader_stub
sys.modules['nexent.core.agents.context.config'] = _create_stub_module(
    "nexent.core.agents.context.config",
    ContextManagerConfig=MagicMock(),
)
sys.modules['nexent.core.models.prompt_cache'] = _create_stub_module(
    "nexent.core.models.prompt_cache",
    resolve_prompt_cache_profile=lambda provider: (
        {"mode": "openai_automatic", "enabled": True}
        if (provider or "").lower() == "openai" else None
    ),
)
sys.modules['smolagents.agents'] = MagicMock()
sys.modules['smolagents.utils'] = MagicMock()
sys.modules['management.services.mcp.service'] = MagicMock()
database_module = _create_stub_module("database")
sys.modules['database'] = database_module
skill_db_stub = MagicMock()
sys.modules['management.db.skill.repository'] = skill_db_stub
database_module.skill_db = skill_db_stub
sys.modules['management.db.agent.repository'] = MagicMock()
sys.modules['management.db.tool.repository'] = MagicMock()
sys.modules['management.db.model.repository'] = MagicMock()
sys.modules['management.db.agent.version'] = MagicMock()
a2a_agent_db_stub = _create_stub_module(
    "management.db.a2a.repository",
    PROTOCOL_JSONRPC="JSONRPC",
    query_external_sub_agents=MagicMock(return_value=[]),
)
sys.modules['management.db.a2a.repository'] = a2a_agent_db_stub
database_module.a2a_agent_db = a2a_agent_db_stub
sys.modules['management.db.knowledge_base.repository'] = MagicMock()
sys.modules['management.db.knowledge_base.repository'].get_knowledge_name_map_by_index_names = MagicMock()
sys.modules['management.services.knowledge_base.service'] = MagicMock()
sys.modules['management.services.model.resolver'] = MagicMock()
# Configure ElasticSearchService.filter_accessible_indices as a pass-through so that
# existing tests (which don't explicitly mock this permission filter) still work correctly.
sys.modules['management.services.knowledge_base.service'].ElasticSearchService.filter_accessible_indices.side_effect = \
    lambda index_names, **kwargs: list(index_names)
sys.modules['services.tenant_config_service'] = MagicMock()
sys.modules['management.services.agent.prompt'] = MagicMock()
sys.modules['management.services.configuration.tenant.settings'] = MagicMock()
sys.modules['backend.http.client'] = MagicMock()
sys.modules['management.services.tool.langchain'] = MagicMock()
sys.modules['management.services.model.names'] = MagicMock()
sys.modules['langchain_core.tools'] = MagicMock()
# Build services module hierarchy with minimal functionality
services_module = _create_stub_module("services")
sys.modules['services'] = services_module
sys.modules['management.services.file.image_proxy'] = _create_stub_module(
    "management.services.file.image_proxy",
    get_vlm_model=MagicMock(return_value="stub_vlm"),
    get_video_understanding_model=MagicMock(return_value="stub_video_vlm"),
)
sys.modules['management.services.knowledge_base.providers.aidp'] = _create_stub_module(
    "management.services.knowledge_base.providers.aidp",
    create_ind_aidp_image_url_builder=MagicMock(),
)
sys.modules['management.services.model.adapter'] = _create_stub_module(
    "management.services.model.adapter",
    get_llm_adapter=MagicMock(return_value="stub_llm_adapter"),
    get_vlm_adapter=MagicMock(return_value="stub_vlm_adapter"),
    restore_model_snapshot=MagicMock(return_value=None),
)
sys.modules['management.services.configuration.user.memory'] = MagicMock()
sys.modules['management.services.memory.providers.service'] = _create_stub_module(
    "management.services.memory.providers.service",
    get_memory_external_provider_service=MagicMock(return_value=None),
)
# Extend services hierarchy with additional stubs
sys.modules['management.services.file.service'] = _create_stub_module(
    "management.services.file.service",
    get_llm_model=MagicMock(return_value="stub_llm_model"),
    validate_urls_access=MagicMock(),
)
sys.modules['management.services.tool.configuration'] = _create_stub_module(
    "management.services.tool.configuration",
    initialize_tools_on_startup=AsyncMock(),
)
sys.modules['management.services.agent.service'] = _create_stub_module(
    "management.services.agent.service",
    build_sandbox_policy=MagicMock(return_value=None),
    get_sandbox_minio_client=MagicMock(return_value=None),
)
sys.modules['nexent.memory.memory_service'] = MagicMock()

# Build top-level nexent module to avoid importing the real package
nexent_module = _create_stub_module("nexent", MessageObserver=mock_message_observer)
nexent_module.__path__ = [str(Path(__file__).resolve().parents[3] / "sdk" / "nexent")]
sys.modules['nexent'] = nexent_module
sys.modules['nexent.memory'] = _create_stub_module("nexent.memory")
sys.modules['nexent.memory.models'] = runtime_memory_models
sys.modules['nexent.memory'].models = runtime_memory_models

# Create nested modules for nexent.core to satisfy imports safely
sys.modules['nexent.core'] = _create_stub_module("nexent.core")
# Keep the real package path so submodules added after this stub (for example
# the AIDP retrieval policy) can still be imported.
sys.modules['nexent.core'].__path__ = [
    str(Path(__file__).parents[3] / "sdk" / "nexent" / "core")
]
_concurrency_mod = _create_stub_module("nexent.core.concurrency")


async def _run_blocking(_task_name, fn, *args, **kwargs):
    kwargs.pop("lane", None)
    kwargs.pop("owner", None)
    return fn(*args, **kwargs)


_concurrency_mod.ManagedTaskSpec = types.SimpleNamespace
_concurrency_mod.run_blocking = _run_blocking
sys.modules['nexent.core.concurrency'] = _concurrency_mod


async def _run_memory_task(_lane, _spec, fn, *args, **kwargs):
    return await asyncio.to_thread(fn, *args, **kwargs)


sys.modules['runtime.thread_management'] = _create_stub_module(
    "runtime.thread_management",
    runtime_thread_manager=types.SimpleNamespace(run=_run_memory_task, submit=MagicMock()),
)
_concurrency_mod.get_current_thread_manager = lambda: None
_concurrency_mod.get_default_thread_manager = lambda: types.SimpleNamespace(run=_run_memory_task, submit=MagicMock())
nexent_agents_module = _create_stub_module("nexent.core.agents")
nexent_agents_module.__path__ = [str(Path(__file__).resolve().parents[3] / "sdk" / "nexent" / "core" / "agents")]
sys.modules['nexent.core.utils'] = _create_stub_module(
    "nexent.core.utils",
    __path__=[str(Path(__file__).resolve().parents[3] / "sdk/nexent/core/utils")],
)
sys.modules['nexent.core.models'] = _create_stub_module("nexent.core.models")


class MockSandboxConfig:
    def __init__(self, auto_sync_outputs=True, **kwargs):
        self.auto_sync_outputs = auto_sync_outputs
        for key, value in kwargs.items():
            setattr(self, key, value)

    @classmethod
    def from_dict(cls, data):
        return cls(**(data or {}))


sandbox_module = _create_stub_module(
    "nexent.core.agents.sandbox.config",
    SandboxConfig=MockSandboxConfig,
)
nexent_agents_module.sandbox = sandbox_module

nexent_agent_module = _create_stub_module(
    "nexent.core.agents.cores.smolagents.agent",
    get_local_python_authorized_imports=MagicMock(
        return_value=["sdk_default_import"]
    ),
)
nexent_agents_module.nexent_agent = nexent_agent_module


class MockProviderCapabilityUnknown(Exception):
    pass


class MockResolverError(Exception):
    pass


class MockModelCapacitySnapshot:
    def __init__(self, **kwargs):
        self.provider = kwargs.get("provider", "test")
        self.model_name = kwargs.get("model_name", "test-model")
        self.context_window_tokens = kwargs.get("context_window_tokens", 32768)
        self.default_output_reserve_tokens = kwargs.get(
            "default_output_reserve_tokens",
            4096,
        )
        self.capability_profile_version = kwargs.get("capability_profile_version")
        self.field_sources = kwargs.get("field_sources", {})
        self.requested_output_tokens = kwargs.get("requested_output_tokens")
        self.provider_input_limit_tokens = kwargs.get(
            "provider_input_limit_tokens",
            28672,
        )
        self.tokenizer_family = kwargs.get("tokenizer_family")
        self.counting_mode = kwargs.get("counting_mode", "estimated")
        self.unknown_capabilities = kwargs.get("unknown_capabilities", [])
        self.fingerprint = kwargs.get("fingerprint", "test-fingerprint")

    def model_dump(self):
        return self.__dict__.copy()


class MockRequestBudgetOverrides:
    def __init__(self, requested_output_tokens=None):
        self.requested_output_tokens = requested_output_tokens


class MockContextBudgetSnapshot:
    def __init__(self, capacity_snapshot, requested_output_tokens=None):
        self.model_name = capacity_snapshot.model_name
        self.requested_output_tokens = requested_output_tokens or 4096
        self.effective_input_limit_tokens = 28672
        self.compaction_trigger_threshold_tokens = 24576
        self.compaction_target_tokens = 17203
        self.fingerprint = "safe-budget-fingerprint"
        self.warnings = []

    def model_dump(self):
        return self.__dict__.copy()


class MockContextBudgetCalculator:
    def calculate_context_budget(
        self,
        capacity_snapshot,
        reserve_policy=None,
        request_overrides=None,
        requested_output_tokens=None,
        output_reserve_source="model_default",
    ):
        override_tokens = getattr(request_overrides, "requested_output_tokens", None)
        return MockContextBudgetSnapshot(
            capacity_snapshot,
            requested_output_tokens=override_tokens or requested_output_tokens,
        )


class MockUncertaintyReserveBasisUnknown(Exception):
    """Mock W2 exception raised when context_window_tokens is missing."""


sys.modules['nexent.core.models.capacity_resolver'] = _create_stub_module(
    "nexent.core.models.capacity_resolver",
    ModelCapacitySnapshot=MockModelCapacitySnapshot,
    ProviderCapabilityUnknown=MockProviderCapabilityUnknown,
    ResolverError=MockResolverError,
    resolve_capacity=MagicMock(return_value=MockModelCapacitySnapshot()),
)
sys.modules['nexent.core.models.capacity_budget'] = _create_stub_module(
    "nexent.core.models.capacity_budget",
    RequestBudgetOverrides=MockRequestBudgetOverrides,
    ContextBudgetCalculator=MockContextBudgetCalculator,
    ContextBudgetSnapshot=MockContextBudgetSnapshot,
    UncertaintyReserveBasisUnknown=MockUncertaintyReserveBasisUnknown,
)

# Create mock classes that might be imported
mock_agent_config = MagicMock()
mock_model_config = MagicMock()
mock_tool_config = MagicMock()
mock_agent_run_info = MagicMock()

sys.modules['nexent.core.agents.contracts.config'].AgentConfig = mock_agent_config
sys.modules['nexent.core.agents.contracts.config'].ModelConfig = mock_model_config
sys.modules['nexent.core.agents.contracts.config'].ToolConfig = mock_tool_config
sys.modules['nexent.core.agents.contracts.run'].AgentRunInfo = mock_agent_run_info
sys.modules['nexent.core.agents.contracts.config'].AgentVerificationConfig = MockAgentVerificationConfig
sys.modules['nexent.core.utils.observer'].MessageObserver = mock_message_observer

# Stub parallel_executor so that create_agent_info can import ParallelExecutorTool
_mock_parallel_executor_tool_cls = MagicMock()
_mock_parallel_executor_tool_cls.__name__ = "ParallelExecutorTool"
_mock_parallel_executor_tool_cls.name = "parallel_executor"
_mock_parallel_executor_tool_cls.description = "Execute multiple independent calls in parallel."
_mock_parallel_executor_tool_cls.description_zh = "并行执行多个互不依赖的工具或助手调用。"
_mock_parallel_executor_tool_cls.inputs = {"tasks": {"type": "array"}}
_mock_parallel_executor_tool_cls.inputs_for_timeout = lambda timeout: {
    "tasks": {"type": "array"}, "timeout": {"type": "integer", "default": timeout}
}
_mock_parallel_executor_tool_cls.output_type = "any"
_parallel_executor_mod = _create_stub_module(
    "nexent.core.tools.parallel_executor",
    ParallelExecutorTool=_mock_parallel_executor_tool_cls,
)
sys.modules["nexent.core.tools.parallel_executor"] = _parallel_executor_mod

# Mock BASE_BUILTIN_MODULES
sys.modules['smolagents.utils'].BASE_BUILTIN_MODULES = ["os", "sys", "json"]

# Provide lightweight smolagents package to prevent circular imports
smolagents_module = _create_stub_module("smolagents")
smolagents_tools_module = _create_stub_module("smolagents.tools", Tool=MagicMock())
smolagents_module.tools = smolagents_tools_module
sys.modules['smolagents'] = smolagents_module
sys.modules['smolagents.tools'] = smolagents_tools_module

# Mock utils package (referenced by create_agent_info.py)
_utils_pkg = types.ModuleType("utils")
_utils_pkg.__path__ = [str((TEST_ROOT.parent) / "backend" / "utils")]
sys.modules["utils"] = _utils_pkg

# Mock all utils submodules that create_agent_info.py imports
_redis_utils_mod = _create_stub_module("infrastructure.redis.client")
_redis_utils_mod.get_redis_client = MagicMock(return_value=MagicMock())
sys.modules["infrastructure.redis.client"] = _redis_utils_mod
setattr(_utils_pkg, "redis_utils", _redis_utils_mod)

_model_name_utils_mod = _create_stub_module("management.services.model.names")
_model_name_utils_mod.add_repo_to_name = lambda name, repo=None, **kwargs: name
sys.modules["management.services.model.names"] = _model_name_utils_mod
setattr(_utils_pkg, "model_name_utils", _model_name_utils_mod)

_prompt_template_utils_mod = _create_stub_module("management.services.agent.prompt")
_prompt_template_utils_mod.get_agent_prompt_template = MagicMock(return_value="")
_prompt_loader_stub.__dict__.update(_prompt_template_utils_mod.__dict__)
_prompt_loader_stub.should_enable_memory_tool_policy = lambda names: "store_memory" in set(names)
_prompt_loader_stub.should_enable_automation_tool_policy = (
    lambda names: "create_scheduled_task_proposal" in set(names)
)
sys.modules["management.services.agent.prompt"] = _prompt_loader_stub
setattr(_utils_pkg, "prompt_template_utils", _prompt_template_utils_mod)

_config_utils_mod = _create_stub_module("management.services.configuration.tenant.settings")
_config_utils_mod.tenant_config_manager = MagicMock()
_model_name_utils_mod.get_model_name_from_config = MagicMock(return_value="default")
sys.modules["management.services.configuration.tenant.settings"] = _config_utils_mod
setattr(_utils_pkg, "config_utils", _config_utils_mod)

_context_utils_mod = _create_stub_module("management.services.agent.context")
_context_utils_mod.build_context_inputs = MagicMock(return_value=[])
sys.modules["management.services.agent.context"] = _context_utils_mod
setattr(_utils_pkg, "context_utils", _context_utils_mod)

_langchain_utils_mod = _create_stub_module("management.services.tool.langchain")
_langchain_utils_mod.discover_langchain_modules = MagicMock(return_value=[])
sys.modules["management.services.tool.langchain"] = _langchain_utils_mod
setattr(_utils_pkg, "langchain_utils", _langchain_utils_mod)

# Import the canonical preparation owners using the isolated collaborators above.
import management.services.agent.preparation.compiler as preparation_compiler
import management.services.agent.preparation.resources as resource_preparation
import management.services.agent.preparation.run as run_preparation
import management.services.agent.preparation.tools as tool_preparation
from infrastructure import agent_run_budget as model_budget
import management.services.model.run_bindings as model_bindings
from infrastructure import agent_model_catalog, model_capacity_catalog

preparation_compiler.get_agent_prompt_template = MagicMock()
run_preparation.urljoin = MagicMock()

# Now import the symbols under test
from management.services.agent.preparation.tools import discover_langchain_tools
from management.services.agent.preparation.tools import create_tool_config_list
from management.services.agent.preparation.compiler import create_agent_config
from management.services.model.run_bindings import create_model_config_list
from management.services.agent.preparation.tools import filter_mcp_servers_and_tools
from management.services.agent.preparation.inputs import join_minio_file_description_to_query
from management.services.agent.preparation.inputs import prepare_prompt_templates
from management.services.agent.resource_resolver import _get_skills_for_template
from management.services.agent.preparation.tools import _get_skill_script_tools
from management.services.agent.preparation.resources import _extract_url_from_card
from management.services.agent.preparation.resources import _build_external_agent_config
from management.services.agent.preparation.resources import _build_security_headers
from management.services.agent.preparation.resources import _resolve_scheme_field
from management.services.agent.preparation.resources import _build_auth_header_for_scheme
from management.services.agent.preparation.resources import _get_external_a2a_agents
from management.services.agent.preparation.inputs import _build_internal_s3_url
from management.services.agent.preparation.inputs import _format_minio_files_for_content

from management.services.agent.preparation.inputs import _convert_history_with_minio_files
from management.services.agent.preparation.tools import _normalize_tool_params_request
from management.services.agent.preparation.tools import _get_agent_tool_overrides
from management.services.agent.preparation.tools import _merge_tool_params
from management.services.agent.resource_resolver import _resolve_runtime_tool_records
from management.services.model.run_budget import _resolve_input_budget
from management.services.model.run_budget import _resolve_context_budget
from management.services.agent.preparation.compiler import _get_external_provider_service_for_search
from management.services.agent.preparation.run import create_agent_run_info


@pytest.fixture(autouse=True)
def _default_system_configuration(monkeypatch):
    monkeypatch.setitem(model_capacity_catalog.__dict__, "CATALOG", {})
    monkeypatch.setattr(model_budget, "read_tenant_capacity_reserve_policy", lambda tenant_id: None)
    monkeypatch.setattr(preparation_compiler, "read_tenant_context_policy",
                        lambda tenant_id: preparation_compiler.tenant_config_manager.get_context_policy(tenant_id))
    for module in (preparation_compiler, agent_model_catalog):
        monkeypatch.setattr(
            module,
            "get_config_snapshot",
            lambda: system_config_snapshot(),
        )


def test_build_run_workspace_uses_user_and_run_only(tmp_path):
    workspace = create_run_workspace("user-1", "run-1", workspace_root=tmp_path)

    assert Path(workspace) == tmp_path.resolve() / "user-1" / "run-1"


# Import HistoryItem for testing (from mocked contracts.agent)
HistoryItem = sys.modules["contracts.conversation"].HistoryItem

# Import ValidationError for testing (from mocked contracts.errors.exceptions)
ValidationError = sys.modules["contracts.errors.exceptions"].ValidationError

# Import ToolParamsRequest for testing
ToolParamsRequest = sys.modules["contracts.tool"].ToolParamsRequest

# Import constants for testing


class TestResolveInputBudget:
    """Tests for W1/W2 budget resolver hand-off."""

class TestGetSkillsForTemplate:
    """Tests for the _get_skills_for_template function"""

    def test_get_skills_for_template_exception_handling(self):
        """Test case for exception handling when SkillService fails"""
        with patch.dict('sys.modules', {'management.services.skill.service': MagicMock()}):
            mock_skill_service = sys.modules['management.services.skill.service'].SkillService
            mock_skill_service.side_effect = Exception("Service unavailable")

            with patch('management.services.agent.resource_resolver.logger') as mock_logger:
                result = _get_skills_for_template(
                    agent_id=1,
                    tenant_id="tenant_1",
                    version_no=0
                )

                assert result == []
                mock_logger.error.assert_called_once()
                assert "Failed to get skills for agent" in mock_logger.error.call_args[0][0]

    def test_get_skills_for_template_with_version_no(self):
        """Test case with specific version number"""
        with patch.dict('sys.modules', {'management.services.skill.service': MagicMock()}):
            mock_skill_service = sys.modules['management.services.skill.service'].SkillService
            mock_instance = MagicMock()
            mock_instance.get_enabled_skills_for_agent.return_value = [
                {"name": "v2_skill", "description": "version 2 skill"}
            ]
            mock_skill_service.return_value = mock_instance

            result = _get_skills_for_template(
                agent_id=1,
                tenant_id="tenant_1",
                version_no=5
            )

            mock_instance.get_enabled_skills_for_agent.assert_called_once_with(
                agent_id=1,
                tenant_id="tenant_1",
                version_no=5
            )
            assert result == [{"name": "v2_skill", "description": "version 2 skill"}]


class TestGetSkillScriptTools:
    """Tests for the _get_skill_script_tools function"""

    @pytest.fixture(autouse=True)
    def _enabled_skill_service(self):
        module = types.ModuleType("management.services.skill.service")
        module.SkillService = MagicMock(
            return_value=MagicMock(
                get_enabled_skills_for_agent=MagicMock(
                    return_value=[{"name": "test_skill", "config_values": {}}]
                )
            )
        )
        with patch.dict(sys.modules, {module.__name__: module}):
            yield

    @pytest.mark.parametrize("snapshot", [None, [{"name": "test_skill", "config_values": {}}]])
    def test_all_skill_tools_receive_detached_authorization_with_empty_configuration(self, snapshot):
        mock_tool_config.reset_mock()
        _get_skill_script_tools(42, "tenant", version_no=13, runtime_skill_snapshot=snapshot)
        calls = mock_tool_config.call_args_list[:3]
        for call in calls:
            assert call.kwargs["params"]["authorized_skill_names"] == ["test_skill"]
            assert call.kwargs["metadata"] == {"agent_id": 42, "tenant_id": "tenant", "version_no": 13}
        calls[0].kwargs["params"]["authorized_skill_names"].append("not_authorized")
        assert calls[1].kwargs["params"]["authorized_skill_names"] == ["test_skill"]
        assert calls[2].kwargs["params"]["authorized_skill_names"] == ["test_skill"]

class TestDiscoverLangchainTools:
    """Tests for the discover_langchain_tools function"""

    @pytest.mark.asyncio
    async def test_discover_langchain_tools_module_exception(self):
        """Test case for when discover_langchain_modules throws an exception"""
        mock_discover_func = Mock(side_effect=Exception("模块发现错误"))

        with patch('management.services.agent.preparation.tools.logger') as mock_logger:
            with patch.dict('sys.modules', {
                'management.services.tool.langchain': Mock(discover_langchain_modules=mock_discover_func)
            }):
                result = await discover_langchain_tools()

                assert len(result) == 0
                assert result == []
                mock_logger.error.assert_called_once_with(
                    "Unexpected error scanning LangChain tools directory: 模块发现错误")

    @pytest.mark.asyncio
    async def test_discover_langchain_tools_processing_exception(self):
        """Test case for when an error occurs while processing a single tool"""
        mock_good_tool = Mock()
        mock_good_tool.name = "good_tool"

        # Create a tool that throws an exception when accessing the name attribute
        mock_error_tool = Mock()
        type(mock_error_tool).name = PropertyMock(
            side_effect=Exception("工具处理错误"))

        mock_discover_func = Mock(return_value=[
            (mock_good_tool, "good_tool.py"),
            (mock_error_tool, "error_tool.py")
        ])

        with patch('management.services.agent.preparation.tools.logger') as mock_logger:
            with patch.dict('sys.modules', {
                'management.services.tool.langchain': Mock(discover_langchain_modules=mock_discover_func)
            }):
                result = await discover_langchain_tools()

                # Verify the results - only the valid tool should be returned
                assert len(result) == 1
                assert result[0] == mock_good_tool

                # Verify that the error was logged
                mock_logger.error.assert_called_once()
                error_call = mock_logger.error.call_args[0][0]
                assert "Error processing LangChain tool from error_tool.py:" in error_call


class TestCreateToolConfigList:
    """Tests for the create_tool_config_list function"""

    @pytest.fixture(autouse=True)
    def mock_filter_accessible_indices(self):
        """Pass-through mock for filter_accessible_indices for all tests in this class."""
        with patch('management.services.agent.preparation.tools.ElasticSearchService.filter_accessible_indices',
                   side_effect=lambda index_names, **kwargs: index_names):
            yield

    def test_resolve_runtime_tools_adds_skill_dependencies_with_saved_config(self):
        """An enabled skill makes its declared tool available without explicit selection."""
        with patch(
            'management.services.agent.resource_resolver.search_tools_for_sub_agent',
            return_value=[],
        ), patch(
            'management.services.agent.resource_resolver.skill_db.search_skills_for_agent',
            return_value=[{"skill_id": 10, "config_values": {"api_key": "saved-key"}}],
        ), patch(
            'management.services.agent.resource_resolver.skill_db.get_skill_by_id',
            return_value={
                "skill_id": 10,
                "name": "search-web-linkup",
                "tool_ids": [20],
                "config_values": {"depth": "standard"},
            },
        ), patch(
            'management.services.agent.resource_resolver.query_tools_by_ids',
            return_value=[{
                "tool_id": 20,
                "name": "linkup_search",
                "is_available": True,
                "params": [
                    {"name": "api_key", "default": ""},
                    {"name": "depth", "default": "deep"},
                ],
            }],
        ):
            result = _resolve_runtime_tool_records(1, "tenant-1")

        assert [tool["name"] for tool in result] == ["linkup_search"]
        assert result[0]["params"] == [
            {"name": "api_key", "default": "saved-key"},
            {"name": "depth", "default": "standard"},
        ]

    def test_resolve_runtime_tools_does_not_duplicate_explicit_tool(self):
        """Explicit tool configuration remains authoritative for a skill dependency."""
        explicit_tool = {"tool_id": 20, "name": "linkup_search", "params": []}
        with patch(
            'management.services.agent.resource_resolver.search_tools_for_sub_agent',
            return_value=[explicit_tool],
        ), patch(
            'management.services.agent.resource_resolver.skill_db.search_skills_for_agent',
            return_value=[{"skill_id": 10, "config_values": {"api_key": "skill-key"}}],
        ), patch(
            'management.services.agent.resource_resolver.skill_db.get_skill_by_id',
            return_value={"skill_id": 10, "name": "search-web-linkup", "tool_ids": [20]},
        ), patch('management.services.agent.resource_resolver.query_tools_by_ids') as mock_query:
            result = _resolve_runtime_tool_records(1, "tenant-1")

        assert result == [explicit_tool]
        mock_query.assert_not_called()

    def test_resolve_runtime_tools_rejects_conflicting_skill_config(self):
        """Two skills cannot silently assign different values to the same tool parameter."""
        skill_instances = [
            {"skill_id": 10, "config_values": {"api_key": "first"}},
            {"skill_id": 11, "config_values": {"api_key": "second"}},
        ]
        skills = {
            10: {"skill_id": 10, "name": "first-skill", "tool_ids": [20]},
            11: {"skill_id": 11, "name": "second-skill", "tool_ids": [20]},
        }
        with patch(
            'management.services.agent.resource_resolver.search_tools_for_sub_agent',
            return_value=[],
        ), patch(
            'management.services.agent.resource_resolver.skill_db.search_skills_for_agent',
            return_value=skill_instances,
        ), patch(
            'management.services.agent.resource_resolver.skill_db.get_skill_by_id',
            side_effect=lambda skill_id, tenant_id: skills[skill_id],
        ):
            with pytest.raises(SkillValidationError, match="different values"):
                _resolve_runtime_tool_records(1, "tenant-1")

    @pytest.mark.asyncio
    async def test_create_tool_config_list_basic(self):
        """Test case for basic tool configuration list creation"""
        with patch('management.services.agent.preparation.tools.discover_langchain_tools') as mock_discover, \
                patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_search_tools, \
                patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config:

            # Set mock return values
            mock_discover.return_value = []
            mock_search_tools.return_value = [
                {
                    "class_name": "TestTool",
                    "name": "test_tool",
                    "description": "A test tool",
                    "inputs": "string",
                    "output_type": "string",
                    "params": [{"name": "param1", "default": "value1"}],
                    "source": "local",
                    "usage": None
                }
            ]

            result = await create_tool_config_list("agent_1", "tenant_1", "user_1")

            assert len(result) == 1
            # Verify that ToolConfig was called correctly
            mock_tool_config.assert_called_once_with(
                class_name="TestTool",
                name="test_tool",
                description="A test tool",
                description_zh=None,
                inputs="string",
                output_type="string",
                params={"param1": "value1"},
                source="local",
                usage=None,
                # Raw wire name for lazy MCP invocation; absent for local tools.
                origin_name=None
            )

    @pytest.mark.asyncio
    async def test_create_tool_config_list_ignores_legacy_system_managed_bindings(self):
        """Legacy S3 bindings are replaced by the run-scoped built-in tools."""
        with patch(
            'management.services.agent.preparation.tools.discover_langchain_tools',
            return_value=[],
        ), patch(
            'management.services.agent.resource_resolver.search_tools_for_sub_agent',
            return_value=[
                {"tool_id": 1, "class_name": "DownloadFromS3Tool", "name": "download_from_s3"},
                {"tool_id": 2, "class_name": "UploadToS3Tool", "name": "upload_to_s3"},
            ],
        ), patch(
            'management.services.agent.resource_resolver.skill_db.search_skills_for_agent',
            return_value=[],
        ), patch(
            'management.services.agent.preparation.tools.search_agent_info_by_agent_id',
            return_value={"name": "legacy-agent"},
        ), patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config:
            result = await create_tool_config_list("agent_1", "tenant_1", "user_1")

        assert result == []
        mock_tool_config.assert_not_called()

    @pytest.mark.asyncio
    async def test_create_tool_config_list_with_knowledge_base_tool(self):
        """Test case including the knowledge base search tool"""
        with patch('management.services.agent.preparation.tools.discover_langchain_tools') as mock_discover, \
                patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_search_tools, \
                patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config, \
                patch('management.services.agent.preparation.tools.get_vector_db_core') as mock_get_vector_db_core, \
                patch('management.services.agent.preparation.tools.get_embedding_model_by_index_name') as mock_embedding, \
                patch('management.services.agent.preparation.tools.get_rerank_model') as mock_rerank:

            mock_discover.return_value = []
            mock_search_tools.return_value = [
                {
                    "class_name": "KnowledgeBaseSearchTool",
                    "name": "knowledge_search",
                    "description": "Knowledge search tool",
                    "inputs": "string",
                    "output_type": "string",
                    "params": [
                        {"name": "index_names", "default": ["test_index"]},  # Add non-empty index_names
                        {"name": "rerank", "default": False},
                    ],
                    "source": "local",
                    "usage": None
                }
            ]
            mock_vdb_core = "mock_elastic_core"
            mock_get_vector_db_core.return_value = mock_vdb_core
            mock_embedding.return_value = ("mock_embedding_model", 123, {"status": "ok"})
            mock_rerank.return_value = None

            result = await create_tool_config_list("agent_1", "tenant_1", "user_1")

            assert len(result) == 1
            # Verify that ToolConfig was called correctly, including knowledge base metadata
            # Check if the last call was for KnowledgeBaseSearchTool
            mock_tool_config.assert_called()
            last_call = mock_tool_config.call_args_list[-1]
            assert last_call[1]['class_name'] == "KnowledgeBaseSearchTool"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "class_name,tool_name",
        [
            ("AnalyzeAudioTool", "analyze_audio"),
            ("AnalyzeVideoTool", "analyze_video"),
        ],
    )
    async def test_create_tool_config_list_with_audio_video_tools(self, class_name, tool_name):
        """Ensure audio/video tools receive video understanding model metadata."""
        mock_tool_instance = MagicMock()
        mock_tool_instance.class_name = class_name
        mock_tool_config.return_value = mock_tool_instance

        with patch('management.services.agent.preparation.tools.discover_langchain_tools', return_value=[]), \
                patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_search_tools, \
                patch('management.services.agent.preparation.tools.get_vlm_adapter') as mock_get_video_model, \
                patch('management.services.agent.preparation.tools.minio_client', new_callable=MagicMock):

            mock_search_tools.return_value = [
                {
                    "class_name": class_name,
                    "name": tool_name,
                    "description": "Analyze media tool",
                    "inputs": "string",
                    "output_type": "string",
                    "params": [{"name": "prompt", "default": "describe"}],
                    "source": "local",
                    "usage": None
                }
            ]
            mock_get_video_model.return_value = "mock_video_model"

            result = await create_tool_config_list("agent_1", "tenant_1", "user_1")

            assert len(result) == 1
            assert result[0] is mock_tool_instance
            expected_slot = "vlm4" if tool_name == "analyze_audio" else "vlm3"
            mock_get_video_model.assert_called_once_with("tenant_1", None, slot=expected_slot)
            assert mock_tool_instance.metadata["vlm_model"] == "mock_video_model"
            assert "storage_client" in mock_tool_instance.metadata
            assert callable(mock_tool_instance.metadata["validate_url_access"])

    @pytest.mark.asyncio
    async def test_create_tool_config_list_with_datamate_tool(self):
        """
        Test that DataMateTool (or other unhandled tools) receive no special metadata.
        This ensures the refactoring doesn't break other tool types.
        """
        mock_tool_instance = MagicMock()
        mock_tool_instance.class_name = "DataMateTool"

        with patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config, \
                patch('management.services.agent.preparation.tools.discover_langchain_tools', return_value=[]), \
                patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_search_tools:

            mock_tool_config.return_value = mock_tool_instance

            mock_search_tools.return_value = [
                {
                    "class_name": "DataMateTool",
                    "name": "datamate",
                    "description": "Data management tool",
                    "inputs": "string",
                    "output_type": "string",
                    "params": [],
                    "source": "local",
                    "usage": None
                }
            ]

            result = await create_tool_config_list("agent_1", "tenant_1", "user_1")

            assert len(result) == 1
            assert result[0] is mock_tool_instance
            # DataMateTool should not receive any special metadata (metadata should remain unset)
            # Since we use MagicMock, we verify that metadata was never assigned
            assert not hasattr(mock_tool_instance, 'metadata') or mock_tool_instance.metadata.call_count == 0 if hasattr(mock_tool_instance.metadata, 'call_count') else True

    @pytest.mark.asyncio
    async def test_create_tool_config_list_with_langchain_tool_metadata(self):
        """
        Test that langchain-sourced tools receive metadata from the langchain tool discovery.
        This verifies that the langchain tool metadata assignment still works correctly.
        """
        mock_langchain_tool = MagicMock()
        mock_langchain_tool.name = "LangChainTool"

        mock_tool_instance = MagicMock()
        mock_tool_instance.class_name = "LangChainTool"

        with patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config, \
                patch('management.services.agent.preparation.tools.discover_langchain_tools') as mock_discover, \
                patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_search_tools:

            mock_tool_config.return_value = mock_tool_instance
            mock_discover.return_value = [mock_langchain_tool]
            mock_search_tools.return_value = [
                {
                    "class_name": "LangChainTool",
                    "name": "langchain_tool",
                    "description": "A langchain tool",
                    "inputs": "string",
                    "output_type": "string",
                    "params": [],
                    "source": "langchain",
                    "usage": None
                }
            ]

            result = await create_tool_config_list("agent_1", "tenant_1", "user_1")

            assert len(result) == 1
            assert result[0] is mock_tool_instance
            # Langchain tool should receive metadata from discovered langchain tool
            assert mock_tool_instance.metadata == mock_langchain_tool

    @pytest.mark.asyncio
    async def test_create_tool_config_list_with_dify_tool(self):
        """Test that DifySearchTool gets correct metadata including rerank model."""
        mock_tool_instance = MagicMock()
        mock_tool_instance.class_name = "DifySearchTool"
        mock_tool_instance.params = {
            "rerank": True,
            "rerank_model_name": "gte-rerank-v2",
        }

        with patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config, \
                patch('management.services.agent.preparation.tools.discover_langchain_tools', return_value=[]), \
                patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_search_tools, \
                patch('management.services.agent.preparation.tools.get_rerank_model') as mock_rerank:

            mock_tool_config.return_value = mock_tool_instance
            mock_rerank.return_value = "mock_rerank_model"

            mock_search_tools.return_value = [
                {
                    "class_name": "DifySearchTool",
                    "name": "dify_search",
                    "description": "Dify knowledge search",
                    "inputs": "string",
                    "output_type": "string",
                    "params": [
                        {"name": "rerank", "default": True},
                        {"name": "rerank_model_name", "default": "gte-rerank-v2"},
                    ],
                    "source": "local",
                    "usage": None
                }
            ]

            result = await create_tool_config_list("agent_1", "tenant_1", "user_1")

            # Verify rerank model was fetched
            mock_rerank.assert_called_once_with(
                tenant_id="tenant_1", model_name="gte-rerank-v2"
            )

            # Verify metadata
            assert len(result) == 1
            assert result[0] is mock_tool_instance

    @pytest.mark.asyncio
    async def test_create_tool_config_list_with_dify_tool_no_rerank(self):
        """Test that DifySearchTool without rerank gets None metadata."""
        mock_tool_instance = MagicMock()
        mock_tool_instance.class_name = "DifySearchTool"
        mock_tool_instance.params = {
            "rerank": False,
            "rerank_model_name": "",
        }

        with patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config, \
                patch('management.services.agent.preparation.tools.discover_langchain_tools', return_value=[]), \
                patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_search_tools, \
                patch('management.services.agent.preparation.tools.get_rerank_model') as mock_rerank:

            mock_tool_config.return_value = mock_tool_instance

            mock_search_tools.return_value = [
                {
                    "class_name": "DifySearchTool",
                    "name": "dify_search",
                    "description": "Dify knowledge search",
                    "inputs": "string",
                    "output_type": "string",
                    "params": [
                        {"name": "rerank", "default": False},
                        {"name": "rerank_model_name", "default": ""},
                    ],
                    "source": "local",
                    "usage": None
                }
            ]

            result = await create_tool_config_list("agent_1", "tenant_1", "user_1")

            # Verify rerank model was NOT fetched
            mock_rerank.assert_not_called()

            # Verify metadata
            assert len(result) == 1
            assert result[0] is mock_tool_instance

    @pytest.mark.asyncio
    async def test_create_tool_config_list_analyze_image_tool_validate_url_access(self):
        """
        Test that AnalyzeImageTool receives validate_url_access callback that
        properly calls validate_urls_access with user_id.
        """
        mock_tool_instance = MagicMock()
        mock_tool_instance.class_name = "AnalyzeImageTool"

        with patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config, \
                patch('management.services.agent.preparation.tools.discover_langchain_tools', return_value=[]), \
                patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_search_tools, \
                patch('management.services.agent.preparation.tools.get_vlm_adapter') as mock_get_vlm_model, \
                patch('management.services.agent.preparation.tools.minio_client', new_callable=MagicMock), \
                patch('management.services.agent.preparation.tools.validate_urls_access') as mock_validate:

            mock_tool_config.return_value = mock_tool_instance

            mock_search_tools.return_value = [
                {
                    "class_name": "AnalyzeImageTool",
                    "name": "analyze_image",
                    "description": "Analyze image tool",
                    "inputs": "string",
                    "output_type": "string",
                    "params": [],
                    "source": "local",
                    "usage": None
                }
            ]
            mock_get_vlm_model.return_value = "mock_vlm_model"

            result = await create_tool_config_list("agent_1", "tenant_1", "user_123")

            assert len(result) == 1
            assert "validate_url_access" in result[0].metadata
            assert callable(result[0].metadata["validate_url_access"])

            # Test that the callback properly wraps validate_urls_access
            mock_validate.reset_mock()
            test_urls = ["s3://bucket/image.jpg"]
            result[0].metadata["validate_url_access"](test_urls)
            mock_validate.assert_called_once_with(test_urls, "user_123")

    @pytest.mark.asyncio
    async def test_create_tool_config_list_analyze_text_file_tool_validate_url_access(self):
        """
        Test that AnalyzeTextFileTool receives validate_url_access callback that
        properly calls validate_urls_access with user_id.
        """
        mock_tool_instance = MagicMock()
        mock_tool_instance.class_name = "AnalyzeTextFileTool"

        with patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config, \
                patch('management.services.agent.preparation.tools.discover_langchain_tools', return_value=[]), \
                patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_search_tools, \
                patch('management.services.agent.preparation.tools.get_llm_adapter') as mock_get_llm_model, \
                patch('management.services.agent.preparation.tools.minio_client', new_callable=MagicMock), \
                patch('management.services.agent.preparation.tools.validate_urls_access') as mock_validate:

            mock_tool_config.return_value = mock_tool_instance

            mock_search_tools.return_value = [
                {
                    "class_name": "AnalyzeTextFileTool",
                    "name": "analyze_text_file",
                    "description": "Analyze text file tool",
                    "inputs": "array",
                    "output_type": "array",
                    "params": [],
                    "source": "local",
                    "usage": None
                }
            ]
            mock_get_llm_model.return_value = "mock_llm_model"

            result = await create_tool_config_list("agent_1", "tenant_1", "user_456")

            assert len(result) == 1
            assert "validate_url_access" in result[0].metadata
            assert callable(result[0].metadata["validate_url_access"])

            # Test that the callback properly wraps validate_urls_access
            mock_validate.reset_mock()
            test_urls = ["s3://bucket/document.pdf"]
            result[0].metadata["validate_url_access"](test_urls)
            mock_validate.assert_called_once_with(test_urls, "user_456")


class TestCreateAgentConfig:
    """Tests for the create_agent_config function"""

    @pytest.fixture(autouse=True)
    def stub_context_materialization(self, mocker):
        mocker.patch.object(preparation_compiler, "build_context_inputs", return_value=[])

    async def _run_context_manager_case(
        self,
        *,
        enable_context_manager: bool,
        prepared_prompt: str,
        components: Optional[List[Mock]] = None,
        memory_switch: bool = False,
        fixed_search_result: str = "No relevant memories found.",
        real_memory_preparation: bool = False,
        context_error=None,
    ):
        prepare_memory = preparation_compiler._prepare_runtime_memory if real_memory_preparation else None
        with patch('management.services.agent.preparation.compiler.search_agent_info_by_agent_id') as mock_search_agent, \
                patch('management.services.agent.preparation.compiler.query_sub_agent_relations', return_value=[]), \
                patch('management.services.agent.preparation.compiler.create_tool_config_list', return_value=[]), \
                patch('management.services.agent.preparation.compiler.get_agent_prompt_template') as mock_get_template, \
                patch('management.services.agent.preparation.compiler.tenant_config_manager') as mock_tenant_config, \
                patch('management.services.agent.preparation.compiler.build_memory_context') as mock_build_memory, \
                patch('management.services.agent.preparation.inputs.prepare_prompt_templates', new_callable=AsyncMock) as mock_prepare_templates, \
                patch('management.services.agent.preparation.compiler.get_model_by_model_id') as mock_get_model_by_id, \
                patch('management.services.agent.preparation.compiler.build_context_inputs') as mock_build_components, \
                patch('management.services.agent.preparation.compiler.AgentConfig') as mock_agent_config, \
                patch('management.services.agent.preparation.compiler._prepare_runtime_memory',
                      side_effect=prepare_memory, return_value=([], fixed_search_result)) as mock_search_tool, \
                patch('management.services.agent.preparation.compiler._get_skills_for_template', return_value=[]), \
                patch.dict(sys.modules, {
                    'management.services.memory.records': MagicMock(
                        _resolve_tenant_embedding_model_info=MagicMock(return_value=None),
                    ),
                    'management.services.memory.context': MagicMock(
                        get_memory_context_service=MagicMock(
                            return_value=MagicMock(
                                build_context=AsyncMock(side_effect=context_error, return_value=types.SimpleNamespace(
                                    tenant_long_term=(),
                                    user_long_term=(),
                                ))
                            )
                        ),
                    ),
                    'management.services.memory.provider': MagicMock(
                        build_memory_service_for_agent=MagicMock(return_value=None),
                    ),
                    'management.services.memory.runtime_embedding': MagicMock(compute_runtime_embedding=AsyncMock()),
                }), \
                patch(
                    'infrastructure.agent_run_budget.ContextManagerConfig',
                    side_effect=lambda **kwargs: Mock(**kwargs),
                ):
            mock_search_agent.return_value = {
                "name": "test_agent",
                "display_name": "知识助手",
                "description": "test description",
                "prompt": "test duty",
                "max_steps": 5,
                "model_ids": [123],
                "provide_run_summary": False,
                "enable_context_manager": enable_context_manager,
            }
            mock_get_template.return_value = {}
            mock_tenant_config.get_app_config.side_effect = ["TestApp", "Test Description"]
            mock_build_memory.return_value = Mock(
                user_config=Mock(
                    memory_switch=memory_switch,
                    external_provider_top_k=5,
                    agent_share_option="always",
                    disable_agent_ids=[],
                    disable_user_agent_ids=[],
                ),
                memory_config={},
                tenant_id="tenant_1",
                user_id="user_1",
                agent_id="agent_1",
            )
            mock_prepare_templates.return_value = {"system_prompt": prepared_prompt}
            mock_get_model_by_id.return_value = {"display_name": "test_model", "max_tokens": 1000}
            mock_build_components.return_value = components or []

            result = await create_agent_config("agent_1", "tenant_1", "user_1", "zh", "test query")

            return {
                "build_components": mock_build_components,
                "prepare_templates": mock_prepare_templates,
                "agent_config": mock_agent_config,
                "search_tool": mock_search_tool,
            }

    @pytest.mark.asyncio
    async def test_create_agent_config_uses_raw_components(self):
        """Agent configuration should always delegate stable context assembly to the SDK."""
        mock_tool_config.reset_mock()
        mock_tool_config.side_effect = None
        components = [Mock(component_type="system_prompt")]
        with patch.object(preparation_compiler, "load_agent_prompt_bundle", wraps=_load_stub_prompt_bundle) as loader:
            mocks = await self._run_context_manager_case(
                enable_context_manager=True,
                prepared_prompt="",
                components=components,
            )

        loader.assert_called_once_with(is_manager=False, language="zh", portable=True)
        mocks["build_components"].assert_called_once()
        assert mocks["build_components"].call_args.kwargs["prompt"] == "test duty"
        assert "constraint" not in mocks["build_components"].call_args.kwargs
        assert "few_shots" not in mocks["build_components"].call_args.kwargs
        mocks["prepare_templates"].assert_not_awaited()
        assert mocks["agent_config"].call_args.kwargs["context_items"] is components
        assert set(mocks["agent_config"].call_args.kwargs["prompt_templates"]) == {"managed_agent"}
        # UT-BE-TRACE-021: preserve the UI name separately from the variable name.
        assert mocks["agent_config"].call_args.kwargs["name"] == "test_agent"
        assert mocks["agent_config"].call_args.kwargs["display_name"] == "知识助手"
        config = mocks["agent_config"].call_args.kwargs["context_manager_config"]
        assert config.policy_layers["platform"]["processing_mode"] == "adaptive_compact"

    @pytest.mark.asyncio
    async def test_create_agent_config_runs_fixed_search_once_without_exposing_tool(self):
        result_text = "Found 1 relevant memories:\n[1] Existing preference"
        mocks = await self._run_context_manager_case(
            enable_context_manager=True,
            prepared_prompt="",
            memory_switch=True,
            fixed_search_result=result_text,
        )

        mocks["search_tool"].assert_awaited_once()
        assert mocks["search_tool"].await_args.kwargs["query"] == "test query"

        context_kwargs = mocks["build_components"].call_args.kwargs
        assert context_kwargs["memory_list"] == [{
            "memory": result_text,
            "memory_level": "agent",
        }]
        assert "search_memory" not in context_kwargs["tools"]
        assert "memory_tool_policy" not in context_kwargs
        assert all(
            tool.name != "search_memory"
            for tool in mocks["agent_config"].call_args.kwargs["tools"]
        )
        assert mocks["agent_config"].call_args.kwargs["pre_run_tool_events"] == [
            {
                "type": "tool",
                "content": "",
                "tool_name": "search_memory",
                "tool_arguments": {
                    "query": "test query",
                    "top_k": 5,
                },
            },
            {
                "type": "execution_logs",
                "content": result_text,
            },
        ]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("fail", [False, True])
    async def test_external_memory_phase_keeps_request_and_recoverable_error(self, fail):
        from contextlib import contextmanager

        events = []

        @contextmanager
        def phase(name, **kwargs):
            event = {"name": name, "input": kwargs.get("input_value"), "output": None, "error": None}
            events.append(event)
            try:
                yield types.SimpleNamespace(set_output=lambda value: event.update(output=value))
            except BaseException as error:
                event["error"] = type(error).__name__
                raise

        provider = types.SimpleNamespace(search_all_enabled=AsyncMock(
            side_effect=RuntimeError("private") if fail else None, return_value=[],
        ))
        with patch('management.services.agent.preparation.compiler.trace_phase', phase), patch(
            'management.services.agent.preparation.compiler._get_external_provider_service_for_search',
            return_value=provider,
        ):
            mocks = await self._run_context_manager_case(
                enable_context_manager=True, prepared_prompt="", memory_switch=True, real_memory_preparation=True,
            )
        provider.search_all_enabled.assert_awaited_once()
        event = next(e for e in events if e["name"] == "memory.external_search")
        assert event["input"] == {"query": "test query", "top_k": 5}
        assert event["error"] == ("RuntimeError" if fail else None)
        assert event["output"] == (None if fail else [])
        call = provider.search_all_enabled.await_args.kwargs
        assert call["tenant_id"] == "tenant_1" and call["limit"] == 5
        assert call["request"].query == "test query" and call["request"].top_k == 5
        assert call["deadline"] > 0
        mocks["search_tool"].assert_awaited_once()
        mocks["agent_config"].assert_called_once()

    @pytest.mark.asyncio
    async def test_create_agent_config_managed_path_includes_builtin_tools_in_context(self):
        """Managed path should describe the same builtin tools that AgentConfig exposes."""
        builtin_tools = [
            types.SimpleNamespace(name="run_skill_script"),
            types.SimpleNamespace(name="read_skill_md"),
            types.SimpleNamespace(name="read_skill_config"),
            types.SimpleNamespace(name="download_from_s3"),
            types.SimpleNamespace(name="upload_to_s3"),
        ]
        with patch(
            'management.services.agent.preparation.compiler._get_skill_script_tools',
            return_value=builtin_tools,
        ):
            mocks = await self._run_context_manager_case(
                enable_context_manager=True,
                template="legacy {{duty}}",
                prepared_prompt="",
            )

        context_tools = mocks["build_components"].call_args.kwargs["tools"]
        agent_tools = mocks["agent_config"].call_args.kwargs["tools"]

        assert "run_skill_script" in context_tools
        assert "read_skill_md" in context_tools
        assert "read_skill_config" in context_tools
        assert "write_skill_file" not in context_tools
        assert set(context_tools) == {tool.name for tool in agent_tools}

    @pytest.mark.asyncio
    async def test_create_agent_config_managed_path_includes_builtin_tools_in_context(self):
        """Managed path should describe the same builtin tools that AgentConfig exposes."""
        mock_tool_config.reset_mock()
        mock_tool_config.side_effect = None
        builtin_tools = [
            types.SimpleNamespace(name="run_skill_script"),
            types.SimpleNamespace(name="read_skill_md"),
            types.SimpleNamespace(name="read_skill_config"),
            types.SimpleNamespace(name="download_from_s3"),
            types.SimpleNamespace(name="upload_to_s3"),
        ]
        with patch(
            'management.services.agent.preparation.compiler._get_skill_script_tools',
            return_value=builtin_tools,
        ):
            mocks = await self._run_context_manager_case(
                enable_context_manager=True,
                prepared_prompt="",
            )

        context_tools = mocks["build_components"].call_args.kwargs["tools"]
        agent_tools = mocks["agent_config"].call_args.kwargs["tools"]

        assert "run_skill_script" in context_tools
        assert "read_skill_md" in context_tools
        assert "read_skill_config" in context_tools
        assert "write_skill_file" not in context_tools
        assert set(context_tools) == {tool.name for tool in agent_tools}

    @pytest.mark.asyncio
    async def test_create_agent_config_mounts_runtime_sub_agents_without_relation_write(self):
        """Workbench children are pinned request inputs, not persisted relations."""
        with patch('management.services.agent.preparation.compiler.search_agent_info_by_agent_id') as mock_search_agent, \
                patch('management.services.agent.preparation.compiler.query_sub_agent_relations', return_value=[]) as mock_query_sub, \
                patch('management.services.agent.preparation.compiler.create_tool_config_list', new_callable=AsyncMock, return_value=[]), \
                patch('management.services.agent.preparation.compiler.tenant_config_manager') as mock_tenant_config, \
                patch('management.services.agent.preparation.compiler.build_memory_context') as mock_build_memory, \
                patch('management.services.agent.preparation.compiler.AgentConfig') as mock_agent_config, \
                patch('management.services.agent.preparation.inputs.prepare_prompt_templates', new_callable=AsyncMock, return_value={"system_prompt": "manager"}), \
                patch('management.services.agent.preparation.compiler.get_model_by_model_id', return_value={"display_name": "test_model"}):

            mock_search_agent.return_value = {
                "name": "workbench_main",
                "description": "root",
                "model_ids": [123],
                "max_steps": 5,
            }
            mock_tenant_config.get_app_config.side_effect = ["TestApp", "Test Description"]
            mock_build_memory.return_value = Mock(
                user_config=Mock(memory_switch=False),
                memory_config={},
                tenant_id="tenant_1",
                user_id="user_1",
                agent_id=99,
            )
            child = Mock()
            child.name = "published-name"
            child.invocation_name = "published-name"
            child.display_name = "Published name"

            with patch(
                'management.services.agent.preparation.compiler.create_agent_config',
                new_callable=AsyncMock,
                return_value=child,
            ) as recursive_create:
                mock_agent_config.reset_mock()
                await create_agent_config(
                    99,
                    "tenant_1",
                    "user_1",
                    runtime_sub_agent_mounts=[{
                        "agent_id": 7,
                        "version_no": 3,
                        "runtime_ref": "agent:7:v3",
                        "invocation_name": "agent_7_v3",
                        "display_name": "Research",
                    }],
                )

            recursive_create.assert_awaited_once()
            assert recursive_create.await_args.kwargs["agent_id"] == 7
            assert recursive_create.await_args.kwargs["version_no"] == 3
            assert recursive_create.await_args.kwargs["runtime_sub_agent_mounts"] is None
            assert child.name == "agent_7_v3"
            assert child.runtime_ref == "agent:7:v3"
            assert child.display_name == "Research"
            assert mock_agent_config.call_args.kwargs["worker_agents"] == [child]
            mock_query_sub.assert_called_once_with(
                main_agent_id=99, tenant_id="tenant_1", version_no=0
            )

    @pytest.mark.asyncio
    async def test_create_agent_config_model_id_none(self):
        """Test case for creating agent configuration when model_id is None"""
        with patch('management.services.agent.preparation.compiler.search_agent_info_by_agent_id') as mock_search_agent, \
                patch('management.services.agent.preparation.compiler.query_sub_agent_relations') as mock_query_sub, \
                patch('management.services.agent.preparation.compiler.create_tool_config_list') as mock_create_tools, \
                patch('management.services.agent.preparation.compiler.get_agent_prompt_template') as mock_get_template, \
                patch('management.services.agent.preparation.compiler.tenant_config_manager') as mock_tenant_config, \
                patch('management.services.agent.preparation.compiler.build_memory_context') as mock_build_memory, \
                patch('management.services.agent.preparation.compiler.AgentConfig') as mock_agent_config, \
                patch('management.services.agent.preparation.inputs.prepare_prompt_templates') as mock_prepare_templates, \
                patch('management.services.agent.preparation.compiler.get_model_by_model_id') as mock_get_model_by_id:

            # Set mock return values
            mock_search_agent.return_value = {
                "name": "test_agent",
                "description": "test description",
                "prompt": "test duty",
                "max_steps": 5,
                "model_ids": None,  # Test None case
                "provide_run_summary": True
            }
            mock_query_sub.return_value = []
            mock_create_tools.return_value = []
            mock_get_template.return_value = {
                "system_prompt": "{{duty}} {{constraint}} {{few_shots}}"}
            mock_tenant_config.get_model_config.return_value = {
                "model_name": "default", "model_factory": "openai", "context_window_tokens": 32768}
            mock_tenant_config.get_app_config.side_effect = [
                "TestApp", "Test Description"]
            mock_build_memory.return_value = Mock(
                user_config=Mock(memory_switch=False),
                memory_config={},
                tenant_id="tenant_1",
                user_id="user_1",
                agent_id="agent_1"
            )
            mock_prepare_templates.return_value = {
                "system_prompt": "populated_system_prompt"}
            mock_get_model_by_id.return_value = None  # Model not found

            result = await create_agent_config("agent_1", "tenant_1", "user_1", "zh", "test query")

            mock_agent_config.assert_called_with(
                name="test_agent",
                display_name=None,
                description="test description",
                prompt_templates=ANY,
                tools=ANY,
                max_steps=5,
                requested_output_tokens=None,
                model_name="main_model",
                provide_run_summary=True,
                allow_chat_metadata=False,
                worker_agents=[],
                enable_protocol_repair_retry=False,
                external_a2a_agents=[],
                context_manager_config=ANY,
                context_items=ANY,
                prompt_tool_policy_snapshot=ANY,
                pre_run_tool_events=ANY,
                automatic_memory_enabled=False,
                capacity_snapshot=ANY,
                context_budget_snapshot=ANY,
                verification_config=ANY,
                enable_planning=ANY
            )

    @pytest.mark.asyncio
    async def test_create_agent_config_memory_exception(self):
        """Verify that errors raised by the fixed search tool are swallowed
        and logged instead of aborting ``create_agent_config``.

        The legacy multi-level ``search_memory_in_levels`` fan-out has been
        removed; the new code path uses ``_create_fixed_search_memory_tool``
        whose failures are caught and logged at WARNING level so the agent
        can still start.
        """
        services_pkg = types.ModuleType("services")
        services_pkg.__path__ = []
        skill_service_mod = types.ModuleType("management.services.skill.service")
        skill_service_mod.SkillService = MagicMock(
            return_value=MagicMock(get_enabled_skills_for_agent=MagicMock(return_value=[]))
        )

        with (
            patch('management.services.agent.preparation.compiler.get_model_by_model_id', return_value={
                "model_name": "selected", "display_name": "selected", "model_factory": "openai", "context_window_tokens": 32768}),
            patch(
                'management.services.agent.preparation.compiler.search_agent_info_by_agent_id'
            ) as mock_search_agent,
            patch(
                'management.services.agent.preparation.compiler.query_sub_agent_relations'
            ) as mock_query_sub,
            patch(
                'management.services.agent.preparation.compiler.create_tool_config_list'
            ) as mock_create_tools,
            patch(
                'management.services.agent.preparation.compiler.get_agent_prompt_template'
            ) as mock_get_template,
            patch(
                'management.services.agent.preparation.compiler.tenant_config_manager'
            ) as mock_tenant_config,
            patch(
                'management.services.agent.preparation.compiler.build_memory_context'
            ) as mock_build_memory,
            patch(
                'management.services.agent.preparation.compiler._create_fixed_search_memory_tool'
            ) as mock_search_tool,
            patch(
                'management.services.agent.preparation.inputs.prepare_prompt_templates'
            ) as mock_prepare_templates,
            patch(
                'management.services.agent.preparation.compiler.logger'
            ) as mock_logger,
            patch.dict(sys.modules, {
                'services': services_pkg,
                'management.services.skill.service': skill_service_mod,
                'management.services.memory.records': MagicMock(
                    _resolve_tenant_embedding_model_info=MagicMock(return_value=None),
                ),
                'management.services.memory.context': MagicMock(
                    get_memory_context_service=MagicMock(
                        return_value=MagicMock(
                            build_context=AsyncMock(return_value=types.SimpleNamespace(
                                tenant_long_term=(),
                                user_long_term=(),
                            ))
                        )
                    ),
                ),
                'management.services.memory.provider': MagicMock(
                    build_memory_service_for_agent=MagicMock(return_value=None),
                ),
            }),
        ):
            mock_search_agent.return_value = {
                "name": "test_agent",
                "description": "test description",
                "prompt": "test duty",
                "max_steps": 5,
                "model_ids": [123],
                "provide_run_summary": True,
            }
            mock_query_sub.return_value = []
            mock_create_tools.return_value = []
            mock_get_template.return_value = {
                "system_prompt": "{{duty}} {{constraint}} {{few_shots}}"
            }
            mock_tenant_config.get_model_config.return_value = {
                "model_name": "default", "model_factory": "openai", "context_window_tokens": 32768}
            mock_tenant_config.get_app_config.side_effect = [
                "TestApp",
                "Test Description",
            ]

            mock_user_config = Mock()
            mock_user_config.memory_switch = True
            mock_user_config.agent_share_option = "always"
            mock_user_config.disable_agent_ids = []
            mock_user_config.disable_user_agent_ids = []
            mock_build_memory.return_value = Mock(
                user_config=mock_user_config,
                memory_config={"test": "config"},
                tenant_id="tenant_1",
                user_id="user_1",
                agent_id="agent_1",
            )

            mock_build_memory.side_effect = RuntimeError("policy unavailable")
            mock_prepare_templates.return_value = {
                "system_prompt": "populated_system_prompt"
            }

            # Should NOT raise; the error is swallowed and logged.
            await create_agent_config(
                "agent_1",
                "tenant_1",
                "user_1",
                "zh",
                "test query",
                allow_memory_search=True,
            )

            mock_search_tool.assert_not_called()
            mock_build_memory.assert_called_once_with("user_1", "tenant_1", "agent_1")

    @pytest.mark.asyncio
    async def test_create_agent_config_memory_levels_disable_user_agent(self):
        """The personal Agent deny list prevents automatic retrieval."""
        with (
            patch(
                'management.services.agent.preparation.compiler.search_agent_info_by_agent_id'
            ) as mock_search_agent,
            patch(
                'management.services.agent.preparation.compiler.query_sub_agent_relations'
            ) as mock_query_sub,
            patch(
                'management.services.agent.preparation.compiler.create_tool_config_list'
            ) as mock_create_tools,
            patch(
                'management.services.agent.preparation.compiler.get_agent_prompt_template'
            ) as mock_get_template,
            patch(
                'management.services.agent.preparation.compiler.tenant_config_manager'
            ) as mock_tenant_config,
            patch(
                'management.services.agent.preparation.compiler.build_memory_context'
            ) as mock_build_memory,
            patch(
                'management.services.agent.preparation.compiler._prepare_runtime_memory',
                return_value=([], 'No relevant memories found.')
            ) as mock_search_tool,
            patch(
                'management.services.agent.preparation.inputs.prepare_prompt_templates'
            ) as mock_prepare_templates,
            patch(
                'management.services.agent.preparation.compiler.get_model_by_model_id'
            ) as mock_get_model_by_id,
            patch(
                'management.services.agent.preparation.compiler._get_skills_for_template'
            ) as mock_get_skills,
            patch(
                'management.services.agent.preparation.compiler._get_skill_script_tools'
            ) as mock_get_skill_tools,
            patch.dict(sys.modules, {
                'management.services.memory.records': MagicMock(
                    _resolve_tenant_embedding_model_info=MagicMock(return_value=None),
                ),
                'management.services.memory.context': MagicMock(
                    get_memory_context_service=MagicMock(
                        return_value=MagicMock(
                            build_context=AsyncMock(return_value=types.SimpleNamespace(
                                tenant_long_term=(),
                                user_long_term=(),
                            ))
                        )
                    ),
                ),
                'management.services.memory.provider': MagicMock(
                    build_memory_service_for_agent=MagicMock(return_value=None),
                ),
            }),
        ):
            mock_search_agent.return_value = {
                "name": "test_agent",
                "description": "test description",
                "prompt": "test duty",
                "max_steps": 5,
                "model_ids": [123],
                "provide_run_summary": True,
            }
            mock_query_sub.return_value = []
            mock_create_tools.return_value = []
            mock_get_template.return_value = {
                "system_prompt": "{{duty}} {{constraint}} {{few_shots}}"
            }
            mock_tenant_config.get_app_config.side_effect = ["TestApp", "Test Description"]

            # Set disable_user_agent_ids to include the agent
            mock_user_config = Mock()
            mock_user_config.memory_switch = True
            mock_user_config.agent_share_option = "always"
            mock_user_config.disable_agent_ids = []
            mock_user_config.disable_user_agent_ids = ["agent_1"]

            mock_build_memory.return_value = Mock(
                user_config=mock_user_config,
                memory_config={"test": "config"},
                tenant_id="tenant_1",
                user_id="user_1",
                agent_id="agent_1",
            )
            mock_prepare_templates.return_value = {
                "system_prompt": "populated_system_prompt"
            }
            mock_get_model_by_id.return_value = {"display_name": "test_model"}
            mock_get_skills.return_value = []
            mock_get_skill_tools.return_value = []

            await create_agent_config(
                "agent_1",
                "tenant_1",
                "user_1",
                "zh",
                "test query",
                allow_memory_search=True,
            )

            mock_search_tool.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_create_agent_config_with_knowledge_base_summary_filtering(self):
        with (
            patch(
                'management.services.agent.preparation.compiler.search_agent_info_by_agent_id'
            ) as mock_search_agent,
            patch(
                'management.services.agent.preparation.compiler.query_sub_agent_relations'
            ) as mock_query_sub,
            patch(
                'management.services.agent.preparation.compiler.create_tool_config_list'
            ) as mock_create_tools,
            patch(
                'management.services.agent.preparation.compiler.get_agent_prompt_template'
            ) as mock_get_template,
            patch(
                'management.services.agent.preparation.compiler.tenant_config_manager'
            ) as mock_tenant_config,
            patch(
                'management.services.agent.preparation.compiler.build_memory_context'
            ) as mock_build_memory,
            patch(
                'management.services.agent.preparation.resources.ElasticSearchService'
            ) as mock_es_service,
            patch(
                'management.services.agent.preparation.resources.logger'
            ) as mock_logger,
            patch(
                'management.services.agent.preparation.inputs.prepare_prompt_templates'
            ) as mock_prepare_templates,
            patch(
                'management.services.agent.preparation.compiler.get_model_by_model_id'
            ) as mock_get_model_by_id,
            patch(
                'management.services.agent.preparation.compiler._get_skills_for_template'
            ) as mock_get_skills,
            patch(
                'management.services.agent.preparation.compiler._get_skill_script_tools'
            ) as mock_get_skill_tools,
            patch(
                'management.services.agent.preparation.tools.get_knowledge_name_map_by_index_names'
            ) as mock_get_knowledge_name_map,
        ):
            mock_search_agent.return_value = {
                "name": "test_agent",
                "description": "test description",
                "prompt": "test duty",
                "max_steps": 5,
                "model_ids": [123],
                "provide_run_summary": True,
            }
            mock_query_sub.return_value = []

            kb_tool_1 = Mock()
            kb_tool_1.class_name = "KnowledgeBaseSearchTool"
            kb_tool_1.name = "kb_tool_1"
            kb_tool_1.params = {"index_names": ["idx_a", "idx_b"]}
            kb_tool_1.metadata = {
                "allowed_index_names": ["idx_a", "idx_b"],
                "index_name_to_display_map": {"idx_a": "idx_a", "idx_b": "idx_b"}
            }

            other_tool = Mock()
            other_tool.class_name = "OtherTool"
            other_tool.name = "other_tool"
            other_tool.params = {}

            kb_tool_2 = Mock()
            kb_tool_2.class_name = "KnowledgeBaseSearchTool"
            kb_tool_2.name = "kb_tool_2"
            kb_tool_2.params = {"index_names": ["idx_c"]}
            kb_tool_2.metadata = {
                "allowed_index_names": ["idx_c"],
                "index_name_to_display_map": {"idx_c": "idx_c"}
            }

            mock_create_tools.return_value = [kb_tool_1, other_tool, kb_tool_2]
            mock_get_template.return_value = {"system_prompt": "{{ knowledge_base_summary }}"}
            mock_tenant_config.get_app_config.side_effect = ["TestApp", "Test Description"]
            mock_build_memory.return_value = Mock(
                user_config=Mock(memory_switch=False),
                memory_config={},
                tenant_id="tenant_1",
                user_id="user_1",
                agent_id="agent_1",
            )
            mock_prepare_templates.return_value = {"system_prompt": "populated_system_prompt"}
            mock_get_model_by_id.return_value = {"display_name": "test_model"}
            mock_get_skills.return_value = []
            mock_get_skill_tools.return_value = []
            # Mock knowledge_name_map to return index_name as fallback
            mock_get_knowledge_name_map.return_value = {"idx_a": "idx_a", "idx_b": "idx_b"}

            mock_es_instance = Mock()
            mock_es_instance.get_summary.side_effect = [
                {"summary": "AAA"},
                Exception("boom"),
            ]
            mock_es_service.return_value = mock_es_instance

            await create_agent_config(
                "agent_1",
                "tenant_1",
                "user_1",
                "zh",
                "test query",
                runtime_knowledge_context={
                    "scope": {"local_capable": True, "aidp_capable": False,
                              "local_disabled": False, "aidp_disabled": False,
                              "local_display_names": ["selected resources"], "aidp_display_names": []},
                },
            )

            assert mock_es_instance.get_summary.call_args_list == [
                ((), {"index_name": "idx_a"}),
                ((), {"index_name": "idx_b"}),
            ]
            mock_logger.warning.assert_called_once()
            assert "idx_b" in mock_logger.warning.call_args[0][0]

            mock_prepare_templates.assert_not_called()
            assert preparation_compiler.build_context_inputs.call_args.kwargs[
                "knowledge_base_summaries"
            ] == [{"index_name": "idx_a", "display_name": "idx_a", "summary": "AAA"}]
            assert preparation_compiler.build_context_inputs.call_args.kwargs[
                "knowledge_scope"
            ]["local_display_names"] == ["selected resources"]

            # Ensure only the first KnowledgeBaseSearchTool is processed.
            assert "idx_c" not in str(mock_es_instance.get_summary.call_args_list)

    def test_scoped_summary_excludes_configured_but_denied_indices(self):
        """Permission-filtered indices must not enter the routing summary."""
        kb_tool = Mock(
            class_name="KnowledgeBaseSearchTool",
            params={"index_names": ["allowed-index", "denied-index"]},
            metadata={
                "allowed_index_names": ["allowed-index"],
                "index_name_to_display_map": {
                    "allowed-index": "Allowed Knowledge Base",
                    "denied-index": "Denied Knowledge Base",
                },
            },
        )

        with patch(
            'management.services.agent.preparation.resources.ElasticSearchService'
        ) as mock_es_service:
            mock_es_service.return_value.get_summary.return_value = {
                "summary": "Allowed summary"
            }
            summaries, no_indexes = (
                resource_preparation._build_effective_knowledge_base_summary(
                    [kb_tool],
                    include_empty_message=False,
                )
            )

        assert summaries == [{"index_name": "allowed-index", "display_name": "Allowed Knowledge Base",
                              "summary": "Allowed summary"}]
        assert no_indexes is False
        mock_es_service.return_value.get_summary.assert_called_once_with(
            index_name="allowed-index"
        )

    @pytest.mark.parametrize("language", ["zh", "en"])
    @pytest.mark.asyncio
    async def test_create_agent_config_knowledge_base_summary_no_indexes_message(
        self, language
    ):
        with (
            patch(
                'management.services.agent.preparation.compiler.search_agent_info_by_agent_id'
            ) as mock_search_agent,
            patch(
                'management.services.agent.preparation.compiler.query_sub_agent_relations'
            ) as mock_query_sub,
            patch(
                'management.services.agent.preparation.compiler.create_tool_config_list'
            ) as mock_create_tools,
            patch(
                'management.services.agent.preparation.compiler.get_agent_prompt_template'
            ) as mock_get_template,
            patch(
                'management.services.agent.preparation.compiler.tenant_config_manager'
            ) as mock_tenant_config,
            patch(
                'management.services.agent.preparation.compiler.build_memory_context'
            ) as mock_build_memory,
            patch(
                'management.services.agent.preparation.resources.ElasticSearchService'
            ) as mock_es_service,
            patch(
                'management.services.agent.preparation.inputs.prepare_prompt_templates'
            ) as mock_prepare_templates,
            patch(
                'management.services.agent.preparation.compiler.get_model_by_model_id'
            ) as mock_get_model_by_id,
        ):
            mock_search_agent.return_value = {
                "name": "test_agent",
                "description": "test description",
                "prompt": "test duty",
                "max_steps": 5,
                "model_ids": [123],
                "provide_run_summary": True,
            }
            mock_query_sub.return_value = []

            kb_tool = Mock()
            kb_tool.class_name = "KnowledgeBaseSearchTool"
            kb_tool.name = "kb_tool"
            kb_tool.params = {"index_names": []}
            mock_create_tools.return_value = [kb_tool]

            mock_get_template.return_value = {"system_prompt": "{{ knowledge_base_summary }}"}
            mock_tenant_config.get_app_config.side_effect = ["TestApp", "Test Description"]
            mock_build_memory.return_value = Mock(
                user_config=Mock(memory_switch=False),
                memory_config={},
                tenant_id="tenant_1",
                user_id="user_1",
                agent_id="agent_1",
            )
            mock_prepare_templates.return_value = {"system_prompt": "populated_system_prompt"}
            mock_get_model_by_id.return_value = {"display_name": "test_model"}

            await create_agent_config(
                "agent_1", "tenant_1", "user_1", language, "test query"
            )

            mock_es_service.assert_not_called()
            context_kwargs = preparation_compiler.build_context_inputs.call_args.kwargs
            assert context_kwargs["knowledge_base_summaries"] == []
            assert context_kwargs["knowledge_base_no_indexes"] is True

    @pytest.mark.asyncio
    async def test_create_agent_config_knowledge_base_summary_error(self):
        """Test case for error handling during knowledge base summary build"""
        with patch('management.services.agent.preparation.compiler.search_agent_info_by_agent_id') as mock_search_agent, \
                patch('management.services.agent.preparation.compiler.query_sub_agent_relations') as mock_query_sub, \
                patch('management.services.agent.preparation.compiler.create_tool_config_list') as mock_create_tools, \
                patch('management.services.agent.preparation.compiler.get_agent_prompt_template') as mock_get_template, \
                patch('management.services.agent.preparation.compiler.tenant_config_manager') as mock_tenant_config, \
                patch('management.services.agent.preparation.compiler.build_memory_context') as mock_build_memory, \
                patch('management.services.agent.preparation.compiler.AgentConfig') as mock_agent_config, \
                patch('management.services.agent.preparation.inputs.prepare_prompt_templates') as mock_prepare_templates, \
                patch('management.services.agent.preparation.compiler.get_model_by_model_id') as mock_get_model_by_id, \
                patch('management.services.agent.preparation.resources.logger') as mock_logger:

            # Set mock return values
            mock_search_agent.return_value = {
                "name": "test_agent",
                "description": "test description",
                "prompt": "test duty",
                "max_steps": 5,
                "model_ids": [123],
                "provide_run_summary": True
            }
            mock_query_sub.return_value = []

            # Create a tool that raises exception when accessing class_name
            mock_tool = MagicMock()
            type(mock_tool).class_name = PropertyMock(side_effect=["KnowledgeBaseSearchTool", Exception("Test Error")])
            mock_create_tools.return_value = [mock_tool]

            mock_get_template.return_value = {
                "system_prompt": "{{duty}} {{constraint}} {{few_shots}}"}
            mock_tenant_config.get_app_config.side_effect = [
                "TestApp", "Test Description"]
            mock_build_memory.return_value = Mock(
                user_config=Mock(memory_switch=False),
                memory_config={},
                tenant_id="tenant_1",
                user_id="user_1",
                agent_id="agent_1"
            )
            mock_prepare_templates.return_value = {
                "system_prompt": "populated_system_prompt"}
            mock_get_model_by_id.return_value = {"display_name": "test_model"}

            await create_agent_config("agent_1", "tenant_1", "user_1", "zh", "test query")

            # Verify that error was logged
            mock_logger.error.assert_any_call("Failed to build knowledge base summary: Test Error")

        @pytest.mark.asyncio
        async def test_create_agent_config_includes_parallel_executor(self):
            """parallel_executor is always included as a system-managed tool."""
            with patch('management.services.agent.preparation.compiler.search_agent_info_by_agent_id') as mock_search, \
                    patch('management.services.agent.preparation.compiler.query_sub_agent_relations', return_value=[]), \
                    patch('management.services.agent.preparation.compiler.create_tool_config_list', return_value=[]), \
                    patch('management.services.agent.preparation.compiler.get_agent_prompt_template') as mock_get_template, \
                    patch('management.services.agent.preparation.compiler.tenant_config_manager') as mock_tenant_config, \
                    patch('management.services.agent.preparation.compiler.build_memory_context') as mock_build_memory, \
                    patch('management.services.agent.preparation.compiler.AgentConfig') as mock_agent_config, \
                    patch('management.services.agent.preparation.inputs.prepare_prompt_templates') as mock_prepare_templates, \
                    patch('management.services.agent.preparation.compiler.get_model_by_model_id') as mock_get_model_by_id, \
                    patch('management.services.agent.preparation.compiler._get_skills_for_template', return_value=[]):
                mock_search.return_value = {
                    "name": "test_agent", "description": "desc",
                    "prompt": "d", "max_steps": 5,
                    "model_ids": [123], "provide_run_summary": False,
                }
                mock_get_template.return_value = {"system_prompt": "{{duty}}"}
                mock_tenant_config.get_app_config.side_effect = ["App", "Desc"]
                mock_build_memory.return_value = Mock(
                    user_config=Mock(memory_switch=False),
                    memory_config={}, tenant_id="t", user_id="u", agent_id="a",
                )
                mock_prepare_templates.return_value = {"system_prompt": "p"}
                mock_get_model_by_id.return_value = {"display_name": "m"}

                await create_agent_config("agent_1", "tenant_1", "user_1", "zh", "")

                tools = mock_agent_config.call_args[1]["tools"]
                # Last tool should be parallel_executor
                last_tool = tools[-1]
                assert last_tool.name == "parallel_executor"
                assert last_tool.class_name == "ParallelExecutorTool"
                assert last_tool.source == "local"

class TestCreateModelConfigList:
    """Tests for the create_model_config_list function"""

    def test_reasoning_helpers_filter_model_fields_and_resolve_effort(self):
        from nexent.core.model_service.compatibility import legacy_config as module

        assert module.legacy_thinking_enabled(None) is False
        assert module.legacy_thinking_enabled({"enable_thinking": True}) is True
        assert module.legacy_thinking_enabled({"enable_thinking": False}) is False
        assert module.legacy_thinking_enabled({"reasoning_effort": "high"}) is True

        assert module.legacy_extra_body({
            "enable_thinking": True,
            "reasoning_effort": "high",
            "temperature": 0.2,
            "__custom__": {"top_k": 4},
        }) == {"enable_thinking": True, "temperature": 0.2, "top_k": 4}

        supported = {"status": "supported", "levels": ["low", "high"], "default": "high"}
        assert module.legacy_reasoning_effort(
            {"enable_thinking": True, "reasoning_effort": "low"}, supported
        ) == "low"
        assert module.legacy_reasoning_effort(
            {"enable_thinking": True, "reasoning_effort": "medium"}, supported
        ) == "high"
        assert module.legacy_reasoning_effort(
            {"enable_thinking": True}, {"status": "supported", "levels": [], "default": None}
        ) is None
        assert module.legacy_reasoning_effort(
            {"enable_thinking": True}, {"status": "unsupported"}
        ) is None
        assert module.legacy_reasoning_effort(
            {"enable_thinking": True, "reasoning_effort": "high"},
            {"status": "unsupported"},
        ) == "high"
        assert module.legacy_reasoning_effort(
            {"enable_thinking": True, "reasoning_effort": "auto"}, supported
        ) is None
        assert module.legacy_reasoning_effort(
            {"enable_thinking": False, "reasoning_effort": "high"}, supported
        ) is None

        budget_capability = {
            "status": "supported",
            "controls": [{"type": "budget_tokens", "min": 128, "max": 32768}],
        }
        assert module.legacy_reasoning_budget(
            {"enable_thinking": True, "reasoning_budget_tokens": 64},
            budget_capability,
        ) == 128
        assert module.legacy_reasoning_budget(
            {"enable_thinking": True, "reasoning_budget_tokens": 65536},
            budget_capability,
        ) == 32768
        assert module.legacy_reasoning_budget(
            {"enable_thinking": True, "reasoning_budget_tokens": 4096},
            {"status": "supported", "controls": []},
        ) == 4096
        for value in (True, 0, -1, "4096"):
            assert module.legacy_reasoning_budget(
                {"enable_thinking": True, "reasoning_budget_tokens": value},
                budget_capability,
            ) is None

    def test_reasoning_capability_resolver_delegates_to_catalog(self):
        module = model_bindings
        capability = {"status": "supported", "levels": ["low"], "default": "low"}
        loader = types.ModuleType("configs.model_catalog_loader")
        resolver = MagicMock(return_value=capability)
        loader.resolve_reasoning_capability = resolver
        configs = types.ModuleType("configs")
        configs.__path__ = []
        with patch.dict(
            sys.modules,
            {"configs": configs, "configs.model_catalog_loader": loader},
        ):
            assert module._resolve_reasoning_capability(
                "openai/o3", "https://api.openai.com/v1", "openai"
            ) == capability
        resolver.assert_called_once_with(
            model_name="openai/o3",
            base_url="https://api.openai.com/v1",
            provider_hint="openai",
        )

    @pytest.mark.asyncio
    async def test_create_model_config_list(self, monkeypatch):
        """Test case for model configuration list creation"""
        # Reset mock call count before test
        mock_model_config.reset_mock()
        monkeypatch.setattr("infrastructure.agent_model_config.ModelConfig", mock_model_config)

        with patch('infrastructure.agent_model_catalog.get_model_records') as mock_get_records, \
                patch('infrastructure.agent_model_catalog.get_bound_model') as mock_manager, \
                patch('infrastructure.agent_model_catalog.get_model_name_from_config') as mock_get_model_name, \
                patch('infrastructure.agent_model_config.add_repo_to_name') as mock_add_repo:

            # Mock database records
            mock_get_records.return_value = [
                {
                    "display_name": "GPT-4",
                    "api_key": "gpt4_key",
                    "model_repo": "openai",
                    "model_name": "gpt-4",
                    "base_url": "https://api.openai.com"
                },
                {
                    "display_name": "Claude",
                    "api_key": "claude_key",
                    "model_repo": "anthropic",
                    "model_name": "claude-3",
                    "base_url": "https://api.anthropic.com"
                }
            ]

            # Mock tenant config for main_model and sub_model
            mock_manager.return_value = {
                "api_key": "main_key",
                "model_name": "main_model",
                "base_url": "http://main.url"
            }

            # Mock utility functions
            mock_add_repo.side_effect = ["openai/gpt-4", "anthropic/claude-3"]
            mock_get_model_name.return_value = "main_model_name"

            result = await create_model_config_list("tenant_1")

            # Should have 4 models: 2 from database + 2 default (main_model, sub_model)
            assert len(result) == 4

            # Verify get_model_records was called correctly
            mock_get_records.assert_called_once_with({"model_type": "llm"}, "tenant_1")

            # Verify tenant_config_manager was called for default models
            mock_manager.assert_called_once_with("tenant_1", "llm")

            # Verify ModelConfig was called 4 times
            assert mock_model_config.call_count == 4

            # Verify the calls to ModelConfig
            calls = mock_model_config.call_args_list

            # First call: GPT-4 model from database
            assert calls[0][1]['cite_name'] == "GPT-4"
            assert calls[0][1]['api_key'] == "gpt4_key"
            assert calls[0][1]['model_name'] == "openai/gpt-4"
            assert calls[0][1]['url'] == "https://api.openai.com"
            assert calls[0][1]['prompt_cache'] is None

            # Second call: Claude model from database
            assert calls[1][1]['cite_name'] == "Claude"
            assert calls[1][1]['api_key'] == "claude_key"
            assert calls[1][1]['model_name'] == "anthropic/claude-3"
            assert calls[1][1]['url'] == "https://api.anthropic.com"

            # Third call: main_model
            assert calls[2][1]['cite_name'] == "main_model"
            assert calls[2][1]['api_key'] == "main_key"
            assert calls[2][1]['model_name'] == "main_model_name"
            assert calls[2][1]['url'] == "http://main.url"

            # Fourth call: sub_model
            assert calls[3][1]['cite_name'] == "sub_model"
            assert calls[3][1]['api_key'] == "main_key"
            assert calls[3][1]['model_name'] == "main_model_name"
            assert calls[3][1]['url'] == "http://main.url"

    @pytest.mark.asyncio
    async def test_create_model_config_list_includes_reasoning_metadata(self, monkeypatch):
        mock_model_config.reset_mock()
        monkeypatch.setattr("infrastructure.agent_model_config.ModelConfig", mock_model_config)
        capability = {"status": "supported", "levels": ["low", "high"], "default": "high"}
        with patch('infrastructure.agent_model_catalog.get_model_records') as records, \
                patch('infrastructure.agent_model_catalog.get_bound_model') as manager, \
                patch('infrastructure.agent_model_config.get_model_name_from_config', return_value="default"), \
                patch('infrastructure.agent_model_config.add_repo_to_name', return_value="openai/o3"), \
                patch('infrastructure.agent_model_config._resolve_reasoning_capability', return_value=capability):
            records.return_value = [{
                "display_name": "O3",
                "api_key": "key",
                "model_repo": "openai",
                "model_name": "o3",
                "base_url": "https://api.openai.com/v1",
                "model_factory": "openai",
                "extra_params": {"enable_thinking": True, "reasoning_effort": "low"},
            }]
            manager.return_value = {
                "api_key": "key",
                "model_name": "default",
                "base_url": "https://api.openai.com/v1",
            }

            await create_model_config_list("tenant-1")

        first_call = mock_model_config.call_args_list[0].kwargs
        assert first_call["enable_thinking"] is True
        assert first_call["reasoning_effort"] == "low"
        assert first_call["reasoning_capability"] == capability

    @pytest.mark.asyncio
    async def test_create_model_config_list_empty_database(self):
        """Test case when database returns no records"""
        # Reset mock call count before test
        mock_model_config.reset_mock()

        with patch('infrastructure.agent_model_catalog.get_model_records') as mock_get_records, \
                patch('infrastructure.agent_model_catalog.get_bound_model') as mock_manager, \
                patch('infrastructure.agent_model_config.get_model_name_from_config') as mock_get_model_name:

            # Mock empty database records
            mock_get_records.return_value = []

            # Mock tenant config for main_model and sub_model
            mock_manager.return_value = {
                "api_key": "main_key",
                "model_name": "main_model",
                "base_url": "http://main.url"
            }

            mock_get_model_name.return_value = "main_model_name"

            result = await create_model_config_list("tenant_1")

            # Should have 2 models: only default models (main_model, sub_model)
            assert len(result) == 2

            # Verify ModelConfig was called 2 times
            assert mock_model_config.call_count == 2

            # Verify both calls are for default models
            calls = mock_model_config.call_args_list
            assert calls[0][1]['cite_name'] == "main_model"
            assert calls[1][1]['cite_name'] == "sub_model"

    @pytest.mark.asyncio
    async def test_create_model_config_list_no_model_name_in_config(self):
        """Test case when tenant config has no model_name"""
        # Reset mock call count before test
        mock_model_config.reset_mock()

        with patch('infrastructure.agent_model_catalog.get_model_records') as mock_get_records, \
                patch('infrastructure.agent_model_catalog.get_bound_model') as mock_manager, \
                patch('infrastructure.agent_model_config.get_model_name_from_config') as mock_get_model_name:

            # Mock empty database records
            mock_get_records.return_value = []

            # Mock tenant config without model_name
            mock_manager.return_value = {
                "api_key": "main_key",
                "base_url": "http://main.url"
                # No model_name field
            }

            result = await create_model_config_list("tenant_1")

            # Should have 2 models: only default models (main_model, sub_model)
            assert len(result) == 2

            # Verify ModelConfig was called 2 times with empty model_name
            assert mock_model_config.call_count == 2

            calls = mock_model_config.call_args_list
            assert calls[0][1]['cite_name'] == "main_model"
            assert calls[0][1]['model_name'] == ""  # Should be empty when no model_name in config
            assert calls[1][1]['cite_name'] == "sub_model"
            assert calls[1][1]['model_name'] == ""  # Should be empty when no model_name in config


class TestFilterMcpServersAndTools:
    """Tests for the filter_mcp_servers_and_tools function"""

    def test_filter_mcp_servers_with_mcp_tools(self):
        """Test case for filtering logic when MCP tools are present"""
        # Create mock objects
        mock_tool = Mock()
        mock_tool.source = "mcp"
        mock_tool.usage = "test_server"

        mock_agent_config = Mock()
        mock_agent_config.tools = [mock_tool]
        mock_agent_config.worker_agents = []

        mcp_info_dict = {
            "test_server": {
                "remote_mcp_server": "http://test.server"
            }
        }

        # Execute the function
        result = filter_mcp_servers_and_tools(mock_agent_config, mcp_info_dict)

        # Verify the result
        assert result == ["http://test.server"]

    def test_filter_mcp_servers_no_mcp_tools(self):
        """Test case for filtering logic when no MCP tools are present"""
        mock_tool = Mock()
        mock_tool.source = "local"

        mock_agent_config = Mock()
        mock_agent_config.tools = [mock_tool]
        mock_agent_config.worker_agents = []

        mcp_info_dict = {}

        result = filter_mcp_servers_and_tools(mock_agent_config, mcp_info_dict)

        # Should return an empty list if there are no MCP tools
        assert result == []

    def test_filter_mcp_servers_with_sub_agents(self):
        """Test case for filtering logic with sub-agents"""
        # Create mock tool for the sub-agent
        mock_sub_tool = Mock()
        mock_sub_tool.source = "mcp"
        mock_sub_tool.usage = "sub_server"

        mock_sub_agent = Mock()
        mock_sub_agent.tools = [mock_sub_tool]
        mock_sub_agent.worker_agents = []

        # Create mock tool for the main agent
        mock_main_tool = Mock()
        mock_main_tool.source = "mcp"
        mock_main_tool.usage = "main_server"

        mock_agent_config = Mock()
        mock_agent_config.tools = [mock_main_tool]
        mock_agent_config.worker_agents = [mock_sub_agent]

        mcp_info_dict = {
            "main_server": {
                "remote_mcp_server": "http://main.server"
            },
            "sub_server": {
                "remote_mcp_server": "http://sub.server"
            }
        }

        result = filter_mcp_servers_and_tools(mock_agent_config, mcp_info_dict)

        # Should contain the URLs of both servers
        assert len(result) == 2
        assert set(result) == {"http://main.server", "http://sub.server"}

    def test_filter_mcp_servers_unknown_server(self):
        """Test case for an unknown MCP server"""
        mock_tool = Mock()
        mock_tool.source = "mcp"
        mock_tool.usage = "unknown_server"

        mock_agent_config = Mock()
        mock_agent_config.tools = [mock_tool]
        mock_agent_config.worker_agents = []

        mcp_info_dict = {
            "different_server": {
                "remote_mcp_server": "http://different.server"
            }
        }

        result = filter_mcp_servers_and_tools(mock_agent_config, mcp_info_dict)

        # Unknown servers should not be included
        assert result == []


class TestCreateAgentRunInfo:
    @pytest.fixture
    def compiler(self, monkeypatch):
        from management.services.agent.preparation import evaluation_snapshot

        config = types.SimpleNamespace(model_name="llm", agent_core="smolagents", worker_agents=[])
        compile_agent = AsyncMock(return_value=config)
        catalog = AsyncMock(return_value=[])
        read_version = Mock(return_value=3)
        export = Mock()
        monkeypatch.setattr(run_preparation, "create_agent_config", compile_agent)
        monkeypatch.setattr(run_preparation, "create_model_config_list", catalog)
        monkeypatch.setattr(run_preparation, "_ensure_agent_reasoning_snapshot", Mock())
        monkeypatch.setattr(run_preparation, "query_current_version_no", read_version)
        monkeypatch.setattr(run_preparation, "search_agent_info_by_agent_id", Mock(return_value={}))
        monkeypatch.setattr(evaluation_snapshot, "compile_snapshot", export)
        return types.SimpleNamespace(config=config, compile_agent=compile_agent, catalog=catalog,
                                     read_version=read_version, export=export)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "debug,published,allow_memory,conversation,automation",
        [
            (False, 3, True, None, False),
            (False, 7, False, 42, True),
            (False, None, False, None, False),
            (True, 3, False, None, False),
            (True, 3, False, 42, False),
        ],
    )
    async def test_create_agent_run_info_pins_version_and_compiles_portable_inputs(
        self, compiler, debug, published, allow_memory, conversation, automation,
    ):
        compiler.read_version.return_value = published
        result = await create_agent_run_info(
            agent_id=7, minio_files=[], query="test query", history=[],
            user_id="user-a", tenant_id="tenant-a", language="en", is_debug=debug,
            allow_memory_search=allow_memory, conversation_id=conversation,
        )

        assert result is compiler.export.return_value
        assert compiler.compile_agent.await_args.kwargs["version_no"] == (0 if debug else published or 0)
        assert compiler.compile_agent.await_args.kwargs["allow_memory_search"] is allow_memory
        assert compiler.compile_agent.await_args.kwargs["portable_evaluation"] is True
        assert compiler.compile_agent.await_args.kwargs.get("include_automation_tool", False) is automation
        if automation:
            assert compiler.compile_agent.await_args.kwargs["automation_user_message"] == "test query"
        assert compiler.export.call_args.kwargs["run_input"].query == "test query"
        assert compiler.export.call_args.kwargs["language"] == "en"
        assert compiler.export.call_args.args[0] is compiler.config
        if debug:
            compiler.read_version.assert_not_called()
        else:
            compiler.read_version.assert_called_once_with(agent_id=7, tenant_id="tenant-a")

    @pytest.mark.asyncio
    async def test_create_agent_run_info_forwards_northbound_run(self, compiler):
        """The request-scoped marker reaches the snapshot, not the tool config."""
        result = await create_agent_run_info(
            agent_id=7, minio_files=[], query="test query", history=[],
            user_id="user-a", tenant_id="tenant-a", language="en", is_debug=False,
            northbound_run=True,
        )

        assert result is compiler.export.return_value
        assert compiler.export.call_args.kwargs["northbound_run"] is True
        assert "northbound_run" not in compiler.compile_agent.await_args.kwargs

        await create_agent_run_info(
            agent_id=7, minio_files=[], query="test query", history=[],
            user_id="user-a", tenant_id="tenant-a", language="en", is_debug=False,
        )
        assert compiler.export.call_args.kwargs["northbound_run"] is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize("settings,effort,budget,expected", [
        ({"temperature": 0.4}, "high", None, (0.4, "high", None)),
        ({"temperature": 0}, "low", None, (0, "low", None)),
        (None, None, 4096, (0.7, None, 4096)),
        (None, "auto", None, (0.7, "low", None)),
    ])
    async def test_prepared_root_reasoning_does_not_change_shared_model(
        self, compiler, settings, effort, budget, expected,
    ):
        from contracts.agentos import TurnModelGeneration
        from infrastructure.agent_model_overrides import apply_turn_model_generation

        control = ({"type": "budget_tokens", "min": 100, "max": 8192} if budget else
                   {"type": "effort", "values": ["low", "high"]})
        base = RuntimeModelConfig(
            cite_name="llm", model_name="llm", api_key="", url="https://fixture.invalid",
            temperature=0.7, enable_thinking=True, reasoning_effort=None if budget else "low",
            reasoning_capability={"status": "supported", "controls": [control]},
        )
        compiler.catalog.return_value = [base]
        generation = TurnModelGeneration.model_validate(
            {"settings": settings, "reasoning_effort": effort, "reasoning_budget_tokens": budget},
        )

        await create_agent_run_info(
            agent_id=7, minio_files=[], query="test", history=[], user_id="user-a", tenant_id="tenant-a",
            conversation_id=42, turn_generation=generation,
        )

        assert compiler.export.call_args.kwargs["turn_generation"] == generation
        root = compiler.export.call_args.args[1][-1]
        assert root == apply_turn_model_generation(base, generation, root.cite_name)
        assert (root.temperature, root.reasoning_effort, root.reasoning_budget_tokens) == expected
        assert base.temperature == 0.7 and base.cite_name == "llm"
        assert compiler.export.call_args.kwargs["source_model_alias"] == base.cite_name


@pytest.mark.parametrize(("suffix", "token", "custom", "headers"), [
    ("/mcp", None, None, {}),
    ("/mcp", "Bearer fixture", None, {"Authorization": "Bearer fixture"}),
    ("/mcp", None, {"X-Example": "value"}, {"X-Example": "value"}),
    ("/mcp", "Bearer fixture", {"X-Example": "value"}, {"Authorization": "Bearer fixture", "X-Example": "value"}),
    ("/mcp", None, "unused", {}),
    ("/sse", None, None, {}),
])
def test_runtime_mcp_endpoint_materializes_static_headers_from_its_record(suffix, token, custom, headers):
    records = [{
        "mcp_id": 7, "mcp_name": "fixture", "mcp_server": "https://fixture.invalid" + suffix,
        "enabled": True, "authorization_token": token, "custom_headers": custom,
    }]

    server_id, host = mcp_execution.select_mcp_server(records, "fixture", "tenant-a")

    assert server_id == 7
    assert host["url"] == "https://fixture.invalid" + suffix
    assert host["transport"] == ("sse" if suffix == "/sse" else "streamable-http")
    assert host.get("headers", {}) == headers


@pytest.mark.parametrize("records", [[], [{
    "mcp_id": 7, "mcp_name": "fixture", "mcp_server": "https://fixture.invalid/mcp",
    "enabled": False, "authorization_token": None, "custom_headers": None,
}]])
def test_runtime_rejects_unavailable_bound_mcp_server(records):
    with pytest.raises(LookupError, match="MCP server is not available"):
        mcp_execution.select_mcp_server(records, "fixture", "tenant-a")


@pytest.mark.parametrize(("records", "usage", "match"), [
    (
        [
            {"mcp_id": 7, "mcp_name": "fixture", "mcp_server": "https://fixture.invalid/mcp",
             "enabled": True, "authorization_token": None, "custom_headers": None},
            {"mcp_id": 9, "mcp_name": "fixture-clone", "mcp_server": "https://fixture.invalid/mcp",
             "enabled": True, "authorization_token": None, "custom_headers": None},
        ],
        "fixture",
        r"'fixture-clone' \(id 9\)",
    ),
    (
        [
            {"mcp_id": 7, "mcp_name": "fixture", "mcp_server": "",
             "enabled": True, "authorization_token": None, "custom_headers": None},
        ],
        "fixture",
        "without a server URL",
    ),
])
def test_runtime_reports_self_describing_mcp_endpoint_ambiguity(records, usage, match):
    # Regression: the ambiguity guard used to raise a bare "Ambiguous MCP
    # endpoint" ValueError; each failure mode now names the offending
    # registration so operators can locate and delete the duplicate record.
    with pytest.raises(ValueError, match=match) as excinfo:
        mcp_execution.select_mcp_server(records, usage, "tenant-a")
    # The guard re-runs when the Runtime re-resolves prepared runs, so the
    # message lands verbatim in run-failure logs: it must not carry server
    # URLs, whose query parameters may embed credentials.
    assert "fixture.invalid" not in str(excinfo.value)


def test_runtime_rejects_third_party_registration_pointing_at_local_endpoint(monkeypatch):
    monkeypatch.setattr(mcp_execution.environment, "LOCAL_MCP_SERVER", "http://local-mcp.invalid")
    records = [{
        "mcp_id": 7, "mcp_name": "fixture",
        "mcp_server": mcp_execution.get_tenant_local_mcp_server("tenant-a"),
        "enabled": True, "authorization_token": None, "custom_headers": None,
    }]

    with pytest.raises(ValueError, match="points at the local MCP endpoint") as excinfo:
        mcp_execution.select_mcp_server(records, "fixture", "tenant-a")
    assert "local-mcp.invalid" not in str(excinfo.value)


class TestJoinMinioFileDescriptionToQuery:
    """Tests for the join_minio_file_description_to_query function"""

    def test_build_internal_s3_url_prefers_object_name(self):
        file = {
            "object_name": "attachments/user/image.png",
            "url": "blob:http://localhost:3000/preview",
            "name": "image.png",
        }

        result = _build_internal_s3_url(file)

        assert result.endswith("/attachments/user/image.png")
        assert result.startswith("s3://")

    def test_build_internal_s3_url_rejects_blob_preview_url(self):
        file = {
            "url": "blob:http://localhost:3000/preview",
            "name": "image.png",
        }

        assert _build_internal_s3_url(file) == ""

    @pytest.mark.asyncio
    async def test_join_minio_file_description_to_query_with_files(self):
        """Test case with file descriptions"""
        minio_files = [
            {"url": "/nexent/1.pdf", "name": "1.pdf"},
            {"url": "/nexent/2.pdf", "name": "2.pdf"},
            {"no_description": "should be ignored"}
        ]
        query = "test query"

        result = await join_minio_file_description_to_query(minio_files, query)

        expected = "User uploaded files. The file information is as follows:\nFile name: 1.pdf, S3 URL: s3://nexent/1.pdf  [permanent]\n\nFile name: 2.pdf, S3 URL: s3://nexent/2.pdf  [permanent]\n\nUser wants to answer questions based on the information in the above files: test query"
        assert result == expected

    @pytest.mark.asyncio
    @pytest.mark.parametrize("query", ["Describe the images.", "q" * 11000], ids=["short-query", "long-query"])
    async def test_join_minio_file_description_to_query_preserves_long_input(self, query):
        names = [f"image-{index}.png" for index in range(16)] + ["image-9070.png"]
        minio_files = [
            {"name": name, "object_name": f"attachments/actor/{name}",
             "presigned_url": f"https://gateway.invalid/nb/v1/file/fetch?file={name}&signature={'x' * 800}"}
            for name in names
        ]

        result = await join_minio_file_description_to_query(minio_files, query)

        assert result.endswith(query)
        assert result.count("File name:") == 17
        assert all(f"File name: {file['name']}" in result and file["presigned_url"] in result for file in minio_files)

    @pytest.mark.asyncio
    async def test_join_minio_file_description_to_query_keeps_default_file_limit(self):
        minio_files = [
            {"name": f"image-{index:03}.png", "object_name": f"attachments/actor/{index:03}.png"}
            for index in range(51)
        ]
        result = await join_minio_file_description_to_query(minio_files, "Describe the images.")
        assert result.count("File name:") == 50
        assert "File name: image-049.png" in result
        assert "File name: image-050.png" not in result

    def test_convert_history_with_minio_files_returns_none_for_none(self):
        """None history should remain None for downstream SDK compatibility."""
        assert _convert_history_with_minio_files(None) is None


class TestPreparePromptTemplates:
    """Tests for the prepare_prompt_templates function"""

    @pytest.mark.asyncio
    async def test_prepare_prompt_templates_manager_zh(self):
        """Manager templates are loaded once through the bundle boundary."""
        with patch('management.services.agent.preparation.inputs.load_agent_prompt_bundle', wraps=_load_stub_prompt_bundle) as mock_loader:
            result = await prepare_prompt_templates(True, "zh")
            mock_loader.assert_called_once_with(is_manager=True, language="zh")
            assert result["system_prompt"] == ""
            assert "manager_agent" in result

class TestAdditionalAgentInfoCoverage:
    def test_build_long_term_memory_items_preserves_scope_metadata(self):
        context = types.SimpleNamespace(
            tenant_long_term=[{"content": "tenant preference", "metadata": {"version_id": 7}, "source": "manual"}],
            user_long_term=[types.SimpleNamespace(content="## Preferences\n\n- concise", metadata={"version_id": 8}, source="dreaming")],
        )
        result = preparation_compiler._build_long_term_memory_items(context)
        assert [item["scope"] for item in result] == ["tenant", "user"]
        assert [item["version_id"] for item in result] == [7, 8]
        assert result[1]["source"] == "dreaming"

    def test_resolve_input_budget_rejects_unknown_capacity_without_fixed_fallback(self):
        model_budget._CAPACITY_WARNING_EMITTED.clear()
        with patch('infrastructure.agent_run_budget.resolve_capacity',
                   side_effect=MockProviderCapabilityUnknown("unknown provider")), \
                patch('infrastructure.agent_run_budget.logger') as mock_logger:
            with pytest.raises(MockProviderCapabilityUnknown):
                _resolve_input_budget({"model_id": 7, "model_name": "unknown"})
        mock_logger.warning.assert_called_once()

    def test_resolve_context_budget_propagates_capacity_errors(self):
        capacity = MockModelCapacitySnapshot(model_name="legacy-model")
        calculator = MagicMock()
        calculator.calculate_context_budget.side_effect = MockUncertaintyReserveBasisUnknown("missing context")
        with patch(
            'infrastructure.agent_run_budget.ContextBudgetCalculator',
            return_value=calculator,
        ):
            with pytest.raises(MockUncertaintyReserveBasisUnknown, match="missing context"):
                _resolve_context_budget(
                    capacity_snapshot=capacity,
                    tenant_id="tenant-1",
                    agent_requested_output_tokens=None,
                    request_requested_output_tokens=512,
                )

    def test_ut_be_dpr_006_plan_tools_follow_planning_mode(self):
        """UT-BE-DPR-006: execution mode omits plan tools; planning mode adds both."""
        tools = []
        mock_tool_config.reset_mock()
        first_tool = MagicMock(name="create_plan")
        first_tool.name = "create_plan"
        first_tool.class_name = "CreatePlanTool"
        first_tool.source = "mcp"
        first_tool.usage = first_tool.origin_name = None
        second_tool = MagicMock(name="update_plan")
        second_tool.name = "update_plan"
        second_tool.class_name = "UpdatePlanTool"
        second_tool.source = "mcp"
        second_tool.usage = second_tool.origin_name = None
        mock_tool_config.side_effect = [first_tool, second_tool]

        try:
            with patch("infrastructure.agent_tool_config.ToolConfig", mock_tool_config):
                tool_preparation._inject_plan_tools(tools, False)
                assert tools == []
                assert mock_tool_config.call_count == 0

                tool_preparation._inject_plan_tools(tools, True)
                tool_preparation._inject_plan_tools(tools, True)
                assert mock_tool_config.call_count == 2
        finally:
            mock_tool_config.side_effect = None

        assert [tool.name for tool in tools] == ["create_plan", "update_plan"]

    def test_resolve_runtime_tool_records_rejects_missing_or_unavailable_dependency(self):
        common_patches = (
            patch(
                'management.services.agent.resource_resolver.search_tools_for_sub_agent',
                return_value=[],
            ),
            patch(
                'management.services.agent.resource_resolver.skill_db.search_skills_for_agent',
                return_value=[{"skill_id": 1, "config_values": {}}],
            ),
            patch(
                'management.services.agent.resource_resolver.skill_db.get_skill_by_id',
                return_value={"name": "skill", "tool_ids": [5]},
            ),
        )
        with common_patches[0], common_patches[1], common_patches[2], patch(
            'management.services.agent.resource_resolver.query_tools_by_ids', return_value=[]
        ):
            with pytest.raises(ValidationError, match="missing tools"):
                _resolve_runtime_tool_records(1, "tenant-1")

        with common_patches[0], common_patches[1], common_patches[2], patch(
            'management.services.agent.resource_resolver.query_tools_by_ids',
            return_value=[{"tool_id": 5, "name": "required", "is_available": False}],
        ):
            with pytest.raises(ValidationError, match="unavailable tool"):
                _resolve_runtime_tool_records(1, "tenant-1")


class TestExtractUrlFromCard:
    """Tests for the _extract_url_from_card function"""

    def test_extract_url_from_card_none(self):
        """Test case for None raw_card"""
        result = _extract_url_from_card(None)
        assert result == ""

    def test_extract_url_from_card_empty_dict(self):
        """Test case for empty dict raw_card"""
        result = _extract_url_from_card({})
        assert result == ""

    def test_extract_url_from_card_no_interfaces(self):
        """Test case for card with url but no supportedInterfaces"""
        raw_card = {"name": "test_agent", "url": "http://example.com/agent"}
        result = _extract_url_from_card(raw_card)
        assert result == "http://example.com/agent"

    def test_extract_url_from_card_empty_interfaces(self):
        """Test case for card with empty supportedInterfaces"""
        raw_card = {
            "name": "test_agent",
            "url": "http://example.com/agent",
            "supportedInterfaces": []
        }
        result = _extract_url_from_card(raw_card)
        assert result == "http://example.com/agent"

    def test_extract_url_from_card_prefers_http_json_rpc(self):
        """Test case for preferring http-json-rpc protocol"""
        raw_card = {
            "name": "test_agent",
            "url": "http://fallback.com/agent",
            "supportedInterfaces": [
                {"protocolBinding": "http-streaming", "url": "http://streaming.com"},
                {"protocolBinding": "http-json-rpc", "url": "http://jsonrpc.com/agent"},
                {"protocolBinding": "sse", "url": "http://sse.com/agent"},
            ]
        }
        result = _extract_url_from_card(raw_card)
        assert result == "http://jsonrpc.com/agent"

    def test_extract_url_from_card_jsonrpc_variant(self):
        """Test case for jsonrpc protocol variant"""
        raw_card = {
            "name": "test_agent",
            "url": "http://fallback.com/agent",
            "supportedInterfaces": [
                {"protocolBinding": "jsonrpc", "url": "http://jsonrpc.com/agent"},
            ]
        }
        result = _extract_url_from_card(raw_card)
        assert result == "http://jsonrpc.com/agent"

    def test_extract_url_from_card_httpjsonrpc_variant(self):
        """Test case for httpjsonrpc protocol variant"""
        raw_card = {
            "name": "test_agent",
            "url": "http://fallback.com/agent",
            "supportedInterfaces": [
                {"protocolBinding": "httpjsonrpc", "url": "http://httpjsonrpc.com/agent"},
            ]
        }
        result = _extract_url_from_card(raw_card)
        assert result == "http://httpjsonrpc.com/agent"

    def test_extract_url_from_card_case_insensitive(self):
        """Test case for case-insensitive protocol matching"""
        raw_card = {
            "name": "test_agent",
            "url": "http://fallback.com/agent",
            "supportedInterfaces": [
                {"protocolBinding": "HTTP-JSON-RPC", "url": "http://uppercase.com/agent"},
            ]
        }
        result = _extract_url_from_card(raw_card)
        assert result == "http://uppercase.com/agent"

    def test_extract_url_from_card_fallback_to_first_interface(self):
        """Test case for fallback to first interface when no http-json-rpc"""
        raw_card = {
            "name": "test_agent",
            "url": "http://fallback.com/agent",
            "supportedInterfaces": [
                {"protocolBinding": "sse", "url": "http://sse.com/agent"},
                {"protocolBinding": "http-streaming", "url": "http://streaming.com/agent"},
            ]
        }
        result = _extract_url_from_card(raw_card)
        assert result == "http://sse.com/agent"

    def test_extract_url_from_card_fallback_skips_empty_url(self):
        """Test case for skipping interfaces with empty URL"""
        raw_card = {
            "name": "test_agent",
            "url": "http://fallback.com/agent",
            "supportedInterfaces": [
                {"protocolBinding": "sse", "url": ""},
                {"protocolBinding": "http-streaming", "url": "http://streaming.com/agent"},
            ]
        }
        result = _extract_url_from_card(raw_card)
        assert result == "http://streaming.com/agent"

    def test_extract_url_from_card_fallback_to_root_url(self):
        """Test case for fallback to root url when all interfaces have empty URL"""
        raw_card = {
            "name": "test_agent",
            "url": "http://fallback.com/agent",
            "supportedInterfaces": [
                {"protocolBinding": "sse", "url": ""},
                {"protocolBinding": "http-streaming", "url": ""},
            ]
        }
        result = _extract_url_from_card(raw_card)
        assert result == "http://fallback.com/agent"


class TestBuildExternalAgentConfig:
    """Tests for the _build_external_agent_config function"""

    def test_build_external_agent_config_basic(self):
        """Test case for building basic external agent config"""
        agent = {
            "external_agent_id": "ext_123",
            "name": "External Agent",
            "description": "An external A2A agent",
            "transport_type": "http-streaming",
            "protocol_version": "1.0",
            "protocol_type": "JSONRPC",
        }
        agent_url = "http://external.com/a2a"

        with patch('infrastructure.a2a_execution.ExternalA2AAgentConfig') as MockConfig:
            result = _build_external_agent_config(agent, agent_url)

            MockConfig.assert_called_once_with(
                agent_id="ext_123",
                name="External Agent",
                description="An external A2A agent",
                url="http://external.com/a2a",
                api_key=None,
                transport_type="http-streaming",
                protocol_version="1.0",
                protocol_type="JSONRPC",
                timeout=300.0,
                ssl_verify=True,
                raw_card=None,
                custom_headers=None,
            )
            assert result == MockConfig.return_value

    def test_build_external_agent_config_defaults(self):
        """Test case for building config with missing fields"""
        agent = {
            "external_agent_id": "ext_456",
        }
        agent_url = "http://default.com/agent"

        with patch('infrastructure.a2a_execution.ExternalA2AAgentConfig') as MockConfig:
            result = _build_external_agent_config(agent, agent_url)

            MockConfig.assert_called_once_with(
                agent_id="ext_456",
                name="Unknown",
                description="External A2A agent",
                url="http://default.com/agent",
                api_key=None,
                transport_type="http-streaming",
                protocol_version="1.0",
                protocol_type="JSONRPC",
                timeout=300.0,
                ssl_verify=True,
                raw_card=None,
                custom_headers=None,
            )
            assert result == MockConfig.return_value

    def test_build_external_agent_config_with_raw_card(self):
        """Test case for building config with raw_card"""
        agent = {
            "external_agent_id": "ext_789",
            "name": "Agent with Card",
            "description": "Agent with raw card",
            "raw_card": {"name": "raw_card_agent", "url": "http://raw.com"},
        }
        agent_url = "http://raw.com"

        with patch('infrastructure.a2a_execution.ExternalA2AAgentConfig') as MockConfig:
            result = _build_external_agent_config(agent, agent_url)

            call_kwargs = MockConfig.call_args[1]
            assert call_kwargs["agent_id"] == "ext_789"
            assert call_kwargs["raw_card"] == {"name": "raw_card_agent", "url": "http://raw.com"}
            assert result == MockConfig.return_value


@pytest.mark.parametrize("value", [True, False])
def test_build_external_config_preserves_ssl_preference(value):
    with patch('infrastructure.a2a_execution.ExternalA2AAgentConfig') as config:
        _build_external_agent_config({"external_agent_id": 1, "ssl_verify": value}, "https://peer")
        assert config.call_args.kwargs["ssl_verify"] is value


class TestGetExternalA2AAgents:
    """Tests for the _get_external_a2a_agents function"""

    def test_get_external_a2a_agents_skips_missing_url(self):
        """Test case for skipping agents without URL"""
        mock_query_result = [
            {
                "external_agent_id": "ext_1",
                "name": "Valid Agent",
                "agent_url": "http://valid.com/a2a",
            },
            {
                "external_agent_id": "ext_2",
                "name": "Invalid Agent",
                "description": "No URL available",
            },
        ]

        with patch('management.db.a2a.repository.query_external_sub_agents', return_value=mock_query_result):
            with patch('management.services.agent.preparation.resources._build_external_agent_config') as mock_build:
                result = _get_external_a2a_agents(agent_id=1, tenant_id="tenant_1")

                assert len(result) == 1
                mock_build.assert_called_once_with(mock_query_result[0], "http://valid.com/a2a")

    def test_get_external_a2a_agents_exception_handling(self):
        """Test case for exception handling"""
        with patch('management.db.a2a.repository.query_external_sub_agents', side_effect=Exception("Database error")):
            with patch('management.services.agent.preparation.resources.logger') as mock_logger:
                result = _get_external_a2a_agents(agent_id=1, tenant_id="tenant_1")

                assert result == []
                mock_logger.error.assert_called_once()
                assert "Get external A2A agents failed" in mock_logger.error.call_args[0][0]
                assert "Database error" in mock_logger.error.call_args[0][0]


class TestCreateToolConfigListWithDisplayNameMap:
    """Tests for create_tool_config_list with display_name_to_index_map functionality"""

    @pytest.fixture(autouse=True)
    def mock_filter_accessible_indices(self):
        """Pass-through mock for filter_accessible_indices for all tests in this class."""
        with patch('management.services.agent.preparation.tools.ElasticSearchService.filter_accessible_indices',
                   side_effect=lambda index_names, **kwargs: index_names):
            yield

    @pytest.mark.asyncio
    async def test_knowledge_base_with_partial_name_mapping(self):
        """Test that KnowledgeBaseSearchTool handles partial name mapping correctly"""
        mock_tool_instance = MagicMock()
        mock_tool_instance.class_name = "KnowledgeBaseSearchTool"

        with patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config, \
                patch('management.services.agent.preparation.tools.discover_langchain_tools', return_value=[]), \
                patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_search_tools, \
                patch('management.services.agent.preparation.tools.get_vector_db_core') as mock_get_vector_db_core, \
                patch('management.services.agent.preparation.tools.get_embedding_model_by_index_name') as mock_embedding, \
                patch('management.services.agent.preparation.tools.get_rerank_model') as mock_rerank, \
                patch('management.services.agent.preparation.tools.get_knowledge_name_map_by_index_names') as mock_get_knowledge_map:

            mock_tool_config.return_value = mock_tool_instance

            mock_search_tools.return_value = [
                {
                    "class_name": "KnowledgeBaseSearchTool",
                    "name": "knowledge_search",
                    "description": "Knowledge search tool",
                    "inputs": "string",
                    "output_type": "string",
                    "params": [
                        {"name": "index_names", "default": ["idx1", "idx2", "idx3"]},
                        {"name": "rerank", "default": False},
                    ],
                    "source": "local",
                    "usage": None
                }
            ]
            mock_get_vector_db_core.return_value = "vdb_core_instance"
            mock_embedding.return_value = ("embedding_instance", 123, {"status": "ok"})
            mock_rerank.return_value = None
            # Only idx1 is found in database, idx2 and idx3 are not found
            mock_get_knowledge_map.return_value = {
                "idx1": "Knowledge Base 1"
            }

            result = await create_tool_config_list("agent_1", "tenant_1", "user_1")

            # display_name_to_index_map should only contain the found mappings
            # Unfound indices will use index_name as fallback (which is not in get_knowledge_name_map result)
            assert "Knowledge Base 1" in result[0].metadata["display_name_to_index_map"]
            assert "idx3" not in result[0].metadata["display_name_to_index_map"]

    @pytest.mark.asyncio
    async def test_knowledge_base_no_embedding_model_raises_validation_error(self):
        """Test that ValidationError is raised when get_embedding_model_by_index_name returns None."""
        mock_tool_instance = MagicMock()
        mock_tool_instance.class_name = "KnowledgeBaseSearchTool"
        mock_tool_instance.params = {
            "index_names": ["idx1"],
            "rerank": False,
        }

        with patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config, \
                patch('management.services.agent.preparation.tools.discover_langchain_tools', return_value=[]), \
                patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_search_tools, \
                patch('management.services.agent.preparation.tools.get_vector_db_core') as mock_get_vector_db_core, \
                patch('management.services.agent.preparation.tools.get_rerank_model') as mock_rerank, \
                patch('management.services.agent.preparation.tools.get_knowledge_name_map_by_index_names') as mock_get_knowledge_map, \
                patch('management.services.agent.preparation.tools.get_embedding_model_by_index_name') as mock_get_emb_by_index:

            mock_tool_config.return_value = mock_tool_instance

            # Tool with non-empty index_names but no embedding model
            mock_search_tools.return_value = [
                {
                    "class_name": "KnowledgeBaseSearchTool",
                    "name": "knowledge_search",
                    "description": "Knowledge search tool",
                    "inputs": "string",
                    "output_type": "string",
                    "params": [
                        {"name": "index_names", "default": ["idx1"]},  # Non-empty list
                        {"name": "rerank", "default": False},
                    ],
                    "source": "local",
                    "usage": None
                }
            ]
            mock_get_vector_db_core.return_value = "vdb_core_instance"
            mock_rerank.return_value = None
            mock_get_knowledge_map.return_value = {"idx1": "Knowledge Base 1"}
            # Simulate get_embedding_model_by_index_name returning None
            mock_get_emb_by_index.return_value = (None, None, {"status": "needs_config", "message": "No model configured"})

            # Should raise ValidationError
            with pytest.raises(ValidationError) as exc_info:
                await create_tool_config_list("agent_1", "tenant_1", "user_1")

            # Verify error message contains guidance about configuring embedding model
            assert "Please configure an embedding model for this knowledge base" in str(exc_info.value)

class TestFilterMcpServersAndTools:
    """Tests for filter_mcp_servers_and_tools function"""

    def test_filter_mcp_servers_with_multiple_tools(self):
        """Test filtering with multiple MCP tools"""
        mock_tool1 = MagicMock()
        mock_tool1.source = "mcp"
        mock_tool1.usage = "server1"

        mock_tool2 = MagicMock()
        mock_tool2.source = "local"
        mock_tool2.usage = None

        mock_tool3 = MagicMock()
        mock_tool3.source = "mcp"
        mock_tool3.usage = "server2"

        mock_sub_agent = MagicMock()
        mock_sub_agent.tools = []
        mock_sub_agent.worker_agents = []

        mock_agent_config = MagicMock()
        mock_agent_config.tools = [mock_tool1, mock_tool2, mock_tool3]
        mock_agent_config.worker_agents = [mock_sub_agent]

        mcp_info_dict = {
            "server1": {"remote_mcp_server": "http://server1.example.com"},
            "server2": {"remote_mcp_server": "http://server2.example.com"},
        }

        result = filter_mcp_servers_and_tools(mock_agent_config, mcp_info_dict)

        assert sorted(result) == [
            "http://server1.example.com",
            "http://server2.example.com",
        ]


class TestFormatMinioFilesForContent:
    """Tests for the _format_minio_files_for_content function"""

    def test_format_minio_files_for_content_none_input(self):
        """Test case for None input returns empty string"""
        result = _format_minio_files_for_content(None)
        assert result == ""

    def test_format_minio_files_for_content_empty_list(self):
        """Test case for empty list returns empty string"""
        result = _format_minio_files_for_content([])
        assert result == ""

    def test_format_minio_files_for_content_non_list_input(self):
        """Test case for non-list input returns empty string"""
        result = _format_minio_files_for_content("not a list")
        assert result == ""
        result = _format_minio_files_for_content(123)
        assert result == ""
        result = _format_minio_files_for_content({"url": "test"})
        assert result == ""

    def test_format_minio_files_for_content_exceeds_max_files(self):
        """Test case when files exceed max_files limit"""
        minio_files = [
            {"url": f"bucket/file{i}.txt", "name": f"file{i}.txt"}
            for i in range(25)
        ]
        result = _format_minio_files_for_content(minio_files, max_files=20)
        assert "... (and 5 more files)" in result
        assert result.count("  - ") == 21  # 20 files + 1 truncation line

    def test_format_minio_files_for_content_all_files_invalid(self):
        """Test case when all files are invalid returns empty string"""
        minio_files = [
            {"name": "file1.txt"},
            {"url": "bucket/file2.txt"},
            "invalid"
        ]
        result = _format_minio_files_for_content(minio_files)
        assert result == ""

class TestConvertHistoryWithMinioFiles:
    """Tests for the _convert_history_with_minio_files function"""

    def test_convert_history_with_minio_files_none_input(self):
        """Test case for None input returns None"""
        result = _convert_history_with_minio_files(None)
        assert result is None

    def test_convert_history_with_minio_files_empty_list(self):
        """Test case for empty list returns empty list"""
        result = _convert_history_with_minio_files([])
        assert result == []

    def test_convert_history_with_minio_files_single_item_no_minio_files(self):
        """Test case for single history item without minio_files"""
        history = [
            HistoryItem(role="user", content="Hello", minio_files=None)
        ]
        result = _convert_history_with_minio_files(history)
        assert len(result) == 1
        assert result[0].role == "user"
        assert result[0].content == "Hello"

    def test_convert_history_with_minio_files_item_with_empty_minio_files_list(self):
        """Test case for history item with empty minio_files list"""
        history = [
            HistoryItem(role="user", content="Hello", minio_files=[])
        ]
        result = _convert_history_with_minio_files(history)
        assert len(result) == 1
        assert result[0].content == "Hello"

if __name__ == "__main__":
    pytest.main([__file__])


# ============================================================================
# Additional tests for improved coverage
# ============================================================================


class TestNormalizeToolParamsRequest:
    """Tests for _normalize_tool_params_request function."""

    def test_normalize_with_invalid_type_raises_validation_error(self):
        """Test that non-dict, non-ToolParamsRequest raises ValidationError."""
        with pytest.raises(ValidationError, match="tool_params must be an object"):
            _normalize_tool_params_request("invalid_string")

class TestGetAgentToolOverrides:
    """Tests for _get_agent_tool_overrides function."""

    def test_get_overrides_with_none_tool_params(self):
        """Test that None tool_params returns empty dict."""
        result = _get_agent_tool_overrides(None, "agent1")
        assert result == {}

    def test_get_overrides_with_none_agent_name(self):
        """Test that None agent_name returns empty dict."""
        tool_params = ToolParamsRequest(agents={"agent1": MockAgentToolParamsRequest(tools={"tool1": {"param1": "value1"}})})
        result = _get_agent_tool_overrides(tool_params, None)
        assert result == {}

class TestBuildInternalS3Url:
    """Tests for _build_internal_s3_url function."""

    def test_build_with_non_dict(self):
        """Test that non-dict input returns empty string."""
        assert _build_internal_s3_url("not a dict") == ""
        assert _build_internal_s3_url(None) == ""
        assert _build_internal_s3_url(123) == ""

    def test_build_with_empty_dict(self):
        """Test that empty dict returns empty string."""
        assert _build_internal_s3_url({}) == ""

    def test_build_with_object_name(self):
        """Test URL building with object_name."""
        result = _build_internal_s3_url({"object_name": "path/to/file.txt"})
        # Bucket name depends on test environment mock (MINIO_DEFAULT_BUCKET = "test-bucket")
        assert result.startswith("s3://")
        assert "path/to/file.txt" in result

    def test_build_with_object_name_leading_slash(self):
        """Test URL building with leading slash in object_name."""
        result = _build_internal_s3_url({"object_name": "/path/to/file.txt"})
        # Bucket name depends on test environment mock
        assert result.startswith("s3://")
        assert "path/to/file.txt" in result

    def test_build_with_s3_url_input(self):
        """Test that s3:// URL is returned as-is."""
        result = _build_internal_s3_url({"url": "s3://bucket/path/file.txt"})
        assert result == "s3://bucket/path/file.txt"

    def test_build_with_s3_single_slash(self):
        """Test URL building with s3:/ prefix."""
        result = _build_internal_s3_url({"url": "s3:/bucket/file.txt"})
        assert result == "s3://bucket/file.txt"

    def test_build_with_blob_url(self):
        """Test that blob: URL returns empty string."""
        assert _build_internal_s3_url({"url": "blob:http://example.com/file"}) == ""

    def test_build_with_s3_blob_url(self):
        """Test that s3:/blob: URL returns empty string."""
        assert _build_internal_s3_url({"url": "s3:/blob:http://example.com/file"}) == ""

    def test_build_with_http_url(self):
        """Test that non-s3 URL returns s3:/ prefixed version."""
        result = _build_internal_s3_url({"url": "https://example.com/file.txt"})
        assert result == "s3:/https://example.com/file.txt"


class TestMergeToolParams:
    """Tests for _merge_tool_params function."""

    def test_merge_with_extra_params(self):
        """Test that extra params take precedence."""
        tool_record = {"params": [{"name": "param1", "default": "default1"}]}
        override_params = {"param1": "override1"}
        extra_params = {"param1": "extra1", "internal_param": "secret"}
        result = _merge_tool_params(tool_record, override_params, extra_params)
        assert result == {"param1": "extra1", "internal_param": "secret"}

# ---------------------------------------------------------------------------
# W11 V1.5 - dispatch_profile_hit_total metric wiring
# ---------------------------------------------------------------------------


class TestDispatchProfileHitMetric:
    """Spec L710: every successful capacity resolve where the resolved snapshot
    carries a non-null capability_profile_version increments the dispatch
    profile-hit counter. Combined with accept_total at save time, this gives
    the 95% SLO 'accepted catalog suggestions produce expected runtime
    profile' (W11 spec L1162-1163).
    """

    def test_profile_hit_recorded_when_snapshot_carries_profile_version(self):
        counter = MagicMock()
        snapshot = MockModelCapacitySnapshot(
            model_name="gpt-4o",
            capability_profile_version="openai/gpt-4o@1",
        )
        with patch.object(
            model_budget,
            "_capacity_dispatch_profile_hit_total",
            counter,
        ), patch.object(
            model_budget,
            "resolve_capacity",
            return_value=snapshot,
        ):
            model_budget._resolve_input_budget(
                {"model_factory": "openai", "model_name": "gpt-4o"}
            )

        counter.add.assert_called_once_with(1, {"provider": "openai"})

    def test_recorder_no_op_when_counter_disabled(self):
        """OTel-optional guard: the helper must not raise when the counter
        is None so agent dispatch works in deployments without OpenTelemetry.
        """
        with patch.object(
            model_budget,
            "_capacity_dispatch_profile_hit_total",
            None,
        ):
            model_budget._record_dispatch_profile_hit("openai")


# ============================================================================
# KB Read Permission Control Tests for create_tool_config_list (Issue #3339)
# ============================================================================


@pytest.mark.asyncio
async def test_runtime_knowledge_records_reach_tool_constructor_without_mutation(mocker):
    from copy import deepcopy
    from types import SimpleNamespace

    original = [{"name": "aidp_search", "class_name": "AidpSearchTool", "params": []}]
    runtime = [{"name": "knowledge_base_search", "class_name": "KnowledgeBaseSearchTool",
                "description": "Search", "inputs": "{}", "output_type": "string",
                "params": [{"name": "top_k", "default": 8},
                           {"name": "index_names", "default": ["old"]}]}]
    before = deepcopy(runtime)
    prefix = 'management.services.agent.preparation.tools.'
    mocker.patch(prefix + "_resolve_runtime_tool_records", return_value=original)
    mocker.patch(prefix + "discover_langchain_tools", new_callable=AsyncMock, return_value=[])
    mocker.patch(prefix + "search_agent_info_by_agent_id", return_value={"name": "root"})
    mocker.patch(prefix + "get_vector_db_core", return_value=MagicMock())
    mocker.patch(prefix + "get_embedding_model_by_index_name", return_value=(MagicMock(), None, None))
    mocker.patch(prefix + "get_knowledge_name_map_by_index_names", return_value={"new": "Selected"})
    mocker.patch(prefix + "ElasticSearchService.filter_accessible_indices", return_value=["new"])
    mocker.patch(prefix + "ToolConfig", side_effect=lambda **kwargs: SimpleNamespace(metadata=None, **kwargs))
    configs = await tool_preparation.create_tool_config_list(
        1, "tenant", "user", runtime_knowledge_tools=runtime,
        tool_params={"agents": {"root": {"tools": {"knowledge_base_search": {"index_names": ["new"]}}}}},
    )
    assert len(configs) == 1
    assert configs[0].params["top_k"] == 8
    assert configs[0].params["index_names"] == ["new"]
    assert configs[0].metadata["allowed_index_names"] == ["new"]
    assert runtime == before
    assert original[0]["class_name"] == "AidpSearchTool"


class TestKBPermissionFilteringInCreateToolConfigList:
    """Tests for knowledge base permission filtering in create_tool_config_list."""

    @pytest.mark.asyncio
    async def test_create_tool_config_list_filters_inaccessible_kbs(self):
        """
        When user lacks read permission on some knowledge bases, those indices are filtered out
        from the KnowledgeBaseSearchTool's index_names.
        """
        with patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_tools, \
             patch('management.services.agent.preparation.tools.search_agent_info_by_agent_id', return_value={"name": "test_agent"}), \
             patch('management.services.agent.preparation.tools.get_knowledge_name_map_by_index_names') as mock_kb_map, \
             patch('management.services.agent.preparation.tools.get_vector_db_core') as mock_vdb, \
             patch('management.services.agent.preparation.tools.get_embedding_model_by_index_name') as mock_get_embedding, \
             patch('management.services.agent.preparation.tools.ElasticSearchService') as mock_es_service, \
             patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config:

            # Mock tool list with KnowledgeBaseSearchTool
            # params must be a list of dicts with "name" and "default" keys
            mock_tools.return_value = [{
                "class_name": "KnowledgeBaseSearchTool",
                "name": "knowledge_base_search",
                "description": "Search knowledge base",
                "inputs": "{}",
                "output_type": "string",
                "params": [
                    {"name": "index_names", "default": ["kb_allowed", "kb_forbidden", "kb_creator"]},
                    {"name": "top_k", "default": 5},
                ],
            }]

            # Mock permission check: kb_forbidden returns None, others return permissions
            def mock_filter(indices, user_id, tenant_id=None):
                return [idx for idx in indices if idx != "kb_forbidden"]

            mock_es_service.filter_accessible_indices = mock_filter
            mock_kb_map.return_value = {
                "kb_allowed": "Allowed KB",
                "kb_creator": "Creator KB",
            }
            mock_vdb.return_value = MagicMock()
            mock_get_embedding.return_value = (MagicMock(), None, None)

            # Create a simple class that stores params and allows modification
            class MockToolConfigInstance:
                def __init__(self):
                    self.params = {}
                    self.metadata = {}

            mock_tc_instance = MockToolConfigInstance()

            def capture_and_return(**kwargs):
                # Set all kwargs as attributes on the instance
                for key, value in kwargs.items():
                    setattr(mock_tc_instance, key, value)
                return mock_tc_instance
            mock_tool_config.side_effect = capture_and_return

            result = await tool_preparation.create_tool_config_list(
                agent_id="agent_123",
                tenant_id="tenant_456",
                user_id="user_789",
            )

            # Tool should retain the full configured scope while enforcing the ACL
            # through metadata.
            assert len(result) == 1
            assert mock_tc_instance.params["index_names"] == [
                "kb_allowed",
                "kb_forbidden",
                "kb_creator",
            ]
            assert mock_tc_instance.metadata["allowed_index_names"] == [
                "kb_allowed",
                "kb_creator",
            ]

    @pytest.mark.asyncio
    async def test_create_tool_config_list_keeps_tool_when_no_accessible_kbs(self):
        """
        When user has no read permission on any knowledge base, the KnowledgeBaseSearchTool
        is kept in the tool list with empty index_names. The SDK forward() will return a
        clear "no accessible knowledge base" message, allowing the LLM to explain the
        situation to the user instead of entering a retry loop against a non-existent tool.
        """
        with patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_tools, \
             patch('management.services.agent.preparation.tools.search_agent_info_by_agent_id', return_value={"name": "test_agent"}), \
             patch('management.services.agent.preparation.tools.ElasticSearchService') as mock_es_service, \
             patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config:

            mock_tools.return_value = [{
                "class_name": "KnowledgeBaseSearchTool",
                "name": "knowledge_base_search",
                "description": "Search knowledge base",
                "inputs": "{}",
                "output_type": "string",
                "params": [
                    {"name": "index_names", "default": ["kb1", "kb2"]},
                    {"name": "top_k", "default": 5},
                ],
            }]

            # All KBs are inaccessible - filter returns empty list
            def mock_filter(indices, user_id, tenant_id=None):
                return []  # Return empty list to simulate no accessible KBs

            mock_es_service.filter_accessible_indices = mock_filter

            # Create a simple class that stores params and allows modification
            class MockToolConfigInstance:
                def __init__(self):
                    self.params = {}
                    self.metadata = {}

            mock_tc_instance = MockToolConfigInstance()

            def capture_and_return(**kwargs):
                # Set all kwargs as attributes on the instance
                for key, value in kwargs.items():
                    setattr(mock_tc_instance, key, value)
                return mock_tc_instance
            mock_tool_config.side_effect = capture_and_return

            result = await tool_preparation.create_tool_config_list(
                agent_id="agent_123",
                tenant_id="tenant_456",
                user_id="user_789",
            )

            # Tool should be kept in the list (not skipped) so the LLM can call it
            # and receive a clear permission-denial message from the SDK forward()
            assert len(result) == 1
            assert mock_tc_instance.params["index_names"] == ["kb1", "kb2"]
            assert mock_tc_instance.metadata["allowed_index_names"] == []

    @pytest.mark.asyncio
    async def test_create_tool_config_list_normalizes_null_index_names(self):
        """A persisted null index_names value behaves like an empty KB selection."""
        with (
            patch(
                'management.services.agent.resource_resolver.search_tools_for_sub_agent'
            ) as mock_tools,
            patch(
                'management.services.agent.preparation.tools.search_agent_info_by_agent_id',
                return_value={"name": "workbench_main"},
            ),
            patch(
                'management.services.agent.preparation.tools.get_vector_db_core',
                return_value=MagicMock(),
            ),
            patch(
                'management.services.agent.preparation.tools.get_embedding_model_by_index_name'
            ) as mock_get_embedding,
            patch(
                'management.services.agent.preparation.tools.ToolConfig'
            ) as mock_tool_config,
        ):
            mock_tools.return_value = [{
                "class_name": "KnowledgeBaseSearchTool",
                "name": "knowledge_base_search",
                "description": "Search knowledge base",
                "inputs": "{}",
                "output_type": "string",
                "params": [
                    {"name": "index_names", "default": None},
                    {"name": "rerank", "default": False},
                ],
            }]

            class MockToolConfigInstance:
                def __init__(self):
                    self.params = {}
                    self.metadata = {}

            instance = MockToolConfigInstance()

            def capture_and_return(**kwargs):
                for key, value in kwargs.items():
                    setattr(instance, key, value)
                return instance

            mock_tool_config.side_effect = capture_and_return

            result = await tool_preparation.create_tool_config_list(
                agent_id="agent_123",
                tenant_id="tenant_456",
                user_id="user_789",
            )

            assert result == [instance]
            assert instance.params["index_names"] == []
            assert instance.metadata["allowed_index_names"] == []
            mock_get_embedding.assert_not_called()

    @pytest.mark.asyncio
    async def test_create_tool_config_list_preserves_order_after_filtering(self):
        """
        After filtering, the order of accessible knowledge bases is preserved.
        """
        with patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_tools, \
             patch('management.services.agent.preparation.tools.search_agent_info_by_agent_id', return_value={"name": "test_agent"}), \
             patch('management.services.agent.preparation.tools.get_knowledge_name_map_by_index_names') as mock_kb_map, \
             patch('management.services.agent.preparation.tools.get_vector_db_core') as mock_vdb, \
             patch('management.services.agent.preparation.tools.get_embedding_model_by_index_name') as mock_get_embedding, \
             patch('management.services.agent.preparation.tools.ElasticSearchService') as mock_es_service, \
             patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config:

            mock_tools.return_value = [{
                "class_name": "KnowledgeBaseSearchTool",
                "name": "knowledge_base_search",
                "description": "Search knowledge base",
                "inputs": "{}",
                "output_type": "string",
                "params": [
                    {"name": "index_names", "default": ["kb_a", "kb_b", "kb_c", "kb_d"]},
                    {"name": "top_k", "default": 5},
                ],
            }]

            # Filter out kb_a and kb_c, preserving relative order
            def mock_filter(indices, user_id, tenant_id=None):
                return [idx for idx in indices if idx in ["kb_b", "kb_d"]]

            mock_es_service.filter_accessible_indices = mock_filter
            mock_kb_map.return_value = {
                "kb_b": "B KB",
                "kb_d": "D KB",
            }
            mock_vdb.return_value = MagicMock()
            mock_get_embedding.return_value = (MagicMock(), None, None)

            # Create a simple class that stores params and allows modification
            class MockToolConfigInstance:
                def __init__(self):
                    self.params = {}
                    self.metadata = {}

            mock_tc_instance = MockToolConfigInstance()

            def capture_and_return(**kwargs):
                # Set all kwargs as attributes on the instance
                for key, value in kwargs.items():
                    setattr(mock_tc_instance, key, value)
                return mock_tc_instance
            mock_tool_config.side_effect = capture_and_return

            result = await tool_preparation.create_tool_config_list(
                agent_id="agent_123",
                tenant_id="tenant_456",
                user_id="user_789",
            )

            assert len(result) == 1
            assert mock_tc_instance.params["index_names"] == [
                "kb_a",
                "kb_b",
                "kb_c",
                "kb_d",
            ]
            assert mock_tc_instance.metadata["allowed_index_names"] == [
                "kb_b",
                "kb_d",
            ]



class TestCreateAgentConfigMemoryBuildFailure:
    """MemoryService initialization failures leave no unusable store tool."""

    @pytest.mark.asyncio
    async def test_memory_service_build_failure_skips_store_tool(self):
        """Storage failure is isolated while pipeline pre-search continues."""
        with patch('management.services.agent.preparation.compiler.search_agent_info_by_agent_id') as mock_search_agent, \
             patch('management.services.agent.preparation.compiler.query_sub_agent_relations', return_value=[]), \
             patch('management.services.agent.preparation.compiler._get_external_a2a_agents', return_value=[]), \
             patch('management.services.agent.preparation.compiler.create_tool_config_list',
                   new_callable=AsyncMock, return_value=[]), \
             patch('management.services.agent.preparation.compiler.get_agent_prompt_template', return_value={}), \
             patch('management.services.agent.preparation.compiler.tenant_config_manager') as mock_tenant_config, \
             patch('management.services.agent.preparation.compiler.build_memory_context') as mock_build_memory, \
             patch('management.services.agent.preparation.compiler._create_fixed_search_memory_tool') as mock_search_tool, \
             patch('management.services.agent.preparation.inputs.prepare_prompt_templates',
                   new_callable=AsyncMock, return_value={"system_prompt": "sp"}), \
             patch('management.services.agent.preparation.compiler.get_model_by_model_id',
                   return_value={"display_name": "model", "max_tokens": 1000}), \
             patch('management.services.agent.preparation.compiler.build_context_inputs', return_value=[]), \
             patch('management.services.agent.preparation.compiler.AgentConfig') as mock_agent_config, \
             patch('management.services.agent.preparation.compiler._get_skills_for_template', return_value=[]), \
             patch.dict(sys.modules, {
                 "management.services.memory.records": MagicMock(
                     _resolve_tenant_embedding_model_info=MagicMock(return_value=None),
                 ),
                 "management.services.memory.context": MagicMock(
                     get_memory_context_service=MagicMock(
                         return_value=MagicMock(
                             build_context=AsyncMock(
                                 side_effect=RuntimeError("long-term unavailable")
                             )
                         )
                     ),
                 ),
                 "management.services.memory.provider": MagicMock(
                     build_memory_service_for_agent=MagicMock(
                         side_effect=RuntimeError("DB connection lost")
                     ),
                 ),
             }):
            mock_search_agent.return_value = {
                "name": "test_agent", "description": "desc",
                "prompt": "", "max_steps": 5,
                "model_ids": [1], "provide_run_summary": False,
                "enable_context_manager": False,
            }
            mock_tenant_config.get_app_config.side_effect = ["App", "Desc"]
            mock_user_config = Mock()
            mock_user_config.memory_switch = True
            mock_user_config.agent_share_option = "always"
            mock_user_config.disable_agent_ids = []
            mock_user_config.disable_user_agent_ids = []
            mock_build_memory.return_value = Mock(
                user_config=mock_user_config, memory_config={},
                tenant_id="t1", user_id="u1", agent_id="a1",
            )
            mock_search_tool.return_value.forward = MagicMock(return_value="")

            # Should NOT raise - the exception is caught and warning logged
            result = await create_agent_config("a1", "t1", "u1", "en", "query")
            assert result is not None
            tool_names = [
                tool.name for tool in mock_agent_config.call_args.kwargs["tools"]
            ]
            assert "store_memory" not in tool_names
            assert any(
                "Vector memory unavailable" in event["content"]
                for event in mock_agent_config.call_args.kwargs["pre_run_tool_events"]
            )


class TestCreateAgentConfigMemoryContextServiceFailure:
    """ContextService failures do not switch pre-search retrieval modes."""

    @pytest.mark.asyncio
    async def test_memory_context_service_failure_skips_presearch(self):
        """Missing pipeline degrades to no memory without direct retrieval."""
        with patch('management.services.agent.preparation.compiler.search_agent_info_by_agent_id') as mock_search_agent, \
             patch('management.services.agent.preparation.compiler.query_sub_agent_relations', return_value=[]), \
             patch('management.services.agent.preparation.compiler._get_external_a2a_agents', return_value=[]), \
             patch('management.services.agent.preparation.compiler.create_tool_config_list',
                   new_callable=AsyncMock, return_value=[]), \
             patch('management.services.agent.preparation.compiler.get_agent_prompt_template', return_value={}), \
             patch('management.services.agent.preparation.compiler.tenant_config_manager') as mock_tenant_config, \
             patch('management.services.agent.preparation.compiler.build_memory_context') as mock_build_memory, \
             patch('management.services.agent.preparation.compiler._create_fixed_search_memory_tool') as mock_search_tool, \
             patch('management.services.agent.preparation.inputs.prepare_prompt_templates',
                   new_callable=AsyncMock, return_value={"system_prompt": "sp"}), \
             patch('management.services.agent.preparation.compiler.get_model_by_model_id',
                   return_value={"display_name": "model", "max_tokens": 1000}), \
             patch('management.services.agent.preparation.compiler.build_context_inputs', return_value=[]), \
             patch('management.services.agent.preparation.compiler.AgentConfig') as mock_agent_config, \
             patch('management.services.agent.preparation.compiler._get_skills_for_template', return_value=[]), \
             patch.dict(sys.modules, {
                 "management.services.memory.records": MagicMock(
                     _resolve_tenant_embedding_model_info=MagicMock(return_value=None),
                 ),
                 "management.services.memory.context": MagicMock(
                     get_memory_context_service=MagicMock(
                         side_effect=RuntimeError("config missing")
                     ),
                 ),
                 "management.services.memory.provider": MagicMock(
                     build_memory_service_for_agent=MagicMock(return_value=None),
                 ),
             }):
            mock_search_agent.return_value = {
                "name": "test_agent", "description": "desc",
                "prompt": "", "max_steps": 5,
                "model_ids": [1], "provide_run_summary": False,
                "enable_context_manager": False,
            }
            mock_tenant_config.get_app_config.side_effect = ["App", "Desc"]
            mock_user_config = Mock()
            mock_user_config.memory_switch = True
            mock_user_config.agent_share_option = "always"
            mock_user_config.disable_agent_ids = []
            mock_user_config.disable_user_agent_ids = []
            mock_build_memory.return_value = Mock(
                user_config=mock_user_config, memory_config={},
                tenant_id="t1", user_id="u1", agent_id="a1",
            )
            mock_search_tool.return_value.forward = MagicMock(return_value="")

            # Should NOT raise - the error is caught
            result = await create_agent_config("a1", "t1", "u1", "en", "query")
            assert result is not None
            mock_search_tool.assert_not_called()
            execution_logs = [
                event["content"]
                for event in mock_agent_config.call_args.kwargs["pre_run_tool_events"]
                if event["type"] == "execution_logs"
            ]
            assert execution_logs == [
                "Memory search unavailable: retrieval pipeline is not configured. "
                "Continuing without memory results."
            ]


class TestCreateAgentConfigMemoryProviderResults:
    """Memory provider return values determine available tools and pre-search."""

    @pytest.mark.asyncio
    async def test_available_memory_providers_register_store_tool(self):
        """Available providers register storage and execute pipeline pre-search."""
        memory_service = MagicMock(name="memory_service")
        memory_context_service = MagicMock(
            build_context=AsyncMock(
                return_value=types.SimpleNamespace(
                    tenant_long_term=(), user_long_term=()
                )
            )
        )
        memory_record_service_mod = types.ModuleType("management.services.memory.records")
        memory_record_service_mod._resolve_tenant_embedding_model_info = MagicMock(return_value=None)
        memory_context_service_mod = types.ModuleType("management.services.memory.context")
        memory_context_service_mod.get_memory_context_service = MagicMock(
            return_value=memory_context_service
        )
        memory_backend_adapter_mod = types.ModuleType("management.services.memory.provider")
        memory_backend_adapter_mod.build_memory_service_for_agent = MagicMock(
            return_value=memory_service
        )

        with patch('management.services.agent.preparation.compiler.search_agent_info_by_agent_id') as mock_search_agent, \
             patch('management.services.agent.preparation.compiler.query_sub_agent_relations', return_value=[]), \
             patch('management.services.agent.preparation.compiler._get_external_a2a_agents', return_value=[]), \
             patch('management.services.agent.preparation.compiler.create_tool_config_list', new_callable=AsyncMock, return_value=[]), \
             patch('management.services.agent.preparation.compiler.get_agent_prompt_template', return_value={}), \
             patch('management.services.agent.preparation.compiler.tenant_config_manager') as mock_tenant_config, \
             patch('management.services.agent.preparation.compiler.build_memory_context') as mock_build_memory, \
             patch('management.services.agent.preparation.compiler._create_fixed_search_memory_tool') as mock_search_tool, \
             patch('management.services.agent.preparation.inputs.prepare_prompt_templates', new_callable=AsyncMock, return_value={"system_prompt": "sp"}), \
             patch('management.services.agent.preparation.compiler.get_model_by_model_id', return_value={"display_name": "model", "max_tokens": 1000}), \
             patch('management.services.agent.preparation.compiler.build_context_inputs', return_value=[]), \
             patch('management.services.agent.preparation.compiler.ToolConfig', side_effect=lambda **kwargs: types.SimpleNamespace(**kwargs)), \
             patch('management.services.agent.preparation.compiler.AgentConfig') as mock_agent_config, \
             patch('management.services.agent.preparation.compiler._get_skills_for_template', return_value=[]), \
             patch.dict(sys.modules, {
                 "management.services.memory.records": memory_record_service_mod,
                 "management.services.memory.context": memory_context_service_mod,
                 "management.services.memory.provider": memory_backend_adapter_mod,
             }):
            mock_search_agent.return_value = {
                "name": "test_agent", "description": "desc", "prompt": "",
                "max_steps": 5,
                "model_ids": [1], "provide_run_summary": False,
                "enable_context_manager": False,
            }
            mock_tenant_config.get_app_config.side_effect = ["App", "Desc"]
            mock_build_memory.return_value = Mock(
                user_config=Mock(
                    memory_switch=True, agent_share_option="always",
                    disable_agent_ids=[], disable_user_agent_ids=[],
                ),
                memory_config={}, tenant_id="t1", user_id="u1", agent_id="a1",
            )
            mock_search_tool.return_value.forward.return_value = "No relevant memories found."

            await create_agent_config("a1", "t1", "u1", "en", "query")

            tools = mock_agent_config.call_args.kwargs["tools"]
            store_tool = next(tool for tool in tools if tool.name == "store_memory")
            assert store_tool.metadata["memory_service"] is memory_service
            memory_context_service.build_context.assert_awaited_once()
            assert memory_context_service.build_context.await_args.kwargs["layers"] == ["tenant", "user"]

    @pytest.mark.asyncio
    async def test_none_memory_providers_skip_store_and_presearch(self):
        """Provider None results are isolated as unavailable memory dependencies."""
        memory_record_service_mod = types.ModuleType("management.services.memory.records")
        memory_record_service_mod._resolve_tenant_embedding_model_info = MagicMock(return_value=None)
        memory_context_service_mod = types.ModuleType("management.services.memory.context")
        memory_context_service_mod.get_memory_context_service = MagicMock(return_value=None)
        memory_backend_adapter_mod = types.ModuleType("management.services.memory.provider")
        memory_backend_adapter_mod.build_memory_service_for_agent = MagicMock(return_value=None)

        with patch('management.services.agent.preparation.compiler.search_agent_info_by_agent_id') as mock_search_agent, \
             patch('management.services.agent.preparation.compiler.query_sub_agent_relations', return_value=[]), \
             patch('management.services.agent.preparation.compiler._get_external_a2a_agents', return_value=[]), \
             patch('management.services.agent.preparation.compiler.create_tool_config_list', new_callable=AsyncMock, return_value=[]), \
             patch('management.services.agent.preparation.compiler.get_agent_prompt_template', return_value={}), \
             patch('management.services.agent.preparation.compiler.tenant_config_manager') as mock_tenant_config, \
             patch('management.services.agent.preparation.compiler.build_memory_context') as mock_build_memory, \
             patch('management.services.agent.preparation.compiler._create_fixed_search_memory_tool') as mock_search_tool, \
             patch('management.services.agent.preparation.inputs.prepare_prompt_templates', new_callable=AsyncMock, return_value={"system_prompt": "sp"}), \
             patch('management.services.agent.preparation.compiler.get_model_by_model_id', return_value={"display_name": "model", "max_tokens": 1000}), \
             patch('management.services.agent.preparation.compiler.build_context_inputs', return_value=[]), \
             patch('management.services.agent.preparation.compiler.ToolConfig', side_effect=lambda **kwargs: types.SimpleNamespace(**kwargs)), \
             patch('management.services.agent.preparation.compiler.AgentConfig') as mock_agent_config, \
             patch('management.services.agent.preparation.compiler._get_skills_for_template', return_value=[]), \
             patch.dict(sys.modules, {
                 "management.services.memory.records": memory_record_service_mod,
                 "management.services.memory.context": memory_context_service_mod,
                 "management.services.memory.provider": memory_backend_adapter_mod,
             }):
            mock_search_agent.return_value = {
                "name": "test_agent", "description": "desc", "prompt": "",
                "max_steps": 5,
                "model_ids": [1], "provide_run_summary": False,
                "enable_context_manager": False,
            }
            mock_tenant_config.get_app_config.side_effect = ["App", "Desc"]
            mock_build_memory.return_value = Mock(
                user_config=Mock(
                    memory_switch=True, agent_share_option="always",
                    disable_agent_ids=[], disable_user_agent_ids=[],
                ),
                memory_config={}, tenant_id="t1", user_id="u1", agent_id="a1",
            )

            await create_agent_config("a1", "t1", "u1", "en", "query")

            tools = mock_agent_config.call_args.kwargs["tools"]
            assert all(tool.name != "store_memory" for tool in tools)
            mock_search_tool.assert_not_called()
            execution_logs = [
                event["content"]
                for event in mock_agent_config.call_args.kwargs["pre_run_tool_events"]
                if event["type"] == "execution_logs"
            ]
            assert execution_logs == [
                "Memory search unavailable: retrieval pipeline is not configured. "
                "Continuing without memory results."
            ]


class TestCreateToolConfigListAidpSearch:
    """Coverage for lines 1294-1297, 1310-1354: AidpSearchTool credential injection and permission filtering."""

    @pytest.fixture(autouse=True)
    def mock_filter_accessible_indices(self):
        """Pass-through mock for filter_accessible_indices for all tests in this class."""
        with patch("management.services.agent.preparation.tools.ElasticSearchService.filter_accessible_indices",
                   side_effect=lambda index_names, **kwargs: index_names):
            yield

    @pytest.mark.asyncio
    async def test_aidp_search_permission_whitelist_success(self):
        """When get_allowed_kds_list succeeds, allowed_kds_set is set in metadata."""
        access_module = MagicMock()
        access_module.resolve_current_aidp_access.return_value = types.SimpleNamespace(
            accessible_id_set={"kb_allowed_1", "kb_allowed_2", "kb_not_selected"},
            name_to_id={
                "Allowed 1": "kb_allowed_1",
                "Allowed 2": "kb_allowed_2",
                "Not selected": "kb_not_selected",
            },
            tenant_name_to_id={
                "Allowed 2": "kb_allowed_2",
                "Denied configured": "kb_not_accessible",
            },
        )
        with patch('management.services.agent.preparation.tools.discover_langchain_tools',
                   new_callable=AsyncMock, return_value=[]), \
             patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_tools, \
             patch('management.services.agent.preparation.tools.search_agent_info_by_agent_id',
                   return_value={"name": "test_agent"}), \
             patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config, \
             patch('management.services.agent.preparation.tools.AIDP_SERVER_URL', "https://aidp.test"), \
             patch('management.services.agent.preparation.tools.AIDP_API_KEY', "key"), \
             patch('management.services.agent.preparation.tools.AIDP_TENANT_ID', "tenant"), \
             patch.dict(sys.modules, {
                 "ext_components.aidp.services.aidp_access_service": access_module,
             }):

            mock_tools.return_value = [{
                "class_name": "AidpSearchTool",
                "name": "aidp_search",
                "description": "AIDP search",
                "inputs": "{}",
                "output_type": "string",
                "params": [{
                    "name": "kds_list",
                    "default": ["kb_allowed_2", "kb_not_accessible"],
                }],
                "source": "langchain",
                "usage": None,
            }]

            mock_tc_instance = Mock()
            mock_tc_instance.params = {}
            mock_tc_instance.metadata = None

            def capture_and_return(**kwargs):
                for key, value in kwargs.items():
                    setattr(mock_tc_instance, key, value)
                return mock_tc_instance

            mock_tool_config.side_effect = capture_and_return

            result = await tool_preparation.create_tool_config_list(
                agent_id="agent_1", tenant_id="tenant_1", user_id="user_1",
            )

            assert len(result) == 1
            assert mock_tc_instance.metadata is not None
            assert "allowed_kds_set" in mock_tc_instance.metadata
            assert mock_tc_instance.params["kds_list"] == [
                "kb_allowed_2",
                "kb_not_accessible",
            ]
            assert mock_tc_instance.metadata["allowed_kds_set"] == ["kb_allowed_2"]
            assert mock_tc_instance.metadata["kds_name_to_id_map"] == {
                "Allowed 2": "kb_allowed_2",
                "Denied configured": "kb_not_accessible",
            }

    @pytest.mark.asyncio
    async def test_aidp_search_permission_whitelist_failure_fallback(self):
        """Snapshot failure keeps configured scope but leaves execution denied."""
        access_module = MagicMock()
        access_module.resolve_current_aidp_access.side_effect = Exception("AIDP down")
        with patch('management.services.agent.preparation.tools.discover_langchain_tools',
                   new_callable=AsyncMock, return_value=[]), \
             patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_tools, \
             patch('management.services.agent.preparation.tools.search_agent_info_by_agent_id',
                   return_value={"name": "test_agent"}), \
             patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config, \
             patch('management.services.agent.preparation.tools.AIDP_SERVER_URL', "https://aidp.test"), \
             patch('management.services.agent.preparation.tools.AIDP_API_KEY', "key"), \
             patch('management.services.agent.preparation.tools.AIDP_TENANT_ID', "tenant"), \
             patch.dict(sys.modules, {
                 "ext_components.aidp.services.aidp_access_service": access_module,
             }):

            mock_tools.return_value = [{
                "class_name": "AidpSearchTool",
                "name": "aidp_search",
                "description": "AIDP search",
                "inputs": "{}",
                "output_type": "string",
                "params": [{"name": "kds_list", "default": ["kb_requested"]}],
                "source": "langchain",
                "usage": None,
            }]

            mock_tc_instance = Mock()
            mock_tc_instance.params = {}
            mock_tc_instance.metadata = None

            def capture_and_return(**kwargs):
                for key, value in kwargs.items():
                    setattr(mock_tc_instance, key, value)
                return mock_tc_instance

            mock_tool_config.side_effect = capture_and_return

            result = await tool_preparation.create_tool_config_list(
                agent_id="agent_1", tenant_id="tenant_1", user_id="user_1",
            )

            assert len(result) == 1
            # The configured scope is independent from permission resolution.
            assert mock_tc_instance.params["kds_list"] == ["kb_requested"]
            assert mock_tc_instance.metadata is not None
            assert mock_tc_instance.metadata["allowed_kds_set"] == []
            assert mock_tc_instance.metadata["kds_name_to_id_map"] == {}

    @pytest.mark.asyncio
    async def test_aidp_search_metadata_merges_langchain_tool(self):
        """When a langchain tool matches the AidpSearchTool class_name, it is merged into metadata."""
        matching_langchain_tool = Mock()
        matching_langchain_tool.name = "AidpSearchTool"

        with patch('management.services.agent.preparation.tools.discover_langchain_tools',
                   new_callable=AsyncMock, return_value=[matching_langchain_tool]), \
             patch('management.services.agent.resource_resolver.search_tools_for_sub_agent') as mock_tools, \
             patch('management.services.agent.preparation.tools.search_agent_info_by_agent_id',
                   return_value={"name": "test_agent"}), \
             patch('management.services.agent.preparation.tools.ToolConfig') as mock_tool_config, \
             patch('management.services.agent.preparation.tools.AIDP_SERVER_URL', "https://aidp.test"), \
             patch('management.services.agent.preparation.tools.AIDP_API_KEY', "key"), \
             patch('management.services.agent.preparation.tools.AIDP_TENANT_ID', "tenant"), \
             patch.dict(sys.modules, {
                 "ext_components.aidp.services": MagicMock(
                     aidp_permission_service=MagicMock(
                         get_allowed_kds_list=MagicMock(return_value=[]),
                     ),
                 ),
             }):

            mock_tools.return_value = [{
                "class_name": "AidpSearchTool",
                "name": "aidp_search",
                "description": "AIDP search",
                "inputs": "{}",
                "output_type": "string",
                "params": [],
                "source": "langchain",
                "usage": None,
            }]

            mock_tc_instance = Mock()
            mock_tc_instance.params = {}
            mock_tc_instance.metadata = None

            def capture_and_return(**kwargs):
                for key, value in kwargs.items():
                    setattr(mock_tc_instance, key, value)
                return mock_tc_instance

            mock_tool_config.side_effect = capture_and_return

            result = await tool_preparation.create_tool_config_list(
                agent_id="agent_1", tenant_id="tenant_1", user_id="user_1",
            )

            assert len(result) == 1
            assert "langchain_tool" in mock_tc_instance.metadata
            assert mock_tc_instance.metadata["langchain_tool"] is matching_langchain_tool
            assert "allowed_kds_set" in mock_tc_instance.metadata


class TestBuildSecurityHeaders:
    """Tests for _build_security_headers and related functions."""

    def test_build_security_headers_apikey(self):
        """Two apiKey-header schemes."""
        agent = {
            "security_schemes": {
                "scheme_a": {"apiKeySecurityScheme": {"name": "X-Custom-Id", "location": "header"}},
                "scheme_b": {"apiKeySecurityScheme": {"name": "X-Custom-Key", "location": "header"}},
            },
            "security_requirements": [{"schemes": {"scheme_a": {}, "scheme_b": {}}}],
            "security_credentials": {"scheme_a": "id_value", "scheme_b": "key_value"},
        }
        assert _build_security_headers(agent) == {"X-Custom-Id": "id_value", "X-Custom-Key": "key_value"}

    def test_build_security_headers_http_bearer(self):
        """HTTP Bearer JWT."""
        agent = {
            "security_schemes": {"jwt": {"httpAuthSecurityScheme": {"scheme": "bearer", "bearerFormat": "JWT"}}},
            "security_requirements": [{"schemes": {"jwt": {}}}],
            "security_credentials": {"jwt": "token123"},
        }
        assert _build_security_headers(agent) == {"Authorization": "Bearer token123"}

    def test_build_security_headers_no_credentials(self):
        """No credentials -> empty."""
        agent = {
            "security_schemes": {"k": {"apiKeySecurityScheme": {"name": "X-Key", "location": "header"}}},
            "security_requirements": [{"schemes": {"k": {}}}],
            "security_credentials": {},
        }
        assert _build_security_headers(agent) == {}

    def test_build_security_headers_mixed(self):
        """Mixed apiKey + httpAuth."""
        agent = {
            "security_schemes": {
                "k": {"apiKeySecurityScheme": {"name": "X-Custom", "location": "header"}},
                "j": {"httpAuthSecurityScheme": {"scheme": "bearer"}},
            },
            "security_requirements": [{"schemes": {"k": {}, "j": {}}}],
            "security_credentials": {"k": "key-val", "j": "jwt-val"},
        }
        assert _build_security_headers(agent) == {"X-Custom": "key-val", "Authorization": "bearer jwt-val"}

    def test_resolve_scheme_field_wrapper(self):
        scheme = {"apiKeySecurityScheme": {"name": "X-Key", "location": "header"}}
        assert _resolve_scheme_field(scheme, "apiKeySecurityScheme") == {"name": "X-Key", "location": "header"}

    def test_resolve_scheme_field_flat_apikey(self):
        scheme = {"name": "X-Key", "location": "header"}
        assert _resolve_scheme_field(scheme, "apiKeySecurityScheme") == scheme

    def test_resolve_scheme_field_flat_http(self):
        scheme = {"scheme": "bearer", "bearerFormat": "JWT"}
        assert _resolve_scheme_field(scheme, "httpAuthSecurityScheme") == scheme

    def test_resolve_scheme_field_none(self):
        assert _resolve_scheme_field({}, "apiKeySecurityScheme") is None
        assert _resolve_scheme_field({"foo": "bar"}, "httpAuthSecurityScheme") is None

    def test_build_auth_header_apikey(self):
        scheme = {"apiKeySecurityScheme": {"name": "X-Custom", "location": "header"}}
        assert _build_auth_header_for_scheme(scheme, "secret") == ("X-Custom", "secret")

    def test_build_auth_header_http_bearer(self):
        scheme = {"httpAuthSecurityScheme": {"scheme": "bearer"}}
        assert _build_auth_header_for_scheme(scheme, "tok") == ("Authorization", "bearer tok")

    def test_build_auth_header_http_jwt(self):
        scheme = {"httpAuthSecurityScheme": {"scheme": "bearer", "bearerFormat": "JWT"}}
        assert _build_auth_header_for_scheme(scheme, "tok") == ("Authorization", "Bearer tok")

    def test_build_auth_header_apikey_query(self):
        scheme = {"apiKeySecurityScheme": {"name": "key", "location": "query"}}
        assert _build_auth_header_for_scheme(scheme, "val") is None

    def test_build_auth_header_no_match(self):
        assert _build_auth_header_for_scheme({"foo": "bar"}, "val") is None

    def test_build_external_agent_config_with_security(self):
        """_build_external_agent_config passes custom_headers from security."""
        agent = {
            "external_agent_id": "ext_sec",
            "name": "Secured Agent",
            "security_schemes": {"k": {"apiKeySecurityScheme": {"name": "X-Token", "location": "header"}}},
            "security_requirements": [{"schemes": {"k": {}}}],
            "security_credentials": {"k": "secret-token"},
        }
        with patch('infrastructure.a2a_execution.ExternalA2AAgentConfig') as MockConfig:
            _build_external_agent_config(agent, "http://test/a2a")
            call_kwargs = MockConfig.call_args[1]
            assert call_kwargs["custom_headers"] == {"X-Token": "secret-token"}

    def test_resolve_scheme_field_empty_scheme_string(self):
        """scheme['scheme'] is empty string -> None."""
        from management.services.agent.preparation.resources import _resolve_scheme_field
        scheme = {"scheme": ""}
        assert _resolve_scheme_field(scheme, "httpAuthSecurityScheme") is None

    def test_build_auth_header_empty_auth_scheme(self):
        """httpAuth with empty scheme -> None."""
        from management.services.agent.preparation.resources import _build_auth_header_for_scheme
        scheme = {"httpAuthSecurityScheme": {"scheme": ""}}
        assert _build_auth_header_for_scheme(scheme, "cred") is None

    def test_collect_auth_headers_non_dict_req(self):
        """Requirement is not a dict -> skipped."""
        from management.services.agent.preparation.resources import _build_security_headers
        agent = {
            "security_schemes": {"k": {"apiKeySecurityScheme": {"name": "X", "location": "header"}}},
            "security_requirements": ["not_a_dict"],
            "security_credentials": {"k": "v"},
        }
        assert _build_security_headers(agent) == {}

    def test_build_security_headers_missing_credential(self):
        """scheme_id in requirements but not in credentials -> skipped."""
        from management.services.agent.preparation.resources import _build_security_headers
        agent = {
            "security_schemes": {"k": {"apiKeySecurityScheme": {"name": "X", "location": "header"}}},
            "security_requirements": [{"schemes": {"k": {}, "missing": {}}}],
            "security_credentials": {"k": "v"},
        }
        headers = _build_security_headers(agent)
        assert headers == {"X": "v"}

    def test_build_security_headers_scheme_builds_none(self):
        """Credential present but header build returns None (e.g. query location) -> skipped."""
        from management.services.agent.preparation.resources import _build_security_headers
        agent = {
            "security_schemes": {"k": {"apiKeySecurityScheme": {"name": "key", "location": "query"}}},
            "security_requirements": [{"schemes": {"k": {}}}],
            "security_credentials": {"k": "v"},
        }
        assert _build_security_headers(agent) == {}

    def test_select_agent_model_id_prefers_first_available_model(self):
        """Runtime model selection skips unavailable configured models."""
        from management.services.agent.preparation.compiler import _select_agent_model_id
        records = {
            7: {"connect_status": "unavailable"},
            8: {"connect_status": "available"},
        }
        with patch(
            'management.services.agent.preparation.compiler.get_model_by_model_id',
            side_effect=lambda model_id, **kwargs: records[model_id],
        ), patch(
            'management.services.agent.preparation.compiler.is_model_available',
            side_effect=lambda record: bool(record) and record.get("connect_status") == "available",
        ):
            assert _select_agent_model_id([7, 8], None, "tenant") == 8
            assert _select_agent_model_id([7, 8], 9, "tenant") == 9


def test_saved_outlet_window_and_request_default_control_capacity_without_agent_override():
    """SCB-03: capacity comes exclusively from the saved model outlet."""
    model = {"model_id": 42, "model_name": "model", "model_factory": "custom",
             "profile_schema_version": 1, "context_window_tokens": 200000,
             "max_input_tokens": 180000, "max_output_tokens": 32000,
             "default_max_output_tokens": 2048}
    snapshot = MockModelCapacitySnapshot(context_window_tokens=200000, provider_input_limit_tokens=200000)
    with patch("infrastructure.agent_run_budget.resolve_capacity", return_value=snapshot) as resolver:
        budget, monitoring, actual = _resolve_input_budget(model)
    assert actual is snapshot and budget == 200000
    assert resolver.call_args.kwargs["operator_overrides"] == {
        "context_window_tokens": 200000, "max_output_tokens": 32000}
    assert model["context_window_tokens"] == 200000
    assert monitoring["context_window_tokens"] == 200000


class TestDeepSeekRuntimeLanguage:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("language", ["zh", "en"])
    async def test_runtime_language_overrides_instance_language(self, language):
        from management.services.agent.preparation import tools as module

        records = [{"tool_id": 7, "name": "deepseek_search", "class_name": "DeepSeekSearchTool",
                    "source": "local", "output_type": "string", "inputs": "{}"}]
        params = {"language": "zh", "deepseek_api_key": "synthetic", "only_high_quality": True,
                  "localization": "::1", "max_content_chars": 200}
        with patch.object(module, "discover_langchain_tools", new_callable=AsyncMock, return_value=[]), patch.object(
            module, "_resolve_runtime_tool_records", return_value=records
        ), patch.object(module, "search_agent_info_by_agent_id", return_value={"name": "Agent"}), patch.object(
            module, "_merge_tool_params", return_value=dict(params)
        ), patch.object(module, "ToolConfig") as config:
            await module.create_tool_config_list(1, "tenant", "user", language=language)
            actual = config.call_args.kwargs["params"]
            assert actual["language"] == language
            assert "localization" not in actual
            assert "max_content_chars" not in actual
            assert actual["only_high_quality"] is True
            assert params["language"] == "zh"


@pytest.fixture
def recursive_memory_compiler(monkeypatch):
    compiler = preparation_compiler
    real_create = compiler.create_agent_config
    monkeypatch.setattr(compiler, 'search_agent_info_by_agent_id', lambda **kw: {
        'name': str(kw['agent_id']), 'description': '', 'prompt': '', 'model_ids': [],
    })
    monkeypatch.setattr(compiler, 'query_sub_agent_relations', lambda **kw: (
        [{'selected_agent_id': 2, 'selected_agent_version_no': 0}] if kw['main_agent_id'] == 1 else []
    ))
    monkeypatch.setattr(compiler, 'resolve_sub_agent_version_no', lambda **kw: 0)
    monkeypatch.setattr(compiler, '_get_external_a2a_agents', lambda *_: [])
    monkeypatch.setattr(compiler, 'create_tool_config_list', AsyncMock(return_value=[]))
    monkeypatch.setattr(compiler, '_get_skills_for_template', lambda *_, **kw: [])
    monkeypatch.setattr(compiler, '_get_skill_script_tools', lambda *_, **kw: [])
    monkeypatch.setattr(compiler, '_select_agent_model_id', lambda *_: None)
    monkeypatch.setattr(compiler, '_resolve_context_budget', lambda **kw: None)
    monkeypatch.setattr(compiler, '_resolve_input_budget', lambda *_: (2000, None, None))
    monkeypatch.setattr(compiler, '_build_effective_knowledge_base_summary', lambda *_, **kw: ([], []))
    monkeypatch.setattr(compiler, 'build_context_inputs', lambda **kw: [])
    monkeypatch.setattr(compiler, 'build_agent_context_policy', Mock())
    monkeypatch.setattr(compiler, 'resolve_policy', Mock())
    monkeypatch.setattr(compiler, 'build_context_manager_config', Mock())
    monkeypatch.setattr(compiler, 'AgentConfig', lambda **kw: types.SimpleNamespace(**kw))
    monkeypatch.setattr(compiler, '_build_runtime_store_tool', lambda *_, **kw: types.SimpleNamespace(name='store_memory'))
    async def policy(_label, callback, *args, **kw):
        return callback(*args)
    monkeypatch.setattr(compiler, 'optional_memory_io', policy)
    return compiler, real_create


@pytest.mark.asyncio
@pytest.mark.parametrize('mounted', [False, True])
@pytest.mark.parametrize('disabled,call_enabled', [([1], True), ([2], True), ([], False), ([1, 2], True), (None, True)])
async def test_recursive_agent_memory_switch_is_local(recursive_memory_compiler, monkeypatch, disabled, call_enabled, mounted):
    compiler, create = recursive_memory_compiler
    personal_enabled = disabled is not None
    disabled = disabled or []
    context = Mock(user_config=Mock(memory_switch=personal_enabled, external_provider_top_k=5,
                                   disable_agent_ids=[str(x) for x in disabled], disable_user_agent_ids=[]))
    monkeypatch.setattr(compiler, 'build_memory_context', lambda *_: context)
    prepare = AsyncMock(return_value=([], 'No relevant memories found.'))
    monkeypatch.setattr(compiler, '_prepare_runtime_memory', prepare)
    kwargs = {}
    if mounted:
        monkeypatch.setattr(compiler, 'query_sub_agent_relations', lambda **kw: [])
        kwargs['runtime_sub_agent_mounts'] = [{'agent_id': 2, 'version_no': 0}]
    root = await create(1, 't', 'u', 'en', 'query', allow_memory_search=call_enabled, **kwargs)
    for agent_id, agent in zip([1, 2], [root, *root.worker_agents]):
        enabled = call_enabled and personal_enabled and agent_id not in disabled
        assert any(t.name == 'store_memory' for t in agent.tools) is enabled
    assert {int(c.kwargs['agent_id']) for c in prepare.await_args_list} == (
        {1, 2} - set(disabled) if call_enabled and personal_enabled else set()
    )


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', [None, 'error', 'cancel'])
async def test_parent_memory_starts_before_child_and_is_cleaned_up(recursive_memory_compiler, monkeypatch, failure):
    compiler, create = recursive_memory_compiler
    root_started, root_finished = asyncio.Event(), asyncio.Event()
    context = Mock(user_config=Mock(memory_switch=True, external_provider_top_k=5,
                                   disable_agent_ids=[], disable_user_agent_ids=[]))
    monkeypatch.setattr(compiler, 'build_memory_context', lambda *_: context)
    async def prepare(**kw):
        if kw['agent_id'] == '1':
            root_started.set()
            try:
                if failure:
                    await asyncio.Future()
                return [{'memory': 'healthy parent fact', 'memory_level': 'user'}], None
            finally:
                root_finished.set()
        await asyncio.wait_for(root_started.wait(), .15)
        if failure == 'error':
            raise ValueError('child compile failed')
        if failure == 'cancel':
            raise asyncio.CancelledError()
        return [], None
    monkeypatch.setattr(compiler, '_prepare_runtime_memory', prepare)
    contexts = Mock(return_value=[])
    monkeypatch.setattr(compiler, 'build_context_inputs', contexts)
    if failure:
        with pytest.raises(ValueError if failure == 'error' else asyncio.CancelledError):
            await create(1, 't', 'u', 'en', 'query')
        assert root_finished.is_set()
    else:
        await create(1, 't', 'u', 'en', 'query')
        assert contexts.call_args.kwargs['long_term_memory_items'][0]['memory'] == 'healthy parent fact'


@pytest.fixture(autouse=True)
def default_tenant_memory_policy(monkeypatch):
    monkeypatch.setattr(preparation_compiler, "tenant_memory_enabled", lambda _tenant_id: True)
