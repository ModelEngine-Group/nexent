# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from test.common.contract_stubs import install_business_contract_stubs
from pathlib import Path
import sys
import types
from unittest.mock import patch

import pytest

# Mock storage client factory and MinIO config before any imports that would initialize MinIO
from unittest.mock import MagicMock
storage_client_mock = MagicMock()
minio_client_mock = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config', return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate', lambda self: None).start()
# Note: infrastructure.object_storage.client.MinioClient patch is handled later with full module stubs
# Skipping the direct patch here since we stub the entire backend.database module

# Mock boto3 before any imports
boto3_mock = types.SimpleNamespace()
sys.modules['boto3'] = boto3_mock

def _stub_nexent_openai_model():
    # Provide a simple OpenAIModel stub for import-time safety
    mod = types.ModuleType("nexent.core.models")
    class Stub:
        def __init__(self, *a, **k):
            self.generated = None
        def generate(self, messages):
            # record messages for assertion and return object with content
            self.generated = messages
            return types.SimpleNamespace(content="The Title")
    mod.OpenAIModel = Stub
    mod.OpenAILongContextModel = Stub
    mod.__path__ = [str(Path(__file__).resolve().parents[3] / "sdk/nexent/core/models")]
    sys.modules["nexent.core.models"] = mod

_stub_nexent_openai_model()

# Exercise the real Jinja renderer used by SDK prompt assembly.
import jinja2

# Stub nexent.core.agents.contracts.config to satisfy imports in contracts.agent.requests and agent_run_manager
agent_model_mod = types.ModuleType("nexent.core.agents.contracts.config")
agent_model_mod.ToolConfig = object
agent_model_mod.AgentRunInfo = object
sys.modules["nexent.core.agents"] = types.ModuleType("nexent.core.agents")
sys.modules["nexent.core.agents"].__path__ = [str(Path(__file__).resolve().parents[3] / "sdk/nexent/core/agents")]
sys.modules["nexent.core.agents.contracts.config"] = agent_model_mod

# Stub nexent.core.agents.context for agent_run_manager import
agent_context_mod = types.ModuleType("nexent.core.agents.context")
agent_context_mod.ContextManager = object
agent_context_mod.ContextManagerConfig = object
sys.modules["nexent.core.agents.context"] = agent_context_mod

# Stub management.services.agent.lifecycle to avoid importing the real module
agent_run_manager_mod = types.ModuleType("management.services.agent.lifecycle")
mock_agent_run_manager = MagicMock()
agent_run_manager_mod.agent_run_manager = mock_agent_run_manager
agent_run_manager_mod.AgentRunManager = object
sys.modules["management.services.agent.lifecycle"] = agent_run_manager_mod
# Stub nexent.core.utils.observer ProcessType and MessageObserver used by conversation service
observer_mod = types.ModuleType("nexent.core.utils.observer")
observer_mod.MessageObserver = lambda *a, **k: types.SimpleNamespace(add_model_new_token=lambda t: None, add_model_reasoning_content=lambda r: None, flush_remaining_tokens=lambda: None)
observer_mod.ProcessType = types.SimpleNamespace(MODEL_OUTPUT_CODE=types.SimpleNamespace(value="model_output_code"), MODEL_OUTPUT_THINKING=types.SimpleNamespace(value="model_output_thinking"))
sys.modules["nexent.core.utils.observer"] = observer_mod

# Stub nexent.core.models.embedding_model to avoid import errors
embedding_mod = types.ModuleType("nexent.core.models.embedding_model")
embedding_mod.BaseEmbedding = object
embedding_mod.OpenAICompatibleEmbedding = object
embedding_mod.JinaEmbedding = object
sys.modules["nexent.core.models.embedding_model"] = embedding_mod
#
# Stub contracts.agent.requests to avoid pydantic/email-validator heavy imports during tests.
consts_model_mod = types.ModuleType("contracts.agent.requests")
class AgentRequest:
    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            # Convert history dicts to HistoryItem objects
            if k == "history" and isinstance(v, list):
                setattr(self, k, [item if isinstance(item, HistoryItem) else HistoryItem(**item) for item in v])
            else:
                setattr(self, k, v)
class ConversationResponse:
    def __init__(self, code=0, message="", data=None):
        self.code = code
        self.message = message
        self.data = data
class MessageUnit:
    def __init__(self, type="", content=""):
        self.type = type
        self.content = content
class MessageRequest:
    def __init__(self, conversation_id=None, message_idx=None, role=None, message=None, minio_files=None):
        self.conversation_id = conversation_id
        self.message_idx = message_idx
        self.role = role
        self.message = message
        self.minio_files = minio_files
    def model_dump(self):
        return {
            "conversation_id": self.conversation_id,
            "message_idx": self.message_idx,
            "role": self.role,
            "message": [m.__dict__ if hasattr(m, "__dict__") else m for m in (self.message or [])],
            "minio_files": self.minio_files,
        }

consts_model_mod.AgentRequest = AgentRequest
consts_model_mod.ConversationResponse = ConversationResponse
consts_model_mod.MessageUnit = MessageUnit
consts_model_mod.MessageRequest = MessageRequest


def filter_extra_params(model_type, extra_params):
    """Minimal stub mirroring contracts.model.requests.filter_extra_params for import-chain compat."""
    if not extra_params:
        return extra_params
    return dict(extra_params)


consts_model_mod.filter_extra_params = filter_extra_params
install_business_contract_stubs(consts_model_mod)
# Also ensure contracts.agent.requests resolves to our stub for tests that import via contracts.agent.requests
install_business_contract_stubs(consts_model_mod)


class HistoryItem:
    """Stub for Pydantic HistoryItem model."""
    def __init__(self, role: str = "", content: str = "", minio_files: list = None, **kwargs):
        self.role = role
        self.content = content
        self.minio_files = minio_files or []


consts_model_mod.HistoryItem = HistoryItem

# Stub infrastructure.rdb.client to avoid import-time DB helpers
db_client_stub = types.ModuleType("infrastructure.rdb.client")
db_client_stub.as_dict = lambda obj: {}

# Minimal dummy db_client with clean_string_values and session_maker to satisfy imports.
db_client_stub.db_client = types.SimpleNamespace(
    clean_string_values=lambda d: d,
    session_maker=lambda: None
)

# Provide a simple context manager compatible get_db_session used with `with get_db_session() as session:`
class _DummySessionCM:
    def __enter__(self):
        # Return a minimal session-like object with methods used in tests (execute, scalars, commit/rollback/close)
        return types.SimpleNamespace(
            execute=lambda *a, **k: types.SimpleNamespace(rowcount=0),
            scalars=lambda *a, **k: types.SimpleNamespace(all=lambda: []),
            commit=lambda: None,
            rollback=lambda: None,
            close=lambda: None,
        )

    def __exit__(self, exc_type, exc, tb):
        return False

db_client_stub.get_db_session = lambda *a, **k: _DummySessionCM()
sys.modules["infrastructure.rdb.client"] = db_client_stub
sys.modules["infrastructure.object_storage.client"] = sys.modules["infrastructure.rdb.client"]
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])

# Stub nexent.core.agents.prompt.selection to avoid requiring PyYAML
prompt_mod = types.ModuleType("nexent.core.agents.prompt.selection")
prompt_mod.load_prompt = lambda language="zh": {"USER_PROMPT":"{{question}}", "SYSTEM_PROMPT":"SYS"}
sys.modules["nexent.core.agents.prompt.selection"] = prompt_mod

# Stub storage components
storage_factory_mod = types.ModuleType("nexent.storage.storage_client_factory")
storage_factory_mod.create_storage_client_from_config = lambda *a, **k: storage_client_mock
sys.modules["nexent.storage.storage_client_factory"] = storage_factory_mod

minio_config_mod = types.ModuleType("nexent.storage.minio_config")
class _DummyMinIOStorageConfig:
    def validate(self): pass
minio_config_mod.MinIOStorageConfig = _DummyMinIOStorageConfig
sys.modules["nexent.storage.minio_config"] = minio_config_mod

# Stub backend.database module so patch can find infrastructure.rdb.client
backend_database_mod = types.ModuleType("backend.database")

# Create infrastructure.rdb.client stub
backend_database_client_mod = db_client_stub
backend_database_client_mod.MinioClient = lambda *a, **k: minio_client_mock
sys.modules["infrastructure.rdb.client"] = backend_database_client_mod
sys.modules["infrastructure.object_storage.client"] = sys.modules["infrastructure.rdb.client"]
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])
# Add 'client' attribute to backend.database module
backend_database_mod.client = backend_database_client_mod

sys.modules["backend.database"] = backend_database_mod

from contracts.conversation.messages import MessageRequest, MessageUnit
from contracts.agent.requests import AgentRequest
from contracts.errors.exceptions import ValidationError
import unittest
import json
import asyncio
import os
from datetime import datetime
from unittest.mock import patch, MagicMock

# Environment variables are now configured in conftest.py

from management.services.conversation.service import (
        save_message,
        save_message_unit,
        save_conversation_user,
        save_conversation_assistant,
        save_source_image,
        save_source_search,
        call_llm_for_title,
        update_conversation_title,
        create_new_conversation,
        branch_conversation_service,
        get_conversation_service,
        rename_conversation_service,
        delete_conversation_service,
        get_conversation_history_service,
        get_sources_service,
        generate_conversation_title_service,
        update_conversation_agent_id_service,
        update_conversation_chat_mode_service,
        update_message_opinion_service,
        get_message_id_by_index_impl
    )


class TestConversationManagementService(unittest.TestCase):
    def setUp(self):
        """
        Set up test data and reset all mocks before each test.
        """
        self.tenant_id = "test_tenant_id"
        self.user_id = "test_user_id"

        # Reset all mocks before each test
        minio_client_mock.reset_mock()

    @patch('management.services.conversation.service.create_conversation_message')
    def test_save_message_picture_web_invalid_json(self, mock_create_msg):
        mock_create_msg.return_value = 1
        message_request = MessageRequest(
            conversation_id=456,
            message_idx=99,
            role="assistant",
            message=[MessageUnit(type="picture_web", content="not a valid json")],
            minio_files=[]
        )
        result = save_message(
            message_request, user_id=self.user_id, tenant_id=self.tenant_id)
        # save_message now returns the message_id (int) directly.
        self.assertEqual(result, 1)
        mock_create_msg.assert_called_once()

    def test_get_sources_service_no_id(self):
        """Should return error when both conversation_id and message_id are None."""
        result = get_sources_service(None, None, user_id=self.user_id)
        self.assertEqual(result['code'], 400)
        self.assertEqual(result['message'], "Must provide conversation_id or message_id parameter")

    @patch('management.services.conversation.service.create_conversation_message')
    def test_save_message_with_string_content(self, mock_create_conversation_message):
        # Setup
        mock_create_conversation_message.return_value = 123  # message_id

        # Create message request with string content
        message_request = MessageRequest(
            conversation_id=456,
            message_idx=1,
            role="user",
            message=[MessageUnit(
                type="string", content="Hello, this is a test message")],
            minio_files=[]
        )

        # Execute
        result = save_message(
            message_request, user_id=self.user_id, tenant_id=self.tenant_id)

        # Assert: save_message now returns the message_id (int) directly.
        self.assertEqual(result, 123)

        # Check if create_conversation_message was called with correct params
        mock_create_conversation_message.assert_called_once()
        call_args = mock_create_conversation_message.call_args[0][0]
        self.assertEqual(call_args['conversation_id'], 456)
        self.assertEqual(call_args['message_idx'], 1)
        self.assertEqual(call_args['role'], "user")
        self.assertEqual(call_args['content'], "Hello, this is a test message")

    @patch('management.services.conversation.service.create_conversation_message')
    def test_save_message_with_string_content_returns_message_id(self, mock_create_conversation_message):
        """After the refactor, save_message only creates the message row and returns message_id."""
        mock_create_conversation_message.return_value = 123
        message_request = MessageRequest(
            conversation_id=456,
            message_idx=1,
            role="user",
            message=[MessageUnit(
                type="string", content="Hello, this is a test message")],
            minio_files=[]
        )
        message_id = save_message(
            message_request, user_id=self.user_id, tenant_id=self.tenant_id)
        self.assertEqual(message_id, 123)
        mock_create_conversation_message.assert_called_once()
        call_args = mock_create_conversation_message.call_args[0][0]
        self.assertEqual(call_args['content'], "Hello, this is a test message")
        # The new save_message forwards the status kwarg (default "completed")
        self.assertEqual(mock_create_conversation_message.call_args.kwargs.get('status'), 'completed')

    @patch('management.services.conversation.service.create_message_unit')
    def test_save_message_unit_inserts_single_row(self, mock_create_message_unit):
        """save_message_unit wraps create_message_unit and returns the new unit_id."""
        mock_create_message_unit.return_value = 555
        unit_id = save_message_unit(
            message_id=1,
            conversation_id=456,
            unit_index=2,
            unit_type="model_output_code",
            unit_content="print('hi')",
            user_id=self.user_id,
            unit_status="streaming",
            invocation_id="subagent-invocation-1",
        )
        self.assertEqual(unit_id, 555)
        mock_create_message_unit.assert_called_once_with(
            message_id=1,
            conversation_id=456,
            unit_index=2,
            unit_type="model_output_code",
            unit_content="print('hi')",
            user_id=self.user_id,
            unit_status="streaming",
            tool_call_id=None,
            invocation_id="subagent-invocation-1",
        )

    @patch('management.services.conversation.service.persist_assistant_run_batch_db')
    def test_persist_assistant_run_batch_forwards_all_fields(self, mock_persist_batch):
        """The service boundary forwards the complete atomic batch contract."""
        from management.services.conversation.service import persist_assistant_run_batch

        expected = {0: 555}
        mock_persist_batch.return_value = expected
        params = {
            "message_id": 1,
            "conversation_id": 456,
            "message_content": "done",
            "terminal_status": "completed",
            "message_units": [{"unit_index": 0, "unit_type": "final_answer"}],
            "search_records": [{"unit_index": 0, "source_title": "Result"}],
            "image_urls": ["https://example.com/image.png"],
            "skill_files": [{"object_name": "generated/report.txt"}],
            "automation_proposals": [{"unit_index": 0, "proposal_id": 77}],
            "user_id": self.user_id,
            "tenant_id": self.tenant_id,
        }

        result = persist_assistant_run_batch(**params)

        self.assertEqual(result, expected)
        mock_persist_batch.assert_called_once_with(**params)

    @patch('management.services.conversation.service.create_source_image')
    def test_save_source_image_passes_through(self, mock_create_source_image):
        """save_source_image is a thin pass-through to create_source_image."""
        mock_create_source_image.return_value = 42
        image_data = {
            "message_id": 1,
            "conversation_id": 456,
            "image_url": "https://example.com/img.jpg",
        }
        self.assertEqual(save_source_image(image_data), 42)
        mock_create_source_image.assert_called_once_with(image_data)

    @patch('management.services.conversation.service.create_source_search')
    def test_save_source_search_passes_through(self, mock_create_source_search):
        """save_source_search is a thin pass-through to create_source_search."""
        mock_create_source_search.return_value = 7
        search_data = {"message_id": 1, "source_type": "web"}
        self.assertEqual(save_source_search(search_data, user_id="u"), 7)
        mock_create_source_search.assert_called_once_with(search_data, user_id="u")

    @patch('management.services.conversation.service.append_conversation_user_message')
    def test_save_conversation_user(self, mock_append):
        """User messages use the database-reserved pair and create no unit records."""
        mock_append.return_value = (999, 2)
        agent_request = AgentRequest(
            conversation_id=123, query="What is machine learning?", minio_files=[],
            history=[{"role": "user", "content": "Hello"}, {"role": "assistant", "content": "Hi there"}],
        )
        save_conversation_user(agent_request, self.user_id, self.tenant_id)
        mock_append.assert_called_once_with(123, "What is machine learning?", [], self.user_id)
        self.assertEqual(agent_request._runtime_user_message_id, 999)
        self.assertEqual(agent_request._runtime_user_message_index, 2)

    def test_save_conversation_assistant_is_removed(self):
        """save_conversation_assistant has been replaced by the incremental
        save_message / save_message_unit flow used by _stream_agent_chunks."""
        agent_request = AgentRequest(
            conversation_id=123,
            query="hi",
            minio_files=[],
            history=[{"role": "user", "content": "x"}],
        )
        with self.assertRaises(NotImplementedError):
            save_conversation_assistant(
                agent_request, [], self.user_id, self.tenant_id)

    @patch('management.services.conversation.service.append_conversation_user_message')
    def test_save_conversation_user_strips_runtime_time_marker(self, mock_save_message):
        """Remove the appended runtime time marker before persisting the user request."""
        mock_save_message.return_value = (1001, 0)
        agent_request = AgentRequest(
            conversation_id=456,
            query="What is the weather?\n\n[Current time: 2026-01-01 20:00:00]",
            minio_files=[],
            history=[]
        )

        save_conversation_user(agent_request, self.user_id, self.tenant_id)

        mock_save_message.assert_called_once()
        saved_content = mock_save_message.call_args[0][1]
        self.assertEqual(saved_content, "What is the weather?")

    @patch('management.services.conversation.service.append_conversation_user_message')
    def test_save_conversation_user_without_prefix_unchanged(self, mock_save_message):
        """When query has no [Current time: ...] prefix, it should be persisted as-is."""
        mock_save_message.return_value = (1002, 0)
        agent_request = AgentRequest(
            conversation_id=456,
            query="What is machine learning?",
            minio_files=[],
            history=[]
        )

        save_conversation_user(agent_request, self.user_id, self.tenant_id)

        mock_save_message.assert_called_once()
        saved_content = mock_save_message.call_args[0][1]
        self.assertEqual(saved_content, "What is machine learning?")

    @patch('management.services.conversation.service.append_conversation_user_message')
    def test_save_conversation_user_empty_query(self, mock_save_message):
        """When query is empty, it should be persisted as-is without errors."""
        mock_save_message.return_value = (1003, 0)
        agent_request = AgentRequest(
            conversation_id=456,
            query="",
            minio_files=[],
            history=[]
        )

        save_conversation_user(agent_request, self.user_id, self.tenant_id)

        mock_save_message.assert_called_once()
        saved_content = mock_save_message.call_args[0][1]
        self.assertEqual(saved_content, "")

    @patch('management.services.conversation.service.append_conversation_user_message')
    def test_save_conversation_user_malformed_prefix_no_bracket(self, mock_save_message):
        """When query has [Current time: prefix but no closing bracket, persist as-is."""
        mock_save_message.return_value = (1004, 0)
        agent_request = AgentRequest(
            conversation_id=456,
            query="[Current time: no closing bracket here",
            minio_files=[],
            history=[]
        )

        save_conversation_user(agent_request, self.user_id, self.tenant_id)

        mock_save_message.assert_called_once()
        saved_content = mock_save_message.call_args[0][1]
        self.assertEqual(saved_content, "[Current time: no closing bracket here")

    @patch('management.services.conversation.service.invoke_chat_prompt')
    @patch('management.services.conversation.service.compose_auxiliary_prompt')
    @patch('management.services.conversation.service.tenant_config_manager.get_model_config')
    def test_call_llm_for_title(self, mock_get_model_config, mock_get_prompt_template, mock_openai):
        # Setup
        mock_get_model_config.return_value = {
            "model_id": 7,
            "model_name": "gpt-4",
            "model_repo": "openai",
            "base_url": "http://example.com",
            "api_key": "fake-key"
        }

        mock_prompt_template = types.SimpleNamespace(
            system="Generate a short title", user="Generate a title for: What is AI?"
        )
        mock_get_prompt_template.return_value = mock_prompt_template

        mock_openai.return_value = "AI Discussion"

        # Execute
        result = asyncio.run(call_llm_for_title(
            "What is AI? AI stands for Artificial Intelligence.", tenant_id=self.tenant_id, user_id="actor"))

        # Assert
        self.assertEqual(result, "AI Discussion")
        mock_openai.assert_called_once()
        mock_get_prompt_template.assert_called_once_with(
            'zh', 'chat_title', {'question': 'What is AI? AI stands for Artificial Intelligence.'}
        )

    @patch('management.services.conversation.service.invoke_chat_prompt')
    @patch('management.services.conversation.service.compose_auxiliary_prompt')
    @patch('management.services.conversation.service.tenant_config_manager.get_model_config')
    @patch('management.services.conversation.service.get_model_by_model_id')
    def test_call_llm_for_title_uses_selected_tenant_model(
            self, mock_get_model, mock_get_default_model, mock_get_prompt, mock_adapter):
        selected_config = {
            "model_id": 7,
            "model_type": "llm",
            "display_name": "Selected LLM",
            "model_factory": "openai",
        }
        mock_get_model.return_value = selected_config
        mock_get_prompt.return_value = types.SimpleNamespace(system="Generate a short title", user="Question")
        mock_adapter.return_value = "Selected title"

        with self.assertLogs("conversation_management_service", level="INFO") as logs:
            result = asyncio.run(call_llm_for_title("Question", self.tenant_id, "en", model_id=7, user_id="actor"))

        self.assertEqual(result, "Selected title")
        self.assertIn(
            "title_generation: Selected LLM -> Selected title",
            "\n".join(logs.output),
        )
        mock_get_model.assert_called_once_with(7, self.tenant_id)
        mock_get_default_model.assert_not_called()
        mock_adapter.assert_awaited_once()
        sent = mock_adapter.await_args.kwargs
        self.assertEqual((sent["model_id"], sent["tenant_id"], sent["user_id"]), (7, self.tenant_id, "actor"))
        self.assertEqual((sent["options"].temperature, sent["options"].top_p), (0.7, 0.95))

    @patch('management.services.conversation.service.invoke_chat_prompt')
    @patch('management.services.conversation.service.get_model_by_model_id')
    def test_call_llm_for_title_rejects_unavailable_selected_model(
            self, mock_get_model, mock_adapter):
        mock_get_model.return_value = None

        with self.assertRaisesRegex(ValidationError, "Selected model is unavailable"):
            asyncio.run(call_llm_for_title("Question", self.tenant_id, model_id=7, user_id="actor"))

        mock_adapter.assert_not_called()

    @patch('management.services.conversation.service.invoke_chat_prompt')
    @patch('management.services.conversation.service.get_model_by_model_id')
    def test_call_llm_for_title_rejects_non_llm_selected_model(
            self, mock_get_model, mock_adapter):
        mock_get_model.return_value = {"model_id": 7, "model_type": "embedding"}

        with self.assertRaisesRegex(ValidationError, "Selected model is not an LLM model"):
            asyncio.run(call_llm_for_title("Question", self.tenant_id, model_id=7, user_id="actor"))

        mock_adapter.assert_not_called()

    @patch('management.services.conversation.service.rename_conversation')
    def test_update_conversation_title(self, mock_rename_conversation):
        # Setup
        mock_rename_conversation.return_value = True

        # Execute
        result = update_conversation_title(123, "New Title", self.user_id)

        # Assert
        self.assertTrue(result)
        mock_rename_conversation.assert_called_once_with(
            123, "New Title", self.user_id)

    @patch('management.services.conversation.service.create_conversation')
    def test_create_new_conversation(self, mock_create_conversation):
        # Setup
        mock_create_conversation.return_value = {
            "conversation_id": 123, "title": "New Chat", "create_time": "2023-04-01"}

        # Execute
        result = create_new_conversation("New Chat", self.user_id)

        # Assert
        self.assertEqual(result["conversation_id"], 123)
        self.assertEqual(result["title"], "New Chat")
        mock_create_conversation.assert_called_once_with(
            "New Chat", self.user_id, agent_id=None, chat_mode=None)

    @patch('management.services.conversation.service.create_conversation')
    def test_create_new_conversation_with_agent_id(self, mock_create_conversation):
        # Setup
        mock_create_conversation.return_value = {
            "conversation_id": 123,
            "title": "New Chat",
            "agent_id": 7,
            "create_time": "2023-04-01"
        }

        # Execute
        result = create_new_conversation("New Chat", self.user_id, agent_id=7)

        # Assert
        self.assertEqual(result["conversation_id"], 123)
        self.assertEqual(result["agent_id"], 7)
        mock_create_conversation.assert_called_once_with(
            "New Chat", self.user_id, agent_id=7, chat_mode=None)

    @patch('management.services.conversation.service.create_conversation')
    def test_create_new_conversation_with_chat_mode(self, mock_create_conversation):
        mock_create_conversation.return_value = {
            "conversation_id": 123,
            "title": "New Chat",
            "chat_mode": "planning",
        }

        result = create_new_conversation(
            "New Chat", self.user_id, agent_id=7, chat_mode="planning"
        )

        self.assertEqual(result["chat_mode"], "planning")
        mock_create_conversation.assert_called_once_with(
            "New Chat", self.user_id, agent_id=7, chat_mode="planning"
        )

    @patch('management.services.conversation.service.create_conversation')
    def test_create_new_conversation_with_runtime_metadata(self, mock_create_conversation):
        mock_create_conversation.return_value = {
            "conversation_id": 123,
            "title": "New Chat",
            "runtime_metadata": {"session": "s1"},
        }

        result = create_new_conversation(
            "New Chat",
            self.user_id,
            agent_id=7,
            chat_mode="planning",
            runtime_metadata={"session": "s1"},
        )

        self.assertEqual(result["runtime_metadata"], {"session": "s1"})
        mock_create_conversation.assert_called_once_with(
            "New Chat",
            self.user_id,
            agent_id=7,
            chat_mode="planning",
            runtime_metadata={"session": "s1"},
        )

    @patch('management.services.conversation.service.update_conversation_agent_id')
    def test_update_conversation_agent_id_service_success(self, mock_update_conversation_agent_id):
        # Setup
        mock_update_conversation_agent_id.return_value = True

        # Execute
        result = update_conversation_agent_id_service(123, 7, self.user_id)

        # Assert
        self.assertTrue(result)
        mock_update_conversation_agent_id.assert_called_once_with(
            123, 7, self.user_id)

    @patch('management.services.conversation.service.update_conversation_agent_id')
    def test_update_conversation_agent_id_service_not_found(self, mock_update_conversation_agent_id):
        # Setup
        mock_update_conversation_agent_id.return_value = False

        # Execute / Assert
        with self.assertRaises(Exception) as context:
            update_conversation_agent_id_service(123, 7, self.user_id)

        self.assertIn("Conversation 123 does not exist", str(context.exception))
        mock_update_conversation_agent_id.assert_called_once_with(
            123, 7, self.user_id)

    @patch('management.services.conversation.service.update_conversation_agent_id')
    def test_update_conversation_agent_id_service_database_error(self, mock_update_conversation_agent_id):
        # Setup
        mock_update_conversation_agent_id.side_effect = Exception("database down")

        # Execute / Assert
        with self.assertRaises(Exception) as context:
            update_conversation_agent_id_service(123, 7, self.user_id)

        self.assertEqual(str(context.exception), "database down")
        mock_update_conversation_agent_id.assert_called_once_with(
            123, 7, self.user_id)

    @patch('management.services.conversation.service.update_conversation_chat_mode')
    def test_update_conversation_chat_mode_service_success(self, mock_update_conversation_chat_mode):
        mock_update_conversation_chat_mode.return_value = True

        result = update_conversation_chat_mode_service(123, "planning", self.user_id)

        self.assertTrue(result)
        mock_update_conversation_chat_mode.assert_called_once_with(
            conversation_id=123,
            chat_mode="planning",
            user_id=self.user_id,
        )

    @patch('management.services.conversation.service.update_conversation_chat_mode')
    def test_update_conversation_chat_mode_service_not_found(self, mock_update_conversation_chat_mode):
        mock_update_conversation_chat_mode.return_value = False

        with self.assertRaises(Exception) as context:
            update_conversation_chat_mode_service(123, "execution", self.user_id)

        self.assertIn("Conversation 123 does not exist", str(context.exception))
        mock_update_conversation_chat_mode.assert_called_once_with(
            conversation_id=123,
            chat_mode="execution",
            user_id=self.user_id,
        )

    @patch('management.services.conversation.service.update_conversation_chat_mode')
    def test_update_conversation_chat_mode_service_database_error(self, mock_update_conversation_chat_mode):
        mock_update_conversation_chat_mode.side_effect = Exception("database down")

        with self.assertRaises(Exception) as context:
            update_conversation_chat_mode_service(123, "planning", self.user_id)

        self.assertEqual(str(context.exception), "database down")
        mock_update_conversation_chat_mode.assert_called_once_with(
            conversation_id=123,
            chat_mode="planning",
            user_id=self.user_id,
        )

    @patch('management.services.conversation.service.update_conversation_chat_mode')
    def test_update_conversation_chat_mode_service_propagates_value_error(
        self, mock_update_conversation_chat_mode
    ):
        mock_update_conversation_chat_mode.side_effect = ValueError("invalid database value")

        with self.assertRaisesRegex(ValueError, "invalid database value"):
            update_conversation_chat_mode_service(123, "planning", self.user_id)

        mock_update_conversation_chat_mode.assert_called_once_with(
            conversation_id=123,
            chat_mode="planning",
            user_id=self.user_id,
        )

    def test_update_conversation_chat_mode_service_rejects_invalid_mode(self):
        with self.assertRaisesRegex(ValueError, "Invalid chat_mode 'invalid'"):
            update_conversation_chat_mode_service(123, "invalid", self.user_id)

    @patch('management.services.conversation.service.get_conversation')
    def test_get_conversation_service_preserves_authorization_scope(self, mock_get_conversation):
        mock_get_conversation.return_value = {"conversation_id": 123}

        result = get_conversation_service(123, self.user_id, "tenant-1")

        self.assertEqual(result, {"conversation_id": 123})
        mock_get_conversation.assert_called_once_with(
            conversation_id=123,
            user_id=self.user_id,
            tenant_id="tenant-1",
        )

    @patch('management.services.conversation.service.rename_conversation')
    def test_rename_conversation_service(self, mock_rename_conversation):
        # Setup
        mock_rename_conversation.return_value = True

        # Execute
        rename_conversation_service(123, "Updated Title", self.user_id)

        # Assert
        mock_rename_conversation.assert_called_once_with(
            123, "Updated Title", self.user_id)

    @patch('management.services.conversation.service.delete_conversation')
    def test_delete_conversation_service(self, mock_delete_conversation):
        # Setup
        mock_delete_conversation.return_value = True

        # Execute
        asyncio.run(delete_conversation_service(123, self.user_id, "tenant-1"))

        # Assert
        mock_delete_conversation.assert_called_once_with(123, self.user_id)

    @patch('management.services.conversation.service.get_conversation_history')
    def test_get_conversation_history_service(self, mock_get_conversation_history):
        # Setup
        mock_history = {
            "conversation_id": 123,
            "conversation_title": "AI Chat",
            "first_turn_pending": True,
            "agent_id": 7,
            "runtime_metadata": {"tenant": {"region": "cn"}},
            "runtime_metadata_version": 3,
            "create_time": "2023-04-01",
            "message_records": [
                {
                    "message_id": 1,
                    "message_index": 0,
                    "role": "user",
                    "message_content": "What is AI?",
                    "create_time": 1680307200123,
                    "minio_files": [],
                    "units": []
                },
                {
                    "message_id": 2,
                    "message_index": 1,
                    "role": "assistant",
                    "message_content": "AI stands for Artificial Intelligence.",
                    "create_time": 1680307204567,
                    "units": [],
                    "opinion_flag": None
                }
            ],
            "search_records": [],
            "image_records": []
        }
        mock_get_conversation_history.return_value = mock_history

        # Execute
        result = get_conversation_history_service(123, self.user_id)

        # Assert
        self.assertEqual(len(result), 1)  # Result is wrapped in a list
        self.assertEqual(result[0]["conversation_id"],
                         "123")  # Converted to string
        self.assertEqual(result[0]["conversation_title"], "AI Chat")
        self.assertTrue(result[0]["first_turn_pending"])
        self.assertEqual(result[0]["agent_id"], 7)
        self.assertEqual(
            result[0]["runtime_metadata"],
            {"tenant": {"region": "cn"}},
        )
        self.assertEqual(result[0]["runtime_metadata_version"], 3)
        self.assertEqual(len(result[0]["message"]), 2)
        # Check message structure
        user_message = result[0]["message"][0]
        self.assertEqual(user_message["role"], "user")
        self.assertEqual(user_message["message"], "What is AI?")
        self.assertEqual(user_message["message_index"], 0)
        self.assertEqual(user_message["create_time"], 1680307200123)

        assistant_message = result[0]["message"][1]
        self.assertEqual(assistant_message["role"], "assistant")
        self.assertEqual(assistant_message["message_index"], 1)
        self.assertEqual(assistant_message["create_time"], 1680307204567)
        # Contains final_answer unit
        self.assertEqual(len(assistant_message["message"]), 1)
        self.assertEqual(
            assistant_message["message"][0]["type"], "final_answer")
        self.assertEqual(
            assistant_message["message"][0]["content"], "AI stands for Artificial Intelligence.")

    @patch('management.services.conversation.service.get_conversation_history')
    def test_get_conversation_history_service_no_duplicate_final_answer(self, mock_get_conversation_history):
        """When final_answer unit already exists in DB, it should not be duplicated."""
        # Setup: assistant message already has a final_answer unit in DB
        mock_history = {
            "conversation_id": 123,
            "create_time": "2023-04-01",
            "message_records": [
                {
                    "message_id": 2,
                    "role": "assistant",
                    "message_content": "The capital of France is Paris.",
                    "units": [
                        {"unit_id": 100, "unit_type": "step_count", "unit_content": "Step 1", "unit_index": 0},
                        {"unit_id": 101, "unit_type": "final_answer", "unit_content": "The capital of France is Paris.", "unit_index": 1},
                    ],
                    "opinion_flag": None
                }
            ],
            "search_records": [],
            "image_records": []
        }
        mock_get_conversation_history.return_value = mock_history

        # Execute
        result = get_conversation_history_service(123, self.user_id)

        # Assert: should only have one final_answer, not duplicated
        assistant_message = result[0]["message"][0]
        final_answer_units = [u for u in assistant_message["message"] if u["type"] == "final_answer"]
        self.assertEqual(len(final_answer_units), 1)
        self.assertEqual(
            final_answer_units[0]["content"], "The capital of France is Paris.")

    @patch('management.services.conversation.service.get_conversation_history')
    def test_get_conversation_history_service_returns_history_summary_unit(
            self, mock_get_conversation_history):
        """History API preserves summary units for frontend event rendering."""
        summary_content = ('{"summary":{"task_overview":"done"},'
                           '"covered_through_message_id":24}')
        mock_get_conversation_history.return_value = {
            "conversation_id": 123, "create_time": "2023-04-01",
            "message_records": [{
                "message_id": 24, "role": "assistant", "message_content": "answer",
                "units": [{
                    "unit_id": 1001, "unit_type": "history_summary",
                    "unit_content": summary_content, "unit_index": 2,
                    "unit_status": "completed", "invocation_id": None,
                }],
                "opinion_flag": None,
            }],
            "search_records": [], "image_records": [],
        }

        result = get_conversation_history_service(123, self.user_id)

        summary_units = [
            unit for unit in result[0]["message"][0]["message"]
            if unit["type"] == "history_summary"]
        self.assertEqual(summary_units, [{
            "type": "history_summary", "content": summary_content,
            "unit_index": 2, "unit_status": "completed", "tool_call_id": None,
            "invocation_id": None,
        }])

    @patch('management.services.conversation.service.get_conversation_history')
    def test_history_only_exposes_valid_final_turn_metrics(self, history):
        for kind, content, expected in (
            ("turn_metrics_pending", '{"run_id":"run"}', None),
            ("turn_metrics", "invalid JSON", None),
            ("turn_metrics", "[]", None),
            ("turn_metrics", '{"run_id":"run"}', {"run_id": "run"}),
        ):
            with self.subTest(kind=kind, content=content):
                history.return_value = {
                    "conversation_id": 123, "create_time": "2023-04-01",
                    "message_records": [{
                        "message_id": 24, "role": "assistant", "message_content": "answer",
                        "units": [{"unit_id": 1, "unit_type": kind, "unit_content": content, "unit_index": 0}],
                        "opinion_flag": None,
                    }],
                    "search_records": [], "image_records": [],
                }
                message = get_conversation_history_service(123, self.user_id)[0]["message"][0]
                self.assertEqual(message.get("turn_metrics"), expected)
                self.assertFalse(any(unit["type"] == kind for unit in message["message"]))

    @patch('management.services.conversation.service.get_conversation_history')
    def test_history_exposes_recovery_summary_only_on_the_adopting_reply(self, mock_get_conversation_history):
        summary = ('{"summary":{"markdown":"Prior facts"},"covered_through_message_id":24,'
                   '"trigger":"provider_overflow_recovery","display_scope":"run"}')
        mock_get_conversation_history.return_value = {
            "conversation_id": 123, "create_time": "2023-04-01",
            "message_records": [
                {"message_id": 24, "role": "assistant", "message_content": "Previous answer",
                 "opinion_flag": None, "units": [
                    {"unit_type": "history_summary_pending", "unit_content": "{}"},
                    {"unit_type": "history_summary", "unit_content": summary},
                ]},
                {"message_id": 26, "role": "assistant", "message_content": "Next answer",
                 "opinion_flag": None, "units": [
                    {"unit_type": "history_summary_display", "unit_content": summary},
                ]},
            ],
            "search_records": [], "image_records": [],
        }

        previous, adopting = get_conversation_history_service(123, self.user_id)[0]["message"]
        self.assertEqual([unit["type"] for unit in previous["message"]], ["final_answer"])
        self.assertEqual([unit["type"] for unit in adopting["message"]], ["history_summary_display", "final_answer"])

    @patch('management.services.conversation.service.get_conversation_history')
    def test_get_conversation_history_service_skips_misplaced_history_summary_unit(
            self, mock_get_conversation_history):
        """Display-only duplicates attached after their coverage are ignored."""
        summary_content = ('{"summary":{"task_overview":"done"},'
                           '"covered_through_message_id":24}')
        mock_get_conversation_history.return_value = {
            "conversation_id": 123, "create_time": "2023-04-01",
            "message_records": [{
                "message_id": 28, "role": "assistant", "message_content": "answer",
                "units": [{
                    "unit_id": 1002, "unit_type": "history_summary",
                    "unit_content": summary_content, "unit_index": 2,
                    "unit_status": "completed",
                }],
                "opinion_flag": None,
            }],
            "search_records": [], "image_records": [],
        }

        result = get_conversation_history_service(123, self.user_id)

        summary_units = [
            unit for unit in result[0]["message"][0]["message"]
            if unit["type"] == "history_summary"]
        self.assertEqual(summary_units, [])

    @patch('management.services.conversation.service.get_conversation_history')
    def test_get_conversation_history_service_restores_tool_metadata(
            self, mock_get_conversation_history):
        """Tool units should expose persisted metadata needed by the history UI."""
        mock_get_conversation_history.return_value = {
            "conversation_id": 123, "create_time": "2023-04-01",
            "message_records": [{
                "message_id": 2, "role": "assistant", "message_content": "Done",
                "units": [{
                    "unit_id": 100, "unit_type": "tool",
                    "unit_content": json.dumps({
                        "content": "Searching...", "tool_name": "web_search",
                        "tool_arguments": {"query": "Paris"}, "role": "tool",
                    }),
                    "unit_index": 2, "unit_status": "completed",
                }, {
                    "unit_id": 101, "unit_type": "final_answer",
                    "unit_content": "Done", "unit_index": 3,
                    "unit_status": "completed",
                }],
                "opinion_flag": None,
            }],
            "search_records": [], "image_records": [],
        }

        result = get_conversation_history_service(123, self.user_id)

        tool_unit = result[0]["message"][0]["message"][0]
        self.assertEqual(tool_unit["content"], "Searching...")
        self.assertEqual(tool_unit["tool_name"], "web_search")
        self.assertEqual(tool_unit["tool_arguments"], {"query": "Paris"})
        self.assertEqual(tool_unit["role"], "tool")
        self.assertEqual(tool_unit["unit_index"], 2)
        self.assertEqual(tool_unit["unit_status"], "completed")

    @patch('management.services.conversation.service.get_conversation_history')
    def test_get_conversation_history_service_preserves_invalid_tool_json(
            self, mock_get_conversation_history):
        """Tool units with invalid JSON should retain their original content."""
        invalid_tool_content = "{invalid tool payload"
        mock_get_conversation_history.return_value = {
            "conversation_id": 123, "create_time": "2023-04-01",
            "message_records": [{
                "message_id": 2, "role": "assistant", "message_content": "Done",
                "units": [{
                    "unit_id": 100, "unit_type": "tool",
                    "unit_content": invalid_tool_content,
                    "unit_index": 2, "unit_status": "completed",
                }, {
                    "unit_id": 101, "unit_type": "final_answer",
                    "unit_content": "Done", "unit_index": 3,
                    "unit_status": "completed",
                }],
                "opinion_flag": None,
            }],
            "search_records": [], "image_records": [],
        }

        result = get_conversation_history_service(123, self.user_id)

        tool_unit = result[0]["message"][0]["message"][0]
        self.assertEqual(tool_unit["content"], invalid_tool_content)
        self.assertNotIn("tool_name", tool_unit)
        self.assertNotIn("tool_arguments", tool_unit)

    @patch('management.services.conversation.service.get_conversation')
    @patch('management.services.conversation.service.get_source_searches_by_message')
    @patch('management.services.conversation.service.get_source_images_by_message')
    def test_get_sources_service_by_message(self, mock_get_images, mock_get_searches, mock_get_conversation):
        # Setup
        mock_get_conversation.return_value = {
            "conversation_id": 123, "title": "Test Chat"}

        mock_searches = [
            {
                "message_id": 2,
                "source_title": "AI Definition",
                "source_content": "AI stands for Artificial Intelligence",
                "source_type": "web",
                "source_location": "https://example.com/ai",
                "published_date": datetime(2023, 1, 15),
                "score_overall": 0.95,
                "score_accuracy": 0.9,
                "score_semantic": 0.8,
                "cite_index": 1,
                "search_type": "web_search",
                "tool_sign": "web_search",
                "aidp_metadata": {"count": 0, "enabled": False, "nested": {"values": [0, False]}},
                "aidp_source_reference": {"chunk_id": "chunk-source", "retrieval_source": "vector"},
            }
        ]
        mock_get_searches.return_value = mock_searches

        mock_images = [
            {"message_id": 2, "image_url": "https://example.com/image.jpg"}
        ]
        mock_get_images.return_value = mock_images

        # Execute
        result = get_sources_service(None, 2, user_id=self.user_id)

        # Assert
        self.assertEqual(result["code"], 0)
        self.assertEqual(result["message"], "success")
        # Check searches
        self.assertEqual(len(result["data"]["searches"]), 1)
        search = result["data"]["searches"][0]
        self.assertEqual(search["title"], "AI Definition")
        self.assertEqual(search["url"], "https://example.com/ai")
        self.assertEqual(search["published_date"], "2023-01-15")
        self.assertEqual(search["score"], 0.95)
        self.assertEqual(search["score_details"]["accuracy"], 0.9)
        self.assertEqual(search["score_details"]["metadata"], {"count": 0, "enabled": False, "nested": {"values": [0, False]}})
        self.assertEqual(search["score_details"]["chunk_id"], "chunk-source")
        self.assertEqual(search["cite_index"], 1)
        self.assertEqual(search["search_type"], "web_search")
        # Check images
        self.assertEqual(len(result["data"]["images"]), 1)
        self.assertEqual(result["data"]["images"][0],
                         "https://example.com/image.jpg")

    @patch('management.services.conversation.service.update_message_opinion')
    def test_update_message_opinion_service(self, mock_update_opinion):
        # Setup
        mock_update_opinion.return_value = True

        # Execute
        update_message_opinion_service(123, "owner", "tenant")

        # Assert
        mock_update_opinion.assert_called_once_with(123, "owner", "tenant")

    @patch('management.services.conversation.service.update_message_opinion')
    def test_update_message_opinion_service_failure(self, mock_update_opinion):
        """Ensure service raises exception when DB update fails."""
        # Setup failure
        mock_update_opinion.side_effect = ValueError("Message does not exist")

        # Execute & Assert
        with self.assertRaises(Exception) as context:
            update_message_opinion_service(123, "owner", "tenant")
        self.assertIn("Message does not exist", str(context.exception))
        mock_update_opinion.assert_called_once_with(123, "owner", "tenant")

    @patch('management.services.conversation.service.update_message_opinion')
    def test_update_message_opinion_service_failure(self, mock_update_opinion):
        """Ensure service raises exception when DB update fails (returns False)."""
        # Setup failure
        mock_update_opinion.return_value = False

        # Execute & Assert
        with self.assertRaises(Exception) as context:
            update_message_opinion_service(123, "Y")
        self.assertIn("Message does not exist", str(context.exception))
        mock_update_opinion.assert_called_once_with(123, "Y")

    @patch('management.services.conversation.service.get_message_id_by_index')
    def test_get_message_id_by_index_impl_success(self, mock_get_message):
        """Should return message_id when found."""
        mock_get_message.return_value = 999
        import asyncio
        result = asyncio.run(get_message_id_by_index_impl(123, 2))
        self.assertEqual(result, 999)
        mock_get_message.assert_called_once_with(123, 2)

    @patch('management.services.conversation.service.get_message_id_by_index')
    def test_get_message_id_by_index_impl_not_found(self, mock_get_message):
        """Should raise Exception when message_id not found."""
        mock_get_message.return_value = None
        import asyncio
        with self.assertRaises(Exception) as ctx:
            asyncio.run(get_message_id_by_index_impl(123, 2))
        self.assertIn("Message not found", str(ctx.exception))
        mock_get_message.assert_called_once_with(123, 2)

    # Tests for generate_conversation_title_service
    @patch('management.services.conversation.service.get_conversation', return_value={"conversation_title": "New Conversation", "title_version": 0})
    @patch('management.services.conversation.service.call_llm_for_title')
    @patch('management.services.conversation.service.update_conversation_title')
    def test_generate_conversation_title_service(self, mock_update_title, mock_call_llm, mock_read):
        """Test generate_conversation_title_service generates title from question."""
        # Setup
        mock_call_llm.return_value = "Python Tips"
        mock_update_title.return_value = True

        # Execute
        import asyncio
        result = asyncio.run(generate_conversation_title_service(
            123, "How to use Python effectively?", self.user_id, self.tenant_id, "en"))

        # Assert
        self.assertEqual(result, "Python Tips")
        mock_call_llm.assert_called_once_with(
            "How to use Python effectively?", self.tenant_id, "en", None, user_id=self.user_id)
        mock_update_title.assert_called_once_with(
            123, "Python Tips", self.user_id, expected_snapshot={"conversation_title": "New Conversation", "title_version": 0})

    @patch('management.services.conversation.service.get_conversation', return_value={"conversation_title": "New Conversation", "title_version": 0})
    @patch('management.services.conversation.service.call_llm_for_title')
    @patch('management.services.conversation.service.update_conversation_title')
    def test_generate_conversation_title_service_forwards_model_id(
            self, mock_update_title, mock_call_llm, mock_read):
        mock_call_llm.return_value = "Python Tips"
        mock_update_title.return_value = True

        result = asyncio.run(generate_conversation_title_service(
            123, "How to use Python?", self.user_id, self.tenant_id, "en", model_id=7))

        self.assertEqual(result, "Python Tips")
        mock_call_llm.assert_called_once_with(
            "How to use Python?", self.tenant_id, "en", 7, user_id=self.user_id)
        mock_update_title.assert_called_once_with(123, "Python Tips", self.user_id, expected_snapshot={"conversation_title": "New Conversation", "title_version": 0})

    @patch('management.services.conversation.service.get_conversation', return_value={"conversation_title": "New Conversation", "title_version": 0})
    @patch('management.services.conversation.service.call_llm_for_title')
    @patch('management.services.conversation.service.update_conversation_title')
    def test_generate_conversation_title_service_does_not_persist_validation_failure(
            self, mock_update_title, mock_call_llm, mock_read):
        mock_call_llm.side_effect = ValidationError("Selected model is unavailable")

        with self.assertRaises(ValidationError):
            asyncio.run(generate_conversation_title_service(
                123, "Question", self.user_id, self.tenant_id, model_id=7))

        mock_update_title.assert_not_called()


    @patch("management.services.conversation.service.get_conversation", return_value=None)
    @patch("management.services.conversation.service.call_llm_for_title")
    def test_title_generation_requires_owned_conversation(self, model, lookup):
        from contracts.errors.exceptions import ConversationNotFoundError

        with self.assertRaises(ConversationNotFoundError):
            asyncio.run(generate_conversation_title_service(123, "Question", self.user_id, self.tenant_id))

        lookup.assert_called_once_with(123, user_id=self.user_id, tenant_id=self.tenant_id)
        model.assert_not_awaited()


class TestCallLlmForTitleMonitoring(unittest.TestCase):
    """Verify call_llm_for_title sets monitoring context and operation."""

    @patch('management.services.conversation.service.invoke_chat_prompt')
    @patch('management.services.conversation.service.tenant_config_manager')
    @patch('management.services.conversation.service.set_monitoring_operation')
    @patch('management.services.conversation.service.set_monitoring_context')
    def test_sets_monitoring_context_with_tenant_id(
            self, mock_ctx, mock_op, mock_config_mgr, mock_model_cls):
        mock_config_mgr.get_model_config.return_value = {
            "model_id": 7,
            "model_repo": "openai", "model_name": "gpt-4",
            "base_url": "http://x", "api_key": "k",
            "display_name": "GPT-4",
        }
        mock_model_cls.return_value = "Title"

        asyncio.run(call_llm_for_title("hello?", "tenant-123", "en", user_id="actor"))

        mock_ctx.assert_called_once_with(tenant_id="tenant-123", user_id="actor")

    @patch('management.services.conversation.service.invoke_chat_prompt')
    @patch('management.services.conversation.service.tenant_config_manager')
    @patch('management.services.conversation.service.set_monitoring_operation')
    @patch('management.services.conversation.service.set_monitoring_context')
    def test_sets_monitoring_operation_with_display_name(
            self, mock_ctx, mock_op, mock_config_mgr, mock_model_cls):
        mock_config_mgr.get_model_config.return_value = {
            "model_id": 7,
            "model_repo": "openai", "model_name": "gpt-4",
            "base_url": "http://x", "api_key": "k",
            "display_name": "GPT-4",
        }
        mock_model_cls.return_value = "Title"

        asyncio.run(call_llm_for_title("hello?", "tenant-123", "zh", user_id="actor"))

        mock_op.assert_called_once_with(
            "title_generation", display_name="GPT-4")


class TestSaveMessageEdgeCases(unittest.TestCase):
    """Test edge cases for save_message function."""

    def test_save_message_missing_conversation_id(self):
        """Should raise Exception when conversation_id is missing."""
        message_request = MessageRequest(
            conversation_id=None,
            message_idx=1,
            role="user",
            message=[MessageUnit(type="string", content="test")],
            minio_files=[]
        )
        with self.assertRaises(Exception) as ctx:
            save_message(message_request, user_id="u", tenant_id="t")
        self.assertIn("conversation_id is required", str(ctx.exception))

    def test_save_message_with_final_answer_type(self):
        """Should extract content from final_answer unit type."""
        with patch('management.services.conversation.service.create_conversation_message') as mock_create:
            mock_create.return_value = 1
            message_request = MessageRequest(
                conversation_id=456,
                message_idx=1,
                role="assistant",
                message=[MessageUnit(type="final_answer", content="The answer is 42")],
                minio_files=[]
            )
            result = save_message(message_request, user_id="u", tenant_id="t")
            self.assertEqual(result, 1)
            call_args = mock_create.call_args[0][0]
            self.assertEqual(call_args['content'], "The answer is 42")

    def test_save_message_empty_units_returns_empty_string(self):
        """Should return empty string content when no string/final_answer units."""
        with patch('management.services.conversation.service.create_conversation_message') as mock_create:
            mock_create.return_value = 1
            message_request = MessageRequest(
                conversation_id=456,
                message_idx=1,
                role="assistant",
                message=[MessageUnit(type="model_output_code", content="code")],
                minio_files=[]
            )
            result = save_message(message_request, user_id="u", tenant_id="t")
            self.assertEqual(result, 1)
            call_args = mock_create.call_args[0][0]
            self.assertEqual(call_args['content'], "")

    def test_save_message_no_units_returns_empty_content(self):
        """Should return empty string when message_units is empty list."""
        with patch('management.services.conversation.service.create_conversation_message') as mock_create:
            mock_create.return_value = 1
            message_request = MessageRequest(
                conversation_id=456,
                message_idx=1,
                role="user",
                message=[],
                minio_files=[]
            )
            result = save_message(message_request, user_id="u", tenant_id="t")
            self.assertEqual(result, 1)
            call_args = mock_create.call_args[0][0]
            self.assertEqual(call_args['content'], "")


class TestUpdateFunctions(unittest.TestCase):
    """Test update pass-through functions."""

    @patch('management.services.conversation.service.update_conversation_message_status')
    def test_update_message_status(self, mock_update):
        """Should call update_conversation_message_status with correct params."""
        from management.services.conversation.service import update_message_status
        update_message_status(123, "completed", "user-1")
        mock_update.assert_called_once_with(123, "completed", user_id="user-1")

    @patch('management.services.conversation.service.update_message_unit_status')
    def test_update_unit_status(self, mock_update):
        """Should call update_message_unit_status with correct params."""
        from management.services.conversation.service import update_unit_status
        update_unit_status(456, "streaming", "user-1")
        mock_update.assert_called_once_with(456, "streaming", user_id="user-1")

    @patch('management.services.conversation.service.update_message_unit_content')
    def test_update_unit_content(self, mock_update):
        """Should call update_message_unit_content with correct params."""
        from management.services.conversation.service import update_unit_content
        update_unit_content(789, "new content", "user-1")
        mock_update.assert_called_once_with(789, "new content", user_id="user-1")

    @patch('management.services.conversation.service.update_conversation_message_content')
    def test_update_message_content(self, mock_update):
        """Should call update_conversation_message_content with correct params."""
        from management.services.conversation.service import update_message_content
        update_message_content(101, "updated message", "user-1")
        mock_update.assert_called_once_with(101, "updated message", user_id="user-1")


class TestCallLlmForTitleEdgeCases(unittest.TestCase):
    """Test edge cases for call_llm_for_title."""

    @patch('management.services.conversation.service.invoke_chat_prompt')
    @patch('management.services.conversation.service.compose_auxiliary_prompt')
    @patch('management.services.conversation.service.tenant_config_manager.get_model_config')
    def test_modelengine_factory_uses_text_prompts(self, mock_get_config, mock_get_prompt, mock_model):
        """Pass text prompts to AgentOS for a ModelEngine model."""
        mock_get_config.return_value = {
            "model_id": 7,
            "model_name": "modelengine-model",
            "model_repo": "modelengine",
            "model_factory": "modelengine",
            "base_url": "http://x",
            "api_key": "k"
        }
        mock_get_prompt.return_value = types.SimpleNamespace(system="SYS", user="test question")
        mock_model.return_value = "Title"

        asyncio.run(call_llm_for_title("test question", "tenant-1", "zh", user_id="actor"))

        mock_model.assert_awaited_once()
        self.assertEqual(mock_model.await_args.kwargs["system_prompt"], "SYS")
        self.assertEqual(mock_model.await_args.kwargs["user_prompt"], "test question")

    @patch('management.services.conversation.service.invoke_chat_prompt')
    @patch('management.services.conversation.service.compose_auxiliary_prompt')
    @patch('management.services.conversation.service.tenant_config_manager.get_model_config')
    def test_empty_response_returns_default_zh_title(self, mock_get_config, mock_get_prompt, mock_model):
        """Should return default Chinese title when response is empty."""
        mock_get_config.return_value = {
            "model_id": 7,
            "model_name": "gpt-4",
            "model_repo": "openai",
            "base_url": "http://x",
            "api_key": "k"
        }
        mock_get_prompt.return_value = types.SimpleNamespace(system="SYS", user="test")
        mock_model.return_value = "  "

        with self.assertLogs("conversation_management_service", level="INFO") as logs:
            result = asyncio.run(call_llm_for_title("test", "tenant-1", "zh", user_id="actor"))
        self.assertEqual(result, "新对话")  # DEFAULT_ZH_TITLE
        self.assertIn("title_generation: unknown -> 新对话", "\n".join(logs.output))

    @patch('management.services.conversation.service.invoke_chat_prompt')
    @patch('management.services.conversation.service.compose_auxiliary_prompt')
    @patch('management.services.conversation.service.tenant_config_manager.get_model_config')
    def test_none_response_returns_default_zh_title(self, mock_get_config, mock_get_prompt, mock_model):
        """Should return default Chinese title when response is None."""
        mock_get_config.return_value = {
            "model_id": 7,
            "model_name": "gpt-4",
            "model_repo": "openai",
            "base_url": "http://x",
            "api_key": "k"
        }
        mock_get_prompt.return_value = types.SimpleNamespace(system="SYS", user="test")
        mock_model.return_value = None

        result = asyncio.run(call_llm_for_title("test", "tenant-1", "zh", user_id="actor"))
        self.assertEqual(result, "新对话")

    @patch('management.services.conversation.service.invoke_chat_prompt')
    @patch('management.services.conversation.service.compose_auxiliary_prompt')
    @patch('management.services.conversation.service.tenant_config_manager.get_model_config')
    def test_english_title_response(self, mock_get_config, mock_get_prompt, mock_model):
        """Should return default English title for English language."""
        mock_get_config.return_value = {
            "model_id": 7,
            "model_name": "gpt-4",
            "model_repo": "openai",
            "base_url": "http://x",
            "api_key": "k"
        }
        mock_get_prompt.return_value = types.SimpleNamespace(system="SYS", user="test")
        mock_model.return_value = "  "

        result = asyncio.run(call_llm_for_title("test", "tenant-1", "en", user_id="actor"))
        self.assertEqual(result, "New Conversation")  # DEFAULT_EN_TITLE

    @patch('management.services.conversation.service.invoke_chat_prompt')
    @patch('management.services.conversation.service.compose_auxiliary_prompt')
    @patch('management.services.conversation.service.tenant_config_manager.get_model_config')
    def test_remove_think_blocks(self, mock_get_config, mock_get_prompt, mock_model):
        """Should remove think blocks from title."""
        mock_get_config.return_value = {
            "model_id": 7,
            "model_name": "gpt-4",
            "model_repo": "openai",
            "base_url": "http://x",
            "api_key": "k"
        }
        mock_get_prompt.return_value = types.SimpleNamespace(system="SYS", user="test")
        mock_model.return_value = "<think>reasoning</think>Actual Title"

        result = asyncio.run(call_llm_for_title("test", "tenant-1", "zh", user_id="actor"))
        self.assertEqual(result, "Actual Title")

    @patch('management.services.conversation.service.invoke_chat_prompt')
    @patch('management.services.conversation.service.compose_auxiliary_prompt')
    @patch('management.services.conversation.service.tenant_config_manager.get_model_config')
    def test_no_model_config_returns_empty_display_name(self, mock_get_config, mock_get_prompt, mock_model):
        """Should handle None model_config gracefully."""
        mock_get_config.return_value = None
        mock_get_prompt.return_value = types.SimpleNamespace(system="SYS", user="test")
        mock_model.return_value = "Title"

        result = asyncio.run(call_llm_for_title("test", "tenant-1", "zh", user_id="actor"))
        self.assertEqual(result, "新对话")
        mock_model.assert_not_called()


class TestUpdateConversationTitle(unittest.TestCase):
    """Test update_conversation_title function."""

    @patch('management.services.conversation.service.rename_conversation')
    def test_conversation_not_found_raises_error(self, mock_rename):
        """Should raise ConversationNotFoundError when conversation doesn't exist."""
        mock_rename.return_value = False
        from management.services.conversation.service import update_conversation_title
        from contracts.errors.exceptions import ConversationNotFoundError

        with self.assertRaises(ConversationNotFoundError):
            update_conversation_title(123, "New Title", "user-1")


class TestCreateNewConversation(unittest.TestCase):
    """Test create_new_conversation function."""

    @patch('management.services.conversation.service.create_conversation')
    def test_create_conversation_exception(self, mock_create):
        """Should re-raise exception from database layer."""
        mock_create.side_effect = Exception("DB error")
        from management.services.conversation.service import create_new_conversation

        with self.assertRaises(Exception) as ctx:
            create_new_conversation("Title", "user-1")
        self.assertIn("DB error", str(ctx.exception))


class TestRenameConversationService(unittest.TestCase):
    """Test rename_conversation_service function."""

    @patch('management.services.conversation.service.rename_conversation')
    def test_rename_not_found_raises(self, mock_rename):
        """Should raise exception when conversation not found."""
        mock_rename.return_value = False
        from management.services.conversation.service import rename_conversation_service

        with self.assertRaises(Exception) as ctx:
            rename_conversation_service(123, "New Title", "user-1")
        self.assertIn("Conversation 123", str(ctx.exception))

    @patch('management.services.conversation.service.rename_conversation')
    def test_rename_exception(self, mock_rename):
        """Should re-raise exception from database layer."""
        mock_rename.side_effect = Exception("DB error")
        from management.services.conversation.service import rename_conversation_service

        with self.assertRaises(Exception) as ctx:
            rename_conversation_service(123, "Title", "user-1")
        self.assertIn("DB error", str(ctx.exception))


class TestDeleteConversationService(unittest.TestCase):
    """Test delete_conversation_service function."""

    @patch('management.services.conversation.service.delete_conversation')
    def test_delete_not_found_raises(self, mock_delete):
        """Should raise exception when conversation not found."""
        mock_delete.return_value = False
        from management.services.conversation.service import delete_conversation_service

        with self.assertRaises(Exception) as ctx:
            asyncio.run(delete_conversation_service(123, "user-1", "tenant-1"))
        self.assertIn("Conversation 123", str(ctx.exception))

    @patch('management.services.conversation.service.delete_conversation')
    def test_delete_succeeds_without_runtime_context_cleanup(self, mock_delete):
        """Run-scoped ContextManagers require no conversation deletion cleanup."""
        mock_delete.return_value = True
        from management.services.conversation.service import delete_conversation_service

        result = asyncio.run(delete_conversation_service(123, "user-1", "tenant-1"))

        self.assertTrue(result)

    @patch('management.services.conversation.service.delete_conversation')
    def test_delete_exception(self, mock_delete):
        """Should re-raise exception from database layer."""
        mock_delete.side_effect = Exception("DB error")
        from management.services.conversation.service import delete_conversation_service

        with self.assertRaises(Exception) as ctx:
            asyncio.run(delete_conversation_service(123, "user-1", "tenant-1"))
        self.assertIn("DB error", str(ctx.exception))


class TestDeleteConversationsBatchService(unittest.TestCase):
    """Test delete_conversations_batch_service function."""

    @patch('management.services.conversation.service.delete_conversations_batch')
    def test_batch_delete_success(self, mock_delete_batch):
        """Returns deleted_count and failed_ids when some ids are not owned."""
        mock_delete_batch.return_value = [101, 102]
        from management.services.conversation.service import delete_conversations_batch_service

        result = asyncio.run(delete_conversations_batch_service([101, 102, 999], "user-1", "tenant-1"))

        self.assertEqual(result["deleted_count"], 2)
        self.assertEqual(result["failed_ids"], [999])
        mock_delete_batch.assert_called_once_with([101, 102, 999], "user-1")

    @patch('management.services.conversation.service.delete_conversations_batch')
    def test_batch_delete_none_owned(self, mock_delete_batch):
        """Returns 0 deleted and all ids as failed when none owned."""
        mock_delete_batch.return_value = []
        from management.services.conversation.service import delete_conversations_batch_service

        result = asyncio.run(delete_conversations_batch_service([999], "user-1", "tenant-1"))

        self.assertEqual(result["deleted_count"], 0)
        self.assertEqual(result["failed_ids"], [999])

    @patch('management.services.conversation.service.delete_conversations_batch')
    def test_batch_delete_db_exception_propagates(self, mock_delete_batch):
        """Should re-raise exception from database layer."""
        mock_delete_batch.side_effect = Exception("DB error")
        from management.services.conversation.service import delete_conversations_batch_service

        with self.assertRaises(RuntimeError) as ctx:
            asyncio.run(delete_conversations_batch_service([101], "user-1", "tenant-1"))
        self.assertIn("DB error", str(ctx.exception))


    @patch('management.services.conversation.service.delete_conversations_batch')
    def test_batch_delete_invokes_automation_hook_per_id(self, mock_delete_batch):
        """on_conversation_deleted is called for each requested conversation id."""
        mock_delete_batch.return_value = [101, 102]
        calls = []

        class _Facade:
            async def on_conversation_deleted(self, conversation_id, user_id, tenant_id):
                calls.append((conversation_id, user_id))

        facade_module = types.ModuleType("management.services.automation.service")
        facade_module.agent_automation_facade = _Facade()
        from management.services.conversation.service import delete_conversations_batch_service
        with patch.dict(sys.modules, {"management.services.automation.service": facade_module}):
            result = asyncio.run(delete_conversations_batch_service([101, 102, 999], "user-1", "tenant-1"))

        self.assertEqual(calls, [(101, "user-1"), (102, "user-1"), (999, "user-1")])
        self.assertEqual(result, {"deleted_count": 2, "failed_ids": [999]})
        mock_delete_batch.assert_called_once_with([101, 102, 999], "user-1")

    @patch('management.services.conversation.service.delete_conversations_batch')
    def test_batch_delete_automation_error_does_not_block(self, mock_delete_batch):
        """A failing automation cleanup is logged but does not block deletion."""
        mock_delete_batch.return_value = [101]

        class _Facade:
            async def on_conversation_deleted(self, conversation_id, user_id, tenant_id):
                raise RuntimeError("automation boom")

        facade_module = types.ModuleType("management.services.automation.service")
        facade_module.agent_automation_facade = _Facade()
        from management.services.conversation.service import delete_conversations_batch_service
        with patch.dict(sys.modules, {"management.services.automation.service": facade_module}):
            result = asyncio.run(delete_conversations_batch_service([101, 102], "user-1", "tenant-1"))

        self.assertEqual(result, {"deleted_count": 1, "failed_ids": [102]})
        mock_delete_batch.assert_called_once_with([101, 102], "user-1")

    @patch('management.services.conversation.service.delete_conversations_batch')
    def test_batch_delete_automation_import_failure_does_not_block(self, mock_delete_batch):
        """If the automation facade cannot be imported, deletion still proceeds."""
        mock_delete_batch.return_value = [101]
        facade_module = types.ModuleType("management.services.automation.service")
        # No agent_automation_facade attribute -> `from ... import` raises AttributeError
        from management.services.conversation.service import delete_conversations_batch_service
        with patch.dict(sys.modules, {"management.services.automation.service": facade_module}):
            result = asyncio.run(delete_conversations_batch_service([101], "user-1", "tenant-1"))

        self.assertEqual(result, {"deleted_count": 1, "failed_ids": []})
        mock_delete_batch.assert_called_once_with([101], "user-1")


class TestBuildStreamingMessage(unittest.TestCase):
    """Test _build_streaming_message function."""

    def test_returns_streaming_assistant_message(self):
        """Should return streaming message info when found."""
        from management.services.conversation.service import _build_streaming_message
        messages = [
            {"message_id": 1, "message_index": 0, "role": "user", "status": "completed", "message_content": "Hi"},
            {"message_id": 2, "message_index": 1, "role": "assistant", "status": "streaming",
             "message_content": "Thinking...", "units": [
                 {"unit_id": 10, "unit_type": "thinking", "unit_content": "..."}
             ]}
        ]
        result = _build_streaming_message(messages)
        self.assertIsNotNone(result)
        self.assertEqual(result['message_id'], 2)
        self.assertEqual(result['status'], 'streaming')
        self.assertEqual(result['message_content'], "Thinking...")
        self.assertEqual(result['last_unit']['unit_id'], 10)

    def test_no_streaming_message_returns_none(self):
        """Should return None when no streaming assistant message."""
        from management.services.conversation.service import _build_streaming_message
        messages = [
            {"message_id": 1, "role": "user", "status": "completed", "message_content": "Hi"},
            {"message_id": 2, "role": "assistant", "status": "completed", "message_content": "Done"}
        ]
        result = _build_streaming_message(messages)
        self.assertIsNone(result)

    def test_empty_units_handled(self):
        """Should handle message with empty units."""
        from management.services.conversation.service import _build_streaming_message
        messages = [
            {"message_id": 2, "message_index": 1, "role": "assistant", "status": "streaming",
             "message_content": "Hi", "units": []}
        ]
        result = _build_streaming_message(messages)
        self.assertIsNotNone(result)
        self.assertIsNone(result['last_unit'])


def test_history_preserves_workbench_config_and_version(mocker):
    config = {
        "schema_version": 3,
        "mode": "single_agent_chat",
        "agent_mounts": [{"agent_id": 33, "version_no": 2}],
        "skill_mounts": [],
        "knowledge_scope": {"local": {"mode": "override", "knowledge_ids": [11, 12]}},
    }
    mock_get = mocker.patch(
        "management.services.conversation.service.get_conversation_history",
        return_value={
            "conversation_id": 110, "create_time": "2026-09-08",
            "message_records": [], "search_records": [], "image_records": [],
            "workbench_config": config, "workbench_config_version": 1,
        },
    )
    for version in (1, 4):
        mock_get.return_value["workbench_config_version"] = version
        result = get_conversation_history_service(110, "user-1")[0]
        assert result["workbench_config"] == config
        assert result["workbench_config_version"] == version


def test_legacy_history_has_no_workbench_config_and_version_zero(mocker):
    mocker.patch(
        "management.services.conversation.service.get_conversation_history",
        return_value={
            "conversation_id": 110, "create_time": "2026-09-08",
            "message_records": [], "search_records": [], "image_records": [],
        },
    )
    result = get_conversation_history_service(110, "user-1")[0]
    assert result["workbench_config"] is None
    assert result["workbench_config_version"] == 0


class TestGetConversationHistoryServiceEdgeCases(unittest.TestCase):
    """Test edge cases for get_conversation_history_service."""

    @patch('management.services.conversation.service.get_conversation_history')
    def test_empty_history_returns_empty_list(self, mock_get):
        """Should return list with conversation info even when message_records is empty."""
        mock_get.return_value = {
            "conversation_id": 123,
            "create_time": "2023-01-01",
            "message_records": [],
            "search_records": [],
            "image_records": []
        }
        from management.services.conversation.service import get_conversation_history_service
        result = get_conversation_history_service(123, "user-1")
        # Returns list with conversation data even if no messages
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["conversation_id"], "123")
        self.assertEqual(result[0]["message"], [])

    @patch('management.services.conversation.service.get_conversation_history')
    def test_with_search_records(self, mock_get):
        """Should properly group search records by unit_id and message_id."""
        mock_get.return_value = {
            "conversation_id": 123,
            "create_time": "2023-01-01",
            "message_records": [
                {"message_id": 2, "role": "assistant", "message_content": "Answer",
                 "units": [{"unit_id": 10, "unit_type": "final_answer", "unit_content": "Answer", "unit_index": 0}],
                 "opinion_flag": None}
            ],
            "search_records": [
                {"unit_id": 10, "message_id": 2, "source_title": "Doc 1", "source_content": "Content",
                 "source_type": "web", "source_location": "http://x.com", "published_date": "2023-01-01",
                 "score_overall": 0.9, "score_accuracy": 0.8, "score_semantic": 0.7,
                 "retrieval_highlight_terms": ["Content"],
                 "cite_index": 1, "search_type": "aidp_search", "tool_sign": "j",
                 "aidp_metadata": {"section": 0, "enabled": False, "tags": [0, False]},
                 "aidp_source_reference": {"chunk_id": "chunk-first"}},
                {"unit_id": 10, "message_id": 2, "source_title": "Doc 1", "source_content": "Second content",
                 "source_type": "file", "source_location": "", "published_date": None,
                 "score_overall": 0.8, "score_accuracy": None, "score_semantic": None,
                 "cite_index": 2, "search_type": "aidp_search", "tool_sign": "j",
                 "aidp_metadata": {"section": 1, "standards": {"code": {"level": "E"}}},
                 "aidp_source_reference": {"chunk_id": "chunk-second"}},
            ],
            "image_records": []
        }
        from management.services.conversation.service import get_conversation_history_service
        result = get_conversation_history_service(123, "user-1")

        # Check search is grouped by message
        msg = result[0]["message"][0]
        self.assertIn("search", msg)
        self.assertEqual(len(msg["search"]), 2)
        self.assertEqual(msg["search"][0]["title"], "Doc 1")
        self.assertEqual(msg["search"][0]["score_details"]["metadata"], {"section": 0, "enabled": False, "tags": [0, False]})
        self.assertEqual(msg["search"][1]["score_details"]["metadata"], {"section": 1, "standards": {"code": {"level": "E"}}})
        self.assertEqual([source["score_details"]["chunk_id"] for source in msg["search"]], ["chunk-first", "chunk-second"])
        self.assertEqual(
            msg["search"][0]["score_details"]["retrieval_highlight_terms"],
            ["Content"],
        )

        # Check searchByUnitId
        self.assertIn("searchByUnitId", msg)
        self.assertIn("10", msg["searchByUnitId"])

    @patch('management.services.conversation.service.get_conversation_history')
    def test_with_image_records(self, mock_get):
        """Should properly handle image records."""
        mock_get.return_value = {
            "conversation_id": 123,
            "create_time": "2023-01-01",
            "message_records": [
                {"message_id": 2, "role": "assistant", "message_content": "Answer",
                 "units": [], "opinion_flag": None}
            ],
            "search_records": [],
            "image_records": [
                {"message_id": 2, "image_url": "http://x.com/img1.jpg"},
                {"message_id": 2, "image_url": "http://x.com/img2.jpg"}
            ]
        }
        from management.services.conversation.service import get_conversation_history_service
        result = get_conversation_history_service(123, "user-1")

        msg = result[0]["message"][0]
        self.assertIn("picture", msg)
        self.assertEqual(len(msg["picture"]), 2)

    @patch('management.services.conversation.service.get_conversation_history')
    def test_with_search_content_placeholder(self, mock_get):
        """Should convert search_content_placeholder units correctly."""
        mock_get.return_value = {
            "conversation_id": 123,
            "create_time": "2023-01-01",
            "message_records": [
                {"message_id": 2, "role": "assistant", "message_content": "Answer",
                 "units": [{"unit_id": 10, "unit_type": "search_content_placeholder",
                           "unit_content": "old content", "unit_index": 0}],
                 "opinion_flag": None}
            ],
            "search_records": [],
            "image_records": []
        }
        from management.services.conversation.service import get_conversation_history_service
        result = get_conversation_history_service(123, "user-1")

        msg = result[0]["message"][0]
        # Find the placeholder unit
        placeholder_unit = next((u for u in msg["message"] if u["type"] == "search_content_placeholder"), None)
        self.assertIsNotNone(placeholder_unit)
        content = json.loads(placeholder_unit["content"])
        self.assertTrue(content["placeholder"])
        self.assertEqual(content["unit_id"], 10)

    @patch('management.services.conversation.service.get_conversation_history')
    def test_with_string_published_date(self, mock_get):
        """Should handle string published_date in search records."""
        mock_get.return_value = {
            "conversation_id": 123,
            "create_time": "2023-01-01",
            "message_records": [
                {"message_id": 2, "role": "assistant", "message_content": "Answer",
                 "units": [{"unit_id": 10, "unit_type": "final_answer", "unit_content": "Answer", "unit_index": 0}],
                 "opinion_flag": None}
            ],
            "search_records": [
                {"unit_id": 10, "message_id": 2, "source_title": "Doc", "source_content": "Content",
                 "source_type": "web", "source_location": "http://x.com", "published_date": "2023-06-15",
                 "score_overall": 0.9, "score_accuracy": None, "score_semantic": None,
                 "cite_index": 1, "search_type": "web", "tool_sign": "search"}
            ],
            "image_records": []
        }
        from management.services.conversation.service import get_conversation_history_service
        result = get_conversation_history_service(123, "user-1")

        msg = result[0]["message"][0]
        search = msg["search"][0]
        self.assertEqual(search["published_date"], "2023-06-15")

    @patch('management.services.conversation.service.get_conversation_history')
    def test_includes_streaming_message(self, mock_get):
        """Should include streaming_message in result."""
        mock_get.return_value = {
            "conversation_id": 123,
            "create_time": "2023-01-01",
            "message_records": [
                {"message_id": 1, "message_index": 0, "role": "user", "status": "completed",
                 "message_content": "Hi", "units": [], "opinion_flag": None},
                {"message_id": 2, "message_index": 1, "role": "assistant", "status": "streaming",
                 "message_content": "Thinking...", "units": [{"unit_id": 10, "unit_type": "think", "unit_content": "...", "unit_index": 0}],
                 "opinion_flag": None}
            ],
            "search_records": [],
            "image_records": []
        }
        from management.services.conversation.service import get_conversation_history_service
        result = get_conversation_history_service(123, "user-1")

        self.assertIn("streaming_message", result[0])
        self.assertEqual(result[0]["streaming_message"]["message_id"], 2)
        self.assertEqual(result[0]["streaming_message"]["status"], "streaming")

    @patch('management.services.conversation.service.get_conversation_history')
    def test_user_message_with_minio_files(self, mock_get):
        """Should include minio_files in user messages."""
        mock_get.return_value = {
            "conversation_id": 123,
            "create_time": "2023-01-01",
            "message_records": [
                {"message_id": 1, "role": "user", "message_content": "Hi", "units": [],
                 "minio_files": ["file1.pdf"], "opinion_flag": None}
            ],
            "search_records": [],
            "image_records": []
        }
        from management.services.conversation.service import get_conversation_history_service
        result = get_conversation_history_service(123, "user-1")

        msg = result[0]["message"][0]
        self.assertIn("minio_files", msg)
        self.assertEqual(msg["minio_files"], ["file1.pdf"])

    @patch('management.services.conversation.service.get_conversation_history')
    def test_assistant_message_with_minio_files(self, mock_get):
        """Should include minio_files in assistant messages."""
        mock_get.return_value = {
            "conversation_id": 123,
            "create_time": "2023-01-01",
            "message_records": [
                {"message_id": 2, "role": "assistant", "message_content": "Answer", "units": [],
                 "opinion_flag": None, "minio_files": ["output.docx"]}
            ],
            "search_records": [],
            "image_records": []
        }
        from management.services.conversation.service import get_conversation_history_service
        result = get_conversation_history_service(123, "user-1")

        msg = result[0]["message"][0]
        self.assertIn("minio_files", msg)
        self.assertEqual(msg["minio_files"], ["output.docx"])


class TestGetSourcesServiceEdgeCases(unittest.TestCase):
    """Test edge cases for get_sources_service."""

    @patch('management.services.conversation.service.get_conversation')
    def test_conversation_not_found_returns_404(self, mock_get_conv):
        """Should return 404 when conversation doesn't exist."""
        mock_get_conv.return_value = None
        from management.services.conversation.service import get_sources_service
        result = get_sources_service(123, None, user_id="user-1")
        self.assertEqual(result["code"], 404)
        self.assertIn("Conversation 123", result["message"])

    @patch('management.services.conversation.service.get_source_images_by_conversation')
    @patch('management.services.conversation.service.get_conversation')
    def test_get_images_by_conversation(self, mock_get_conv, mock_get_images):
        """Should get images by conversation_id."""
        mock_get_conv.return_value = {"conversation_id": 123}
        mock_get_images.return_value = [
            {"message_id": 1, "image_url": "http://x.com/img1.jpg"},
            {"message_id": 2, "image_url": "http://x.com/img2.jpg"}
        ]
        from management.services.conversation.service import get_sources_service
        result = get_sources_service(123, None, source_type="image", user_id="user-1")
        self.assertEqual(result["code"], 0)
        self.assertEqual(len(result["data"]["images"]), 2)

    @patch('management.services.conversation.service.get_source_searches_by_conversation')
    @patch('management.services.conversation.service.get_conversation')
    def test_get_searches_by_conversation_includes_message_id(self, mock_get_conv, mock_get_searches):
        """Should include message_id in search items when querying by conversation."""
        mock_get_conv.return_value = {"conversation_id": 123}
        mock_get_searches.return_value = [
            {"message_id": 1, "source_title": "Doc", "source_content": "Content",
             "source_type": "web", "source_location": "http://x.com",
             "published_date": datetime(2023, 1, 1), "score_overall": 0.9,
             "score_accuracy": None, "score_semantic": None}
        ]
        from management.services.conversation.service import get_sources_service
        result = get_sources_service(123, None, source_type="search", user_id="user-1")

        search_item = result["data"]["searches"][0]
        self.assertIn("message_id", search_item)
        self.assertEqual(search_item["message_id"], 1)

    @patch('management.services.conversation.service.get_conversation')
    @patch('management.services.conversation.service.get_source_searches_by_conversation')
    @patch('management.services.conversation.service.get_source_images_by_conversation')
    def test_no_message_id_uses_conversation_id(self, mock_get_images, mock_get_searches, mock_get_conv):
        """When message_id is None but conversation_id is provided."""
        mock_get_conv.return_value = {"conversation_id": 123}
        mock_get_images.return_value = []
        mock_get_searches.return_value = []
        from management.services.conversation.service import get_sources_service
        # Just ensure it doesn't raise
        result = get_sources_service(conversation_id=123, message_id=None, source_type="all", user_id="user-1")
        self.assertEqual(result["code"], 0)

    @patch('management.services.conversation.service.get_source_searches_by_message')
    def test_get_sources_exception_handling(self, mock_get):
        """Should handle exceptions and return code 500."""
        mock_get.side_effect = Exception("DB error")
        from management.services.conversation.service import get_sources_service
        result = get_sources_service(None, 123, source_type="search", user_id="user-1")
        self.assertEqual(result["code"], 500)
        self.assertIn("DB error", result["message"])


class TestGenerateConversationTitleServiceEdgeCases(unittest.TestCase):
    """Test edge cases for generate_conversation_title_service."""

    @patch('management.services.conversation.service.get_conversation', return_value={"conversation_title": "New Conversation", "title_version": 0})
    @patch('management.services.conversation.service.update_conversation_title')
    @patch('management.services.conversation.service.call_llm_for_title')
    def test_title_generation_exception(self, mock_call_llm, mock_update_title, mock_read):
        """Should re-raise exception when title generation fails."""
        mock_call_llm.side_effect = Exception("LLM error")
        from management.services.conversation.service import generate_conversation_title_service
        import asyncio

        with self.assertRaises(Exception) as ctx:
            asyncio.run(generate_conversation_title_service(123, "test?", "user-1", "tenant-1"))
        self.assertIn("LLM error", str(ctx.exception))


class TestSaveSkillFilesToConversation(unittest.TestCase):
    """Test save_skill_files_to_conversation function."""

    def test_empty_file_list_returns_false(self):
        """Should return False when skill_file_uploads is empty."""
        from management.services.conversation.service import save_skill_files_to_conversation
        result = save_skill_files_to_conversation(123, [], "user-1")
        self.assertFalse(result)

    @patch('management.services.conversation.service.update_message_minio_files')
    @patch('management.services.conversation.service.get_latest_assistant_message_id')
    def test_no_assistant_message_returns_false(self, mock_get_msg_id, mock_update):
        """Should return False when no assistant message found."""
        mock_get_msg_id.return_value = None
        from management.services.conversation.service import save_skill_files_to_conversation
        result = save_skill_files_to_conversation(123, [{"name": "file.pdf"}], "user-1")
        self.assertFalse(result)
        mock_update.assert_not_called()

    @patch('management.services.conversation.service.update_message_minio_files')
    @patch('management.services.conversation.service.get_latest_assistant_message_id')
    def test_success_returns_true(self, mock_get_msg_id, mock_update):
        """Should return True on successful update."""
        mock_get_msg_id.return_value = 456
        mock_update.return_value = True
        from management.services.conversation.service import save_skill_files_to_conversation
        result = save_skill_files_to_conversation(123, [{"name": "file.pdf"}], "user-1")
        self.assertTrue(result)
        mock_update.assert_called_once_with(456, [{"name": "file.pdf"}])

    @patch('management.services.conversation.service.update_message_minio_files')
    @patch('management.services.conversation.service.get_latest_assistant_message_id')
    def test_exception_returns_false(self, mock_get_msg_id, mock_update):
        """Should return False when update raises exception."""
        mock_get_msg_id.return_value = 456
        mock_update.side_effect = Exception("DB error")
        from management.services.conversation.service import save_skill_files_to_conversation
        result = save_skill_files_to_conversation(123, [{"name": "file.pdf"}], "user-1")
        self.assertFalse(result)


def test_missing_message_raises_not_found_domain_error():
    import pytest
    from contracts.errors.exceptions import ConversationNotFoundError

    with patch('management.services.conversation.service.update_message_opinion', side_effect=ConversationNotFoundError('missing')):
        with pytest.raises(ConversationNotFoundError):
            update_message_opinion_service(123, "owner", "tenant")
    with patch('management.services.conversation.service.get_message_id_by_index', return_value=None):
        with pytest.raises(ConversationNotFoundError):
            asyncio.run(get_message_id_by_index_impl(123, 0))


def test_message_database_failure_preserves_unexpected_error():
    import pytest

    failure = RuntimeError("database unavailable")
    with patch('management.services.conversation.service.update_message_opinion', side_effect=failure):
        with pytest.raises(RuntimeError) as error:
            update_message_opinion_service(123, "owner", "tenant")
    assert error.value is failure


def test_branch_conversation_service_returns_repository_data():
    import pytest

    repository_result = {
        "conversation_id": 42,
        "conversation_title": "Original（分支）",
        "branched_message_count": 4,
    }
    with patch(
        'management.services.conversation.service.branch_conversation',
        return_value=repository_result,
    ) as mock_branch:
        result = branch_conversation_service(7, 2, "user-1")

    assert result == repository_result
    mock_branch.assert_called_once_with(7, 2, user_id="user-1")


def test_branch_conversation_service_rejects_non_positive_turn_index():
    import pytest

    with pytest.raises(ValueError, match="1-based turn number"):
        branch_conversation_service(7, 0, "user-1")


def test_branch_conversation_service_raises_not_found_for_missing_conversation():
    import pytest
    from contracts.errors.exceptions import ConversationNotFoundError

    with patch('management.services.conversation.service.branch_conversation', return_value=None):
        with pytest.raises(ConversationNotFoundError):
            branch_conversation_service(7, 2, "user-1")


def test_branch_conversation_service_wraps_repository_failure():
    import pytest

    with patch(
        'management.services.conversation.service.branch_conversation',
        side_effect=RuntimeError("database unavailable"),
    ):
        with pytest.raises(Exception, match="database unavailable"):
            branch_conversation_service(7, 2, "user-1")


@pytest.mark.parametrize("target", [
    {"source_message_id": 123},
    {"answer_index": 2},
    {"source_message_id": 123, "answer_index": 2},
])
def test_branch_conversation_service_forwards_selected_answer(target):
    with patch(
        "management.services.conversation.service.branch_conversation", return_value={"conversation_id": 42}
    ) as repo:
        assert branch_conversation_service(7, 2, "user-1", **target) == {"conversation_id": 42}
    repo.assert_called_once_with(7, 2, user_id="user-1", **target)


if __name__ == '__main__':
    unittest.main()


def test_saved_automation_user_keeps_provenance_and_runtime_pair():
    from contracts.conversation.messages import MessageSource
    from management.services.conversation import service

    request = AgentRequest(conversation_id=123, query="scheduled task", minio_files=None)
    request._message_source = MessageSource.AUTOMATION
    with patch.object(service, "append_conversation_user_message", return_value=(44, 6)) as append:
        service.save_conversation_user(request, "owner", "tenant")
    append.assert_called_once_with(123, "scheduled task", None, "owner", message_source=MessageSource.AUTOMATION)
    assert request._runtime_user_message_id == 44 and request._runtime_user_message_index == 6


def test_history_service_projects_old_jiuwen_answer_without_rewriting_user_or_stored_records():
    import copy
    import json
    from management.services.conversation import service

    raw = '<completed_action_history>PRIVATE</completed_action_history><final_answer>Clean link</final_answer>'
    envelope = {"schema_version": 1, "runtime_mode": "native_agent", "agent_core": "jiuwen",
                "type": "run_terminal", "status": "completed", "final_content": raw, "final_block_ids": ["b"]}
    history = {"conversation_id": 123, "create_time": "2026-10-20", "search_records": [], "image_records": [],
               "message_records": [
                   {"message_id": 1, "role": "user", "message_content": raw, "units": []},
                   {"message_id": 2, "role": "assistant", "message_content": raw, "opinion_flag": None,
                    "units": [{"unit_type": "run_terminal", "unit_content": json.dumps(envelope)}]},
               ]}
    original = copy.deepcopy(history)
    with patch.object(service, "get_conversation_history", return_value=history):
        result = service.get_conversation_history_service(123, "owner")[0]
    assert result["message"][0]["message"] == raw
    answer = result["message"][1]
    assert answer["status"] == "completed"
    assert next(u for u in answer["message"] if u["type"] == "final_answer")["content"] == "Clean link"
    assert "PRIVATE" not in json.dumps(answer)
    assert history == original
