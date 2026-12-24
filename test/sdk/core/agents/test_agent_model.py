# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for sdk.nexent.core.agents.contracts.config module.

This module tests all Pydantic models and related constants:
- Protocol constants (PROTOCOL_JSONRPC, PROTOCOL_HTTP_JSON, PROTOCOL_GRPC)
- ModelConfig
- ToolConfig
- AgentConfig
- AgentHistory
- AgentRunInfo
- MemoryContext
- MemoryUserConfig
- ExternalA2AAgentConfig
"""
import os
import sys
import types
import importlib.util
from pathlib import Path
from threading import Event
from types import ModuleType
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel

TEST_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = TEST_ROOT.parent

for _path in (str(PROJECT_ROOT), str(TEST_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)


# ---------------------------------------------------------------------------
# Prepare mocks for external dependencies
# ---------------------------------------------------------------------------

def _create_mock_smolagents():
    """Create mock smolagents module with all required submodules."""
    mock_smolagents = ModuleType("smolagents")
    mock_smolagents.__dict__.update({})
    mock_smolagents.__path__ = []

    mock_smolagents.ActionStep = MagicMock()
    mock_smolagents.TaskStep = MagicMock()
    mock_smolagents.Timing = MagicMock()
    mock_smolagents.AgentText = MagicMock()
    mock_smolagents.handle_agent_output_types = MagicMock()

    agents_mod = ModuleType("smolagents.agents")
    for _name in ["CodeAgent", "populate_template", "handle_agent_output_types", "AgentError", "ActionOutput", "RunResult"]:
        setattr(agents_mod, _name, MagicMock(name=f"smolagents.agents.{_name}"))
    setattr(mock_smolagents, "agents", agents_mod)

    local_python_mod = ModuleType("smolagents.local_python_executor")
    setattr(mock_smolagents, "local_python_executor", local_python_mod)

    memory_mod = ModuleType("smolagents.memory")
    for _name in ["ActionStep", "ToolCall", "TaskStep", "SystemPromptStep", "PlanningStep", "FinalAnswerStep"]:
        setattr(memory_mod, _name, MagicMock(name=f"smolagents.memory.{_name}"))
    setattr(mock_smolagents, "memory", memory_mod)

    models_mod = ModuleType("smolagents.models")
    setattr(models_mod, "ChatMessage", MagicMock(name="ChatMessage"))
    setattr(models_mod, "MessageRole", MagicMock(name="MessageRole"))
    setattr(models_mod, "CODEAGENT_RESPONSE_FORMAT", MagicMock(name="CODEAGENT_RESPONSE_FORMAT"))
    setattr(models_mod, "OpenAIServerModel", MagicMock(name="OpenAIServerModel"))
    setattr(mock_smolagents, "models", models_mod)

    monitoring_mod = ModuleType("smolagents.monitoring")
    setattr(monitoring_mod, "LogLevel", MagicMock(name="LogLevel"))
    setattr(monitoring_mod, "Timing", MagicMock(name="Timing"))
    setattr(monitoring_mod, "YELLOW_HEX", MagicMock(name="YELLOW_HEX"))
    setattr(monitoring_mod, "TokenUsage", MagicMock(name="TokenUsage"))
    setattr(mock_smolagents, "monitoring", monitoring_mod)

    utils_mod = ModuleType("smolagents.utils")
    for _name in ["AgentExecutionError", "AgentGenerationError", "AgentParsingError",
                  "AgentMaxStepsError", "truncate_content", "extract_code_from_text"]:
        setattr(utils_mod, _name, MagicMock(name=f"smolagents.utils.{_name}"))
    setattr(mock_smolagents, "utils", utils_mod)

    tools_mod = ModuleType("smolagents.tools")
    mock_tool_class = MagicMock()
    mock_tool_class.from_langchain = MagicMock()
    setattr(tools_mod, "Tool", mock_tool_class)
    setattr(mock_smolagents, "tools", tools_mod)

    return mock_smolagents


def _create_mock_modules():
    """Create all required module mocks."""
    mock_smolagents = _create_mock_smolagents()

    mock_rich_console = ModuleType("rich.console")
    mock_rich_text = ModuleType("rich.text")
    mock_rich = ModuleType("rich")
    setattr(mock_rich, "Group", MagicMock(side_effect=lambda *args: args))
    setattr(mock_rich_text, "Text", MagicMock())
    setattr(mock_rich, "console", mock_rich_console)
    setattr(mock_rich, "text", mock_rich_text)
    setattr(mock_rich_console, "Group", MagicMock(side_effect=lambda *args: args))

    mock_jinja2 = ModuleType("jinja2")
    setattr(mock_jinja2, "Template", MagicMock())
    setattr(mock_jinja2, "StrictUndefined", MagicMock())

    mock_langchain_core = ModuleType("langchain_core")
    mock_langchain_core.tools = ModuleType("langchain_core.tools")
    setattr(mock_langchain_core.tools, "BaseTool", MagicMock())

    mock_exa_py = ModuleType("exa_py")
    setattr(mock_exa_py, "Exa", MagicMock())

    mock_openai = ModuleType("openai")
    mock_openai.types = ModuleType("openai.types")
    mock_openai.types.chat = ModuleType("openai.types.chat")
    setattr(mock_openai.types.chat, "chat_completion_message", MagicMock())
    setattr(mock_openai.types.chat, "chat_completion_message_param", MagicMock())

    class ProcessType:
        STEP_COUNT = "STEP_COUNT"
        PARSE = "PARSE"
        EXECUTION_LOGS = "EXECUTION_LOGS"
        AGENT_NEW_RUN = "AGENT_NEW_RUN"
        AGENT_FINISH = "AGENT_FINISH"
        FINAL_ANSWER = "FINAL_ANSWER"
        ERROR = "ERROR"
        OTHER = "OTHER"
        SEARCH_CONTENT = "SEARCH_CONTENT"
        TOKEN_COUNT = "TOKEN_COUNT"
        PICTURE_WEB = "PICTURE_WEB"
        CARD = "CARD"
        TOOL = "TOOL"
        MEMORY_SEARCH = "MEMORY_SEARCH"
        MODEL_OUTPUT_DEEP_THINKING = "MODEL_OUTPUT_DEEP_THINKING"
        MODEL_OUTPUT_THINKING = "MODEL_OUTPUT_THINKING"
        MODEL_OUTPUT_CODE = "MODEL_OUTPUT_CODE"

    class MessageObserver:
        def __init__(self):
            self.messages = []
            self.add_message = MagicMock()

        def add_message(self, agent_name=None, process_type=None, content=None):
            self.messages.append({
                "agent_name": agent_name,
                "process_type": process_type,
                "content": content
            })

    mock_observer = ModuleType("sdk.nexent.core.utils.observer")
    setattr(mock_observer, "MessageObserver", MessageObserver)
    setattr(mock_observer, "ProcessType", ProcessType)

    mock_tools_common_message_module = ModuleType("nexent.core.utils.tools_common_message")

    mock_botocore_module = ModuleType("botocore")
    mock_botocore_exceptions = ModuleType("botocore.exceptions")
    mock_botocore_exceptions.ClientError = MagicMock()
    mock_botocore_module.exceptions = mock_botocore_exceptions
    mock_botocore_client = ModuleType("botocore.client")
    mock_botocore_client.Config = MagicMock()
    mock_botocore_args = ModuleType("botocore.args")
    mock_botocore_args.ClientArgsCreator = MagicMock()
    mock_botocore_regions = ModuleType("botocore.regions")
    mock_botocore_regions.EndpointResolverBuiltins = MagicMock()
    mock_botocore_crt = ModuleType("botocore.crt")
    mock_botocore_crt.CRT_SUPPORTED_AUTH_TYPES = []

    # Mock A2AAgentInfo
    mock_a2a_agent_proxy = ModuleType("sdk.nexent.core.agents.resources.a2a")
    mock_a2a_agent_proxy_class = MagicMock()
    setattr(mock_a2a_agent_proxy, "A2AAgentInfo", mock_a2a_agent_proxy_class)

    return {
        "smolagents": mock_smolagents,
        "smolagents.agents": mock_smolagents.agents,
        "smolagents.memory": mock_smolagents.memory,
        "smolagents.models": mock_smolagents.models,
        "smolagents.monitoring": mock_smolagents.monitoring,
        "smolagents.utils": mock_smolagents.utils,
        "smolagents.local_python_executor": mock_smolagents.local_python_executor,
        "smolagents.tools": mock_smolagents.tools,
        "rich.console": mock_rich_console,
        "rich.text": mock_rich_text,
        "rich": mock_rich,
        "jinja2": mock_jinja2,
        "langchain_core": mock_langchain_core,
        "langchain_core.tools": mock_langchain_core.tools,
        "exa_py": mock_exa_py,
        "openai": mock_openai,
        "openai.types": mock_openai.types,
        "openai.types.chat": mock_openai.types.chat,
        "sdk.nexent.core.utils.observer": mock_observer,
        "sdk.nexent.core.utils.observer.MessageObserver": MessageObserver,
        "sdk.nexent.core.utils.observer.ProcessType": ProcessType,
        "nexent.core.utils.observer": mock_observer,
        "nexent.core.utils.tools_common_message": mock_tools_common_message_module,
        "botocore": mock_botocore_module,
        "botocore.client": mock_botocore_client,
        "botocore.exceptions": mock_botocore_exceptions,
        "botocore.args": mock_botocore_args,
        "botocore.regions": mock_botocore_regions,
        "botocore.crt": mock_botocore_crt,
        "sdk.nexent.core.agents.resources.a2a": mock_a2a_agent_proxy,
        "paramiko": MagicMock(),
        "boto3": MagicMock(),
        "tiktoken": MagicMock(),
        "aiohttp": MagicMock(),
        "tavily": MagicMock(),
        "linkup": MagicMock(),
    }


# Create mock modules
_module_mocks = _create_mock_modules()

# Register mocks in sys.modules
_original_modules = {}
for name, module in _module_mocks.items():
    if name in sys.modules:
        _original_modules[name] = sys.modules[name]
    sys.modules[name] = module


# ---------------------------------------------------------------------------
# Load agent_model module directly
# ---------------------------------------------------------------------------

def _load_agent_model_module():
    """Load canonical configuration and run contracts for shared assertions."""
    from importlib import import_module

    sdk = Path(__file__).resolve().parents[4] / "sdk"
    for name in ("nexent", "nexent.core", "nexent.core.agents", "nexent.core.agents.contracts", "nexent.core.models"):
        if name not in sys.modules:
            package = ModuleType(name)
            package.__path__ = [str(sdk / name.replace(".", "/"))]
            sys.modules[name] = package
    sys.modules["nexent.core.agents.resources.a2a"] = _module_mocks["sdk.nexent.core.agents.resources.a2a"]
    configuration = import_module("nexent.core.agents.contracts.config")
    running = import_module("nexent.core.agents.contracts.run")
    exports = {name: value for name, value in vars(configuration).items() if not name.startswith("_")}
    exports.update(AgentHistory=running.AgentHistory, AgentRunInfo=running.AgentRunInfo)
    return types.SimpleNamespace(**exports)


agent_model_module = _load_agent_model_module()

# Import ProcessType and MessageObserver for tests
ProcessType = _module_mocks["sdk.nexent.core.utils.observer"].ProcessType
MessageObserver = _module_mocks["sdk.nexent.core.utils.observer"].MessageObserver


# ----------------------------------------------------------------------------
# Tests for Protocol Constants
# ----------------------------------------------------------------------------

class TestProtocolConstants:
    """Tests for protocol type constants."""

    def test_protocol_jsonrpc_value(self):
        """Test PROTOCOL_JSONRPC constant has correct value."""
        assert agent_model_module.PROTOCOL_JSONRPC == "JSONRPC"

    def test_protocol_http_json_value(self):
        """Test PROTOCOL_HTTP_JSON constant has correct value."""
        assert agent_model_module.PROTOCOL_HTTP_JSON == "HTTP+JSON"

    def test_protocol_grpc_value(self):
        """Test PROTOCOL_GRPC constant has correct value."""
        assert agent_model_module.PROTOCOL_GRPC == "GRPC"

    def test_protocol_constants_are_strings(self):
        """Test all protocol constants are string type."""
        assert isinstance(agent_model_module.PROTOCOL_JSONRPC, str)
        assert isinstance(agent_model_module.PROTOCOL_HTTP_JSON, str)
        assert isinstance(agent_model_module.PROTOCOL_GRPC, str)


# ----------------------------------------------------------------------------
# Tests for ModelConfig
# ----------------------------------------------------------------------------

class TestModelConfig:
    """Tests for ModelConfig Pydantic model."""

    def test_model_config_missing_required_fields(self):
        """Test ModelConfig raises error when required fields are missing."""
        with pytest.raises(Exception):  # Pydantic ValidationError
            agent_model_module.ModelConfig()

        with pytest.raises(Exception):  # Pydantic ValidationError
            agent_model_module.ModelConfig(cite_name="test")


# ----------------------------------------------------------------------------
# Tests for ToolConfig
# ----------------------------------------------------------------------------

class TestToolConfig:
    """Tests for ToolConfig Pydantic model."""

    def test_tool_config_creation_with_all_fields(self):
        """Test ToolConfig creation with all fields."""
        config = agent_model_module.ToolConfig(
            class_name="TavilySearchTool",
            name="web_search",
            description="Search the web",
            inputs='{"query": "str"}',
            output_type="string",
            params={"api_key": "test-key"},
            source="local",
            usage="mcp-server-1",
            metadata={"key": "value"}
        )
        assert config.class_name == "TavilySearchTool"
        assert config.name == "web_search"
        assert config.description == "Search the web"
        assert config.inputs == '{"query": "str"}'
        assert config.output_type == "string"
        assert config.params == {"api_key": "test-key"}
        assert config.source == "local"
        assert config.usage == "mcp-server-1"
        assert config.metadata == {"key": "value"}

    def test_tool_config_with_minimal_fields(self):
        """Test ToolConfig creation with minimal fields."""
        config = agent_model_module.ToolConfig(
            class_name="SomeTool",
            name=None,
            description=None,
            inputs=None,
            output_type=None,
            params={},
            source="local"
        )
        assert config.class_name == "SomeTool"
        assert config.name is None
        assert config.description is None
        assert config.inputs is None
        assert config.output_type is None
        assert config.params == {}
        assert config.source == "local"
        assert config.usage is None
        assert config.metadata is None

    def test_tool_config_defaults(self):
        """Test ToolConfig has correct default values."""
        config = agent_model_module.ToolConfig(
            class_name="TestTool",
            name=None,
            description=None,
            inputs=None,
            output_type=None,
            params={"key": "value"},
            source="local"
        )
        assert config.name is None
        assert config.description is None
        assert config.inputs is None
        assert config.output_type is None
        assert config.usage is None
        assert config.metadata is None

    def test_tool_config_params_as_dict(self):
        """Test ToolConfig params field accepts dictionary."""
        params = {
            "api_key": "secret",
            "top_k": 5,
            "enabled": True
        }
        config = agent_model_module.ToolConfig(
            class_name="TestTool",
            name=None,
            description=None,
            inputs=None,
            output_type=None,
            params=params,
            source="local"
        )
        assert config.params == params

    def test_tool_config_metadata_as_dict(self):
        """Test ToolConfig metadata field accepts dictionary."""
        metadata = {
            "index_names": ["index1", "index2"],
            "embedding_model": {"name": "text-embedding-ada-002"}
        }
        config = agent_model_module.ToolConfig(
            class_name="KnowledgeBaseTool",
            name=None,
            description=None,
            inputs=None,
            output_type=None,
            params={},
            source="local",
            metadata=metadata
        )
        assert config.metadata == metadata


# ----------------------------------------------------------------------------
# Tests for AgentHistory
# ----------------------------------------------------------------------------

class TestAgentHistory:
    """Tests for AgentHistory Pydantic model."""

    def test_agent_history_creation(self):
        """Test AgentHistory creation with required fields."""
        history = agent_model_module.AgentHistory(
            role="user",
            content="Hello, how are you?"
        )
        assert history.role == "user"
        assert history.content == "Hello, how are you?"

    def test_agent_history_assistant_role(self):
        """Test AgentHistory with assistant role."""
        history = agent_model_module.AgentHistory(
            role="assistant",
            content="I'm doing well, thank you!"
        )
        assert history.role == "assistant"
        assert history.content == "I'm doing well, thank you!"

    def test_agent_history_multiline_content(self):
        """Test AgentHistory with multiline content."""
        content = """This is a multi-line response.
It has multiple lines.
And more content here."""
        history = agent_model_module.AgentHistory(role="assistant", content=content)
        assert history.content == content

    def test_agent_history_serialization(self):
        """Test AgentHistory can be serialized to dict."""
        history = agent_model_module.AgentHistory(role="user", content="Test message")
        data = history.model_dump()
        assert data["role"] == "user"
        assert data["content"] == "Test message"


# ----------------------------------------------------------------------------
# Tests for MemoryUserConfig
# ----------------------------------------------------------------------------

class TestMemoryUserConfig:
    """Tests for MemoryUserConfig Pydantic model."""

    def test_memory_user_config_creation(self):
        """Test MemoryUserConfig creation with all fields."""
        config = agent_model_module.MemoryUserConfig(
            memory_switch=True,
            agent_share_option="team",
            disable_agent_ids=["agent-1", "agent-2"],
            disable_user_agent_ids=["user-agent-1"]
        )
        assert config.memory_switch is True
        assert config.agent_share_option == "team"
        assert config.disable_agent_ids == ["agent-1", "agent-2"]
        assert config.disable_user_agent_ids == ["user-agent-1"]

    def test_memory_user_config_defaults(self):
        """Test MemoryUserConfig default values."""
        config = agent_model_module.MemoryUserConfig(
            memory_switch=False,
            agent_share_option="private",
            disable_agent_ids=[],
            disable_user_agent_ids=[]
        )
        assert config.memory_switch is False
        assert config.agent_share_option == "private"
        assert config.disable_agent_ids == []
        assert config.disable_user_agent_ids == []

    def test_memory_user_config_str_method(self):
        """Test MemoryUserConfig __str__ method."""
        config = agent_model_module.MemoryUserConfig(
            memory_switch=True,
            agent_share_option="public",
            disable_agent_ids=[],
            disable_user_agent_ids=[]
        )
        str_repr = str(config)
        assert "memory_switch" in str_repr
        assert "agent_share_option" in str_repr


# ----------------------------------------------------------------------------
# Tests for MemoryContext
# ----------------------------------------------------------------------------

class TestMemoryContext:
    """Tests for MemoryContext Pydantic model."""

    def test_memory_context_creation(self):
        """Test MemoryContext creation with all fields."""
        user_config = agent_model_module.MemoryUserConfig(
            memory_switch=True,
            agent_share_option="team",
            disable_agent_ids=[],
            disable_user_agent_ids=[]
        )
        context = agent_model_module.MemoryContext(
            user_config=user_config,
            tenant_id="tenant-123",
            user_id="user-456",
            agent_id="agent-789"
        )
        assert context.tenant_id == "tenant-123"
        assert context.user_id == "user-456"
        assert context.agent_id == "agent-789"
        assert context.user_config == user_config

    def test_memory_context_str_method(self):
        """Test MemoryContext __str__ method returns JSON string."""
        user_config = agent_model_module.MemoryUserConfig(
            memory_switch=False,
            agent_share_option="private",
            disable_agent_ids=[],
            disable_user_agent_ids=[]
        )
        context = agent_model_module.MemoryContext(
            user_config=user_config,
            memory_config={},
            tenant_id="tenant-1",
            user_id="user-1",
            agent_id="agent-1"
        )
        str_repr = str(context)
        assert "tenant_id" in str_repr
        assert "agent_id" in str_repr


# ----------------------------------------------------------------------------
# Tests for AgentRunInfo
# ----------------------------------------------------------------------------

class TestAgentRunInfo:
    """Tests for AgentRunInfo Pydantic model."""

    def test_agent_run_info_does_not_own_context_manager(self):
        assert "context_manager" not in agent_model_module.AgentRunInfo.model_fields

class TestAgentRunInfoPlanning:
    """Tests for the v1.4 planing fields on AgentRunInfo."""

    @staticmethod
    def _make_run_info(**overrides):
        observer = MessageObserver()
        stop_event = Event()
        model_config = agent_model_module.ModelConfig(
            cite_name="gpt-4",
            model_name="gpt-4",
            url="https://api.openai.com/v1",
        )
        defaults = dict(
            query="q",
            model_config_list=[model_config],
            observer=observer,
            agent_config=agent_model_module.AgentConfig(
                name="test_agent",
                description="A test agent",
                tools=[],
                model_name="gpt-4",
            ),
            stop_event=stop_event,
        )
        defaults.update(overrides)
        return agent_model_module.AgentRunInfo(**defaults)

    def test_planning_fields_serialize_round_trip(self):
        """Both planning fields must survive model_dump / model_validate round trips."""
        run_info = self._make_run_info(enable_planning=True, redis_client="redis-conn")
        round_tripped = agent_model_module.AgentRunInfo.model_validate(run_info.model_dump())
        assert round_tripped.enable_planning is True
        # redis_client is typed as Any; the round-trip preserves it as-is.
        assert round_tripped.redis_client == "redis-conn"


# ----------------------------------------------------------------------------
# Tests for ExternalA2AAgentConfig
# ----------------------------------------------------------------------------

class TestExternalA2AAgentConfig:
    """Tests for ExternalA2AAgentConfig Pydantic model."""

    def test_external_a2a_agent_config_skills_without_examples(self):
        """Test ExternalA2AAgentConfig handles skills without examples."""
        config = agent_model_module.ExternalA2AAgentConfig(
            agent_id="no-examples-agent",
            name="No Examples Agent",
            description="",
            url="https://no-examples.com",
            raw_card={
                "skills": [
                    {"name": "Simple Skill", "description": "No examples here"}
                ]
            }
        )
        # Should not crash and should have capability names
        assert "Simple Skill" in config.description
        assert "调用示例" not in config.description

    def test_external_a2a_agent_config_to_a2a_agent_info(self):
        """Test ExternalA2AAgentConfig.to_a2a_agent_info converts correctly."""
        config = agent_model_module.ExternalA2AAgentConfig(
            agent_id="convert-agent",
            name="Convert Agent",
            description="A test agent",
            url="https://convert.com/a2a",
            api_key="converted-key",
            transport_type="http-polling",
            protocol_version="1.5",
            protocol_type=agent_model_module.PROTOCOL_HTTP_JSON,
            timeout=450.0,
            raw_card={"test": "data"},
            custom_headers={"X-Token": "secret"}
        )

        agent_info = config.to_a2a_agent_info()

        # Verify the mock was called with correct arguments
        mock_a2a_agent_proxy_class = _module_mocks["sdk.nexent.core.agents.resources.a2a"].A2AAgentInfo
        mock_a2a_agent_proxy_class.assert_called_once()
        call_kwargs = mock_a2a_agent_proxy_class.call_args[1]
        assert call_kwargs["agent_id"] == "convert-agent"
        assert call_kwargs["name"] == "Convert Agent"
        assert call_kwargs["url"] == "https://convert.com/a2a"
        assert call_kwargs["api_key"] == "converted-key"
        assert call_kwargs["transport_type"] == "http-polling"
        assert call_kwargs["protocol_version"] == "1.5"
        assert call_kwargs["protocol_type"] == agent_model_module.PROTOCOL_HTTP_JSON
        assert call_kwargs["timeout"] == 450.0
        assert call_kwargs["raw_card"] == {"test": "data"}
        assert call_kwargs.get("custom_headers") == {"X-Token": "secret"}

    def test_external_a2a_agent_config_with_existing_description_appends_skills(self):
        """Test ExternalA2AAgentConfig appends skills info to existing description."""
        original_desc = "This is an existing agent description."
        config = agent_model_module.ExternalA2AAgentConfig(
            agent_id="append-agent",
            name="Append Agent",
            description=original_desc,
            url="https://append.com",
            raw_card={
                "skills": [
                    {"name": "Web Search", "examples": ["search news"]}
                ]
            }
        )
        # Original description should be preserved and skills appended
        assert original_desc in config.description
        assert "Web Search" in config.description
        assert "调用示例" in config.description
        # Skills info should come after original description
        desc_parts = config.description.split("\n\n")
        assert len(desc_parts) == 2
        assert desc_parts[0] == original_desc

    def test_external_a2a_agent_config_build_skills_returns_empty_for_no_raw_card(self):
        """Test _build_skills_description returns empty string when raw_card is None."""
        config = agent_model_module.ExternalA2AAgentConfig(
            agent_id="no-card-agent",
            name="No Card",
            description="Test",
            url="https://test.com"
        )
        result = config._build_skills_description()
        assert result == ""

# ----------------------------------------------------------------------------
# Tests for AgentConfig
# ----------------------------------------------------------------------------



# ----------------------------------------------------------------------------
# Tests for model_rebuild
# ----------------------------------------------------------------------------

class TestModelRebuild:
    """Tests for Pydantic model_rebuild calls."""

    def test_agent_config_can_be_rebuilt(self):
        """Test AgentConfig.model_rebuild() works correctly."""
        # This should not raise any error
        agent_model_module.AgentConfig.model_rebuild()
        assert True

    def test_agent_run_info_can_be_rebuilt(self):
        """Test AgentRunInfo.model_rebuild() works correctly."""
        # This should not raise any error
        agent_model_module.AgentRunInfo.model_rebuild()
        assert True


if __name__ == "__main__":
    pytest.main([__file__])
