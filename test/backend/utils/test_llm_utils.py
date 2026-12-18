# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import os
import sys
import types
import pytest
from unittest.mock import MagicMock, ANY
from pytest_mock import MockFixture

# Mock boto3 and other external dependencies before importing modules under test
boto3_mock = MagicMock()
sys.modules['boto3'] = boto3_mock

elasticsearch_mock = MagicMock()
sys.modules['elasticsearch'] = elasticsearch_mock

# Create placeholder nexent package hierarchy for patching
nexent_module = types.ModuleType("nexent")
_sdk_nexent_path = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "../../../sdk/nexent")
)
nexent_module.__path__ = [_sdk_nexent_path]
sys.modules['nexent'] = nexent_module

sys.modules['nexent.monitor'] = types.ModuleType('nexent.monitor')
sys.modules['nexent.monitor'].set_monitoring_context = MagicMock()
sys.modules['nexent.monitor'].set_monitoring_operation = MagicMock()

storage_pkg = types.ModuleType("nexent.storage")
storage_pkg.__path__ = []
sys.modules['nexent.storage'] = storage_pkg
nexent_module.storage = storage_pkg

storage_client_factory_module = types.ModuleType("nexent.storage.storage_client_factory")
sys.modules['nexent.storage.storage_client_factory'] = storage_client_factory_module
storage_pkg.storage_client_factory = storage_client_factory_module
storage_client_factory_module.create_storage_client_from_config = MagicMock()


class _FakeMinIOStorageConfig:  # pylint: disable=too-few-public-methods
    def __init__(self, *args, **kwargs):
        pass

    def validate(self):
        return None


storage_client_factory_module.MinIOStorageConfig = _FakeMinIOStorageConfig

minio_config_module = types.ModuleType("nexent.storage.minio_config")
sys.modules['nexent.storage.minio_config'] = minio_config_module
storage_pkg.minio_config = minio_config_module
minio_config_module.MinIOStorageConfig = _FakeMinIOStorageConfig

vector_db_pkg = types.ModuleType("nexent.vector_database")
vector_db_pkg.__path__ = []
sys.modules['nexent.vector_database'] = vector_db_pkg
nexent_module.vector_database = vector_db_pkg

vector_db_es_module = types.ModuleType("nexent.vector_database.elasticsearch_core")
sys.modules['nexent.vector_database.elasticsearch_core'] = vector_db_es_module
vector_db_pkg.elasticsearch_core = vector_db_es_module
vector_db_es_module.ElasticSearchCore = MagicMock()
vector_db_es_module.Elasticsearch = MagicMock()

monitor_module = types.ModuleType("nexent.monitor")
monitor_module.set_monitoring_context = MagicMock()
monitor_module.set_monitoring_operation = MagicMock()
sys.modules['nexent.monitor'] = monitor_module
nexent_module.monitor = monitor_module

# Stub nexent.core.utils.observer MessageObserver used by llm_utils
observer_mod = types.ModuleType("nexent.core.utils.observer")


def _make_message_observer(*a, **k):
    return types.SimpleNamespace(
        add_model_new_token=lambda t: None,
        add_model_reasoning_content=lambda r: None,
        flush_remaining_tokens=lambda: None,
    )


observer_mod.MessageObserver = _make_message_observer
observer_mod.ProcessType = types.SimpleNamespace(MODEL_OUTPUT_CODE=types.SimpleNamespace(value="model_output_code"),
                                                 MODEL_OUTPUT_THINKING=types.SimpleNamespace(
                                                     value="model_output_thinking"))
sys.modules["nexent.core.utils.observer"] = observer_mod

# Minimal nexent.core.models.OpenAIModel stub to satisfy imports (tests will patch behavior)
models_mod = types.ModuleType("nexent.core.models")
models_mod.__path__ = [os.path.join(_sdk_nexent_path, "core", "models")]


class _SimpleOpenAIModel:
    def __init__(self, *a, **k):
        self.client = MagicMock()
        self.model_id = k.get("model_id", "")

    def _prepare_completion_kwargs(self, *a, **k):
        return {}


models_mod.OpenAIModel = _SimpleOpenAIModel
sys.modules["nexent.core.models"] = models_mod

# Stub the gateway bridge modules so importing model_gateway_service via
# llm_utils does not pull the real gateway registry (heavy + vendor imports).
nexent_core_pkg = types.ModuleType("nexent.core")
nexent_core_pkg.__path__ = [os.path.join(_sdk_nexent_path, "core")]
sys.modules["nexent.core"] = nexent_core_pkg
# Stub nexent.core.agents.contracts.config: backend/contracts/agent/requests.py (reached via
# infrastructure.rdb.model_records) imports AgentVerificationConfig/ToolConfig from
# it at module level, and the empty __path__ above blocks the real SDK package.
agents_pkg = types.ModuleType("nexent.core.agents")
agents_pkg.__path__ = []
sys.modules["nexent.core.agents"] = agents_pkg
nexent_core_pkg.agents = agents_pkg
agent_model_mod = types.ModuleType("nexent.core.agents.contracts.config")


class _StubAgentVerificationConfig:  # pylint: disable=too-few-public-methods
    def __init__(self, *args, **kwargs):
        pass


class _StubToolConfig:  # pylint: disable=too-few-public-methods
    def __init__(self, *args, **kwargs):
        pass


agent_model_mod.AgentVerificationConfig = _StubAgentVerificationConfig
agent_model_mod.ToolConfig = _StubToolConfig
sys.modules["nexent.core.agents.contracts.config"] = agent_model_mod
agents_pkg.agent_model = agent_model_mod
gateway_mod = types.ModuleType("nexent.core.gateway")
for _name in ("EmbeddingContext", "LLMContext", "LongContextLLMContext", "ModelContext", "VLMContext", "get_gateway"):
    setattr(gateway_mod, _name, MagicMock(name=f"nexent.core.gateway.{_name}"))
sys.modules["nexent.core.gateway"] = gateway_mod
nexent_core_pkg.gateway = gateway_mod
registry_mod = types.ModuleType("nexent.core.gateway.registry")
registry_mod.get_registry = MagicMock(name="nexent.core.gateway.registry.get_registry")
sys.modules["nexent.core.gateway.registry"] = registry_mod
gateway_mod.registry = registry_mod
# ``from nexent import MessageObserver`` at model_gateway_service import time.
nexent_module.MessageObserver = observer_mod.MessageObserver

# Ensure infrastructure.rdb.client modules exist before patching
import infrastructure.rdb.client
import infrastructure.rdb.client

from importlib.machinery import ModuleSpec as _SDKModuleSpec
from pathlib import Path as _SDKPath
for _package in ("nexent", "nexent.core", "nexent.core.agents", "nexent.core.models", "nexent.core.agents.contracts"):
    if _package in sys.modules:
        sys.modules[_package].__path__ = [str(_SDKPath(__file__).resolve().parents[3] / "sdk" / _package.replace(".", "/"))]
        sys.modules[_package].__spec__ = _SDKModuleSpec(_package, loader=None, is_package=True)
        sys.modules[_package].__package__ = _package

from management.services.model.invocation import call_llm_for_system_prompt, _process_thinking_tokens


class TestCallLLMForSystemPrompt:
    def test_call_llm_for_system_prompt_success(self, mocker: MockFixture):
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_model_config = {
            "base_url": "http://example.com",
            "api_key": "fake-key",
            "model_factory": "qwen",
        }
        mock_get_model_by_id.return_value = mock_model_config

        mock_llm_instance = mock_adapter.return_value
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Generated prompt"

        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.return_value = [mock_chunk]
        mock_llm_instance._prepare_completion_kwargs.return_value = {}

        result = call_llm_for_system_prompt(
            1,
            "user prompt",
            "system prompt",
        )

        assert result == "Generated prompt"
        mock_get_model_by_id.assert_called_once_with(
            model_id=1,
            tenant_id=None,
        )
        mock_adapter.assert_called_once_with(
            mock_model_config,
            None,
            temperature=0.3,
            top_p=0.95,
            display_name=None,
            timeout_seconds=None,
        )

    def test_call_llm_for_system_prompt_removes_prepared_stream(self, mocker: MockFixture):
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {
            "base_url": "http://example.com",
            "api_key": "fake-key",
            "model_factory": "qwen",
        }

        mock_llm_instance = mock_adapter.return_value
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Generated prompt"
        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.return_value = [mock_chunk]
        mock_llm_instance._prepare_completion_kwargs.return_value = {
            "stream": False,
            "temperature": 0.3,
        }

        result = call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert result == "Generated prompt"
        mock_llm_instance.client.chat.completions.create.assert_called_once_with(
            stream=True,
            temperature=0.3,
        )

    def test_call_llm_for_system_prompt_exception(self, mocker: MockFixture):
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_model_config = {
            "base_url": "http://example.com",
            "api_key": "fake-key",
        }
        mock_get_model_by_id.return_value = mock_model_config

        mock_llm_instance = mock_adapter.return_value
        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.side_effect = Exception("LLM error")
        mock_llm_instance._prepare_completion_kwargs.return_value = {}

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(
                1,
                "user prompt",
                "system prompt",
            )

        # Verify AppException is raised with correct error code for unmapped errors
        assert exc_info.value.error_code == ErrorCode.MODEL_PROMPT_GENERATION_FAILED


class TestProcessThinkingTokens:
    def test_process_thinking_tokens_normal_token(self):
        token_join = []
        callback_calls = []

        def mock_callback(text):
            callback_calls.append(text)

        is_thinking = _process_thinking_tokens("Hello", False, token_join, mock_callback)

        assert is_thinking is False
        assert token_join == ["Hello"]
        assert callback_calls == ["Hello"]

    def test_process_thinking_tokens_start_thinking(self):
        token_join = []
        callback_calls = []

        def mock_callback(text):
            callback_calls.append(text)

        is_thinking = _process_thinking_tokens("<think>", False, token_join, mock_callback)

        assert is_thinking is True
        assert token_join == []
        assert callback_calls == []

    def test_process_thinking_tokens_content_while_thinking(self):
        token_join = ["Hello"]
        callback_calls = []

        def mock_callback(text):
            callback_calls.append(text)

        is_thinking = _process_thinking_tokens(
            "thinking content",
            True,
            token_join,
            mock_callback,
        )

        assert is_thinking is True
        assert token_join == ["Hello"]
        assert callback_calls == []

    def test_process_thinking_tokens_end_thinking(self):
        token_join = ["Hello"]
        callback_calls = []

        def mock_callback(text):
            callback_calls.append(text)

        is_thinking = _process_thinking_tokens("</think>", True, token_join, mock_callback)

        assert is_thinking is False
        assert token_join == ["Hello"]
        assert callback_calls == []

    def test_process_thinking_tokens_content_after_thinking(self):
        token_join = ["Hello"]
        callback_calls = []

        def mock_callback(text):
            callback_calls.append(text)

        is_thinking = _process_thinking_tokens("World", False, token_join, mock_callback)

        assert is_thinking is False
        assert token_join == ["Hello", "World"]
        assert callback_calls == ["HelloWorld"]

    def test_process_thinking_tokens_complete_flow(self):
        token_join = []
        callback_calls = []

        def mock_callback(text):
            callback_calls.append(text)

        is_thinking = _process_thinking_tokens("Start ", False, token_join, mock_callback)
        assert is_thinking is False

        is_thinking = _process_thinking_tokens("<think>", False, token_join, mock_callback)
        assert is_thinking is True

        is_thinking = _process_thinking_tokens("thinking", True, token_join, mock_callback)
        assert is_thinking is True

        is_thinking = _process_thinking_tokens(" more", True, token_join, mock_callback)
        assert is_thinking is True

        is_thinking = _process_thinking_tokens("</think>", True, token_join, mock_callback)
        assert is_thinking is False

        is_thinking = _process_thinking_tokens(" End", False, token_join, mock_callback)
        assert is_thinking is False

        assert token_join == ["Start ", " End"]
        assert callback_calls == ["Start ", "Start  End"]

    def test_process_thinking_tokens_no_callback(self):
        token_join = []

        is_thinking = _process_thinking_tokens("Hello", False, token_join, None)

        assert is_thinking is False
        assert token_join == ["Hello"]

    def test_process_thinking_tokens_empty_token(self):
        token_join = []
        callback_calls = []

        def mock_callback(text):
            callback_calls.append(text)

        is_thinking = _process_thinking_tokens("", False, token_join, mock_callback)

        assert is_thinking is False
        assert token_join == []
        assert callback_calls == []

    def test_process_thinking_tokens_end_tag_without_starting(self):
        """Test end tag when never in thinking mode - should clear token_join"""
        token_join = ["Some", "content"]
        callback_calls = []

        def mock_callback(text):
            callback_calls.append(text)

        is_thinking = _process_thinking_tokens("</think>", False, token_join, mock_callback)

        assert is_thinking is False
        assert token_join == []
        assert callback_calls == [""]

    def test_process_thinking_tokens_end_tag_without_starting_no_callback(self):
        """Test end tag when never in thinking mode without callback"""
        token_join = ["Some", "content"]

        is_thinking = _process_thinking_tokens("</think>", False, token_join, None)

        assert is_thinking is False
        assert token_join == []

    def test_process_thinking_tokens_end_tag_with_content_after(self):
        """Test end tag followed by content in the same token"""
        token_join = ["Hello"]
        callback_calls = []

        def mock_callback(text):
            callback_calls.append(text)

        is_thinking = _process_thinking_tokens("</think>World", True, token_join, mock_callback)

        assert is_thinking is False
        assert token_join == ["Hello", "World"]
        assert callback_calls == ["HelloWorld"]

    def test_process_thinking_tokens_start_tag_with_content_after(self):
        """Test start tag followed by content in the same token"""
        token_join = ["Hello"]
        callback_calls = []

        def mock_callback(text):
            callback_calls.append(text)

        is_thinking = _process_thinking_tokens("<think>thinking", False, token_join, mock_callback)

        assert is_thinking is True
        assert token_join == ["Hello"]
        assert callback_calls == []

    def test_process_thinking_tokens_both_tags_in_same_token(self):
        """Test both start and end tags in the same token"""
        token_join = ["Hello"]
        callback_calls = []

        def mock_callback(text):
            callback_calls.append(text)

        # When both tags are in the same token, end tag is processed first
        # End tag clears token_join (since is_thinking=False), sets is_thinking=False,
        # new_token becomes "World" (content after </think>)
        # Then start tag check happens on "World", no match, so is_thinking stays False
        # Then is_thinking check returns False, so "World" is added to token_join
        is_thinking = _process_thinking_tokens(
            "<think>thinking</think>World",
            False,
            token_join,
            mock_callback,
        )

        # After processing end tag: token_join cleared, is_thinking=False, new_token="World"
        # Start tag check on "World": no match, is_thinking stays False
        # Then "World" is added to token_join
        # Note: When end tag clears token_join, callback("") is called, but empty string is not added to token_join
        assert is_thinking is False
        assert token_join == ["World"]
        assert callback_calls == ["", "World"]

    def test_process_thinking_tokens_new_token_empty_after_processing(self):
        """Test when new_token becomes empty after processing tags"""
        token_join = ["Hello"]
        callback_calls = []

        def mock_callback(text):
            callback_calls.append(text)

        # End tag with no content after
        is_thinking = _process_thinking_tokens("</think>", True, token_join, mock_callback)

        assert is_thinking is False
        assert token_join == ["Hello"]
        assert callback_calls == []


class TestAdditionalLLMUtilsTests:
    def test_process_thinking_tokens_append_and_callback(self):
        token_join = []
        calls = []

        def cb(text):
            calls.append(text)

        is_thinking = _process_thinking_tokens("Hello", False, token_join, cb)
        assert is_thinking is False
        assert token_join == ["Hello"]
        assert calls == ["Hello"]

    def test_process_thinking_tokens_start_tag(self):
        token_join = []
        calls = []

        def cb(text):
            calls.append(text)

        is_thinking = _process_thinking_tokens("<think>inner", False, token_join, cb)
        assert is_thinking is True
        # start tag should not append to token_join
        assert token_join == []
        assert calls == []

    def test_process_thinking_tokens_is_thinking_without_end(self):
        token_join = ["x"]
        # when already thinking and token does NOT contain end tag, should remain thinking
        is_thinking = _process_thinking_tokens("still thinking", True, token_join, None)
        assert is_thinking is True
        assert token_join == ["x"]

    def test_process_thinking_tokens_is_thinking_with_end(self):
        token_join = ["x"]
        # when already thinking and token contains end tag, should return False (stop thinking)
        is_thinking = _process_thinking_tokens("</think>done", True, token_join, None)
        assert is_thinking is False
        # token_join is not modified by the function in this code path
        assert token_join == ["x", "done"]

    def test_process_thinking_tokens_empty_token_with_callback(self):
        token_join = []
        calls = []

        def cb(text):
            calls.append(text)

        is_thinking = _process_thinking_tokens("", False, token_join, cb)
        # empty string is appended and callback is invoked with the joined token list
        assert is_thinking is False
        assert token_join == []
        assert calls == []

    def test_call_llm_for_system_prompt_skips_none_tokens_and_joins(self, mocker: MockFixture):
        # Setup model config and gateway adapter behavior
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://x", "api_key": "k"}

        mock_instance = mock_adapter.return_value
        # chunk1: None content (should be skipped), chunk2: actual content
        chunk1 = MagicMock()
        chunk1.choices = [MagicMock()]
        chunk1.choices[0].delta.content = None

        chunk2 = MagicMock()
        chunk2.choices = [MagicMock()]
        chunk2.choices[0].delta.content = "OK"

        mock_instance.client = MagicMock()
        mock_instance.client.chat.completions.create.return_value = [chunk1, chunk2]
        mock_instance._prepare_completion_kwargs.return_value = {}

        res = call_llm_for_system_prompt(1, "u", "s")
        assert res == "OK"
        # Ensure the gateway adapter was constructed with expected args
        mock_adapter.assert_called_once()

    def test_call_llm_for_system_prompt_generator_like_response(self, mocker: MockFixture):
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://y", "api_key": "k2"}

        mock_instance = mock_adapter.return_value

        # Provide an object that is iterable (generator-like)
        def gen():
            for txt in ("A", "B", None, "C"):
                ch = MagicMock()
                ch.choices = [MagicMock()]
                ch.choices[0].delta.content = txt
                yield ch

        mock_instance.client = MagicMock()
        mock_instance.client.chat.completions.create.return_value = gen()
        mock_instance._prepare_completion_kwargs.return_value = {}

        res = call_llm_for_system_prompt(2, "u2", "s2")
        assert res == "ABC"

    def test_call_llm_for_system_prompt_skips_chunk_without_choices(self, mocker: MockFixture):
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://y", "api_key": "k2"}

        mock_instance = mock_adapter.return_value

        empty_chunk = MagicMock()
        empty_chunk.choices = []

        valid_chunk = MagicMock()
        valid_chunk.choices = [MagicMock()]
        valid_chunk.choices[0].delta.content = "OK"

        mock_instance.client = MagicMock()
        mock_instance.client.chat.completions.create.return_value = [empty_chunk, valid_chunk]
        mock_instance._prepare_completion_kwargs.return_value = {}

        res = call_llm_for_system_prompt(2, "u2", "s2")
        assert res == "OK"

    def test_call_llm_for_system_prompt_with_callback(self, mocker: MockFixture):
        """Test call_llm_for_system_prompt with callback"""
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://example.com", "api_key": "fake-key"}

        mock_llm_instance = mock_adapter.return_value
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Generated prompt"

        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.return_value = [mock_chunk]
        mock_llm_instance._prepare_completion_kwargs.return_value = {}

        callback_calls = []

        def mock_callback(text):
            callback_calls.append(text)

        result = call_llm_for_system_prompt(
            1,
            "user prompt",
            "system prompt",
            callback=mock_callback,
        )

        assert result == "Generated prompt"
        assert len(callback_calls) == 1
        assert callback_calls[0] == "Generated prompt"

    def test_call_llm_for_system_prompt_with_reasoning_content(self, mocker: MockFixture):
        """Test call_llm_for_system_prompt with reasoning_content"""
        mock_logger = mocker.patch('management.services.model.invocation.logger')
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://example.com", "api_key": "fake-key"}

        mock_llm_instance = mock_adapter.return_value
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Generated prompt"
        mock_chunk.choices[0].delta.reasoning = None
        mock_chunk.choices[0].delta.reasoning_content = "Some reasoning"

        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.return_value = [mock_chunk]
        mock_llm_instance._prepare_completion_kwargs.return_value = {}

        result = call_llm_for_system_prompt(
            1,
            "user prompt",
            "system prompt",
        )

        assert result == "Generated prompt"
        mock_logger.debug.assert_any_call(
            "Received reasoning_content (metadata only, not filtering content)"
        )

    def test_call_llm_for_system_prompt_with_reasoning(self, mocker: MockFixture):
        """Test call_llm_for_system_prompt with the alternate reasoning field."""
        mock_logger = mocker.patch('management.services.model.invocation.logger')
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://example.com", "api_key": "fake-key"}

        mock_llm_instance = mock_adapter.return_value
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Generated prompt"
        mock_chunk.choices[0].delta.reasoning = "Some reasoning"
        mock_chunk.choices[0].delta.reasoning_content = None

        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.return_value = [mock_chunk]
        mock_llm_instance._prepare_completion_kwargs.return_value = {}

        result = call_llm_for_system_prompt(
            1,
            "user prompt",
            "system prompt",
        )

        assert result == "Generated prompt"
        mock_logger.debug.assert_any_call(
            "Received reasoning_content (metadata only, not filtering content)"
        )

    def test_call_llm_for_system_prompt_multiple_chunks(self, mocker: MockFixture):
        """Test call_llm_for_system_prompt with multiple chunks"""
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://example.com", "api_key": "fake-key"}

        mock_llm_instance = mock_adapter.return_value
        mock_chunk1 = MagicMock()
        mock_chunk1.choices = [MagicMock()]
        mock_chunk1.choices[0].delta.content = "Generated "
        mock_chunk1.choices[0].delta.reasoning_content = None

        mock_chunk2 = MagicMock()
        mock_chunk2.choices = [MagicMock()]
        mock_chunk2.choices[0].delta.content = "prompt"
        mock_chunk2.choices[0].delta.reasoning_content = None

        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.return_value = [mock_chunk1, mock_chunk2]
        mock_llm_instance._prepare_completion_kwargs.return_value = {}

        result = call_llm_for_system_prompt(
            1,
            "user prompt",
            "system prompt",
        )

        assert result == "Generated prompt"

    def test_call_llm_for_system_prompt_with_none_content(self, mocker: MockFixture):
        """Test call_llm_for_system_prompt with delta.content as None"""
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://example.com", "api_key": "fake-key"}

        mock_llm_instance = mock_adapter.return_value
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = None
        mock_chunk.choices[0].delta.reasoning_content = "Some reasoning"

        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.return_value = [mock_chunk]
        mock_llm_instance._prepare_completion_kwargs.return_value = {}

        result = call_llm_for_system_prompt(
            1,
            "user prompt",
            "system prompt",
        )

        assert result == ""

    def test_call_llm_for_system_prompt_skips_empty_choices_chunk(self, mocker: MockFixture):
        """Test call_llm_for_system_prompt skips chunks with empty choices."""
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://example.com", "api_key": "fake-key"}

        mock_llm_instance = mock_adapter.return_value

        empty_chunk = MagicMock()
        empty_chunk.choices = []

        valid_chunk = MagicMock()
        valid_chunk.choices = [MagicMock()]
        valid_chunk.choices[0].delta.content = "Generated prompt"
        valid_chunk.choices[0].delta.reasoning_content = None

        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.return_value = [empty_chunk, valid_chunk]
        mock_llm_instance._prepare_completion_kwargs.return_value = {}

        result = call_llm_for_system_prompt(
            1,
            "user prompt",
            "system prompt",
        )

        assert result == "Generated prompt"

    def test_call_llm_for_system_prompt_with_thinking_tags(self, mocker: MockFixture):
        """Test call_llm_for_system_prompt with thinking tags"""
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://example.com", "api_key": "fake-key"}

        mock_llm_instance = mock_adapter.return_value
        mock_chunk1 = MagicMock()
        mock_chunk1.choices = [MagicMock()]
        mock_chunk1.choices[0].delta.content = "Start "
        mock_chunk1.choices[0].delta.reasoning_content = None

        mock_chunk2 = MagicMock()
        mock_chunk2.choices = [MagicMock()]
        mock_chunk2.choices[0].delta.content = "<think>thinking</think>"
        mock_chunk2.choices[0].delta.reasoning_content = None

        mock_chunk3 = MagicMock()
        mock_chunk3.choices = [MagicMock()]
        mock_chunk3.choices[0].delta.content = " End"
        mock_chunk3.choices[0].delta.reasoning_content = None

        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.return_value = [
            mock_chunk1,
            mock_chunk2,
            mock_chunk3,
        ]
        mock_llm_instance._prepare_completion_kwargs.return_value = {}

        result = call_llm_for_system_prompt(
            1,
            "user prompt",
            "system prompt",
        )

        # chunk1: "Start " -> added to token_join
        # chunk2: "<think>thinking</think>" ->
        #   end tag clears token_join (since is_thinking=False), new_token becomes ""
        # chunk3: " End" -> added to token_join
        # Final result should be " End" (chunk1 content was cleared by chunk2's end tag)
        assert result == " End"

    def test_call_llm_for_system_prompt_empty_result_with_tokens(self, mocker: MockFixture):
        """Test call_llm_for_system_prompt with empty result but processed tokens"""
        mock_logger = mocker.patch('management.services.model.invocation.logger')
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://example.com", "api_key": "fake-key"}

        mock_llm_instance = mock_adapter.return_value
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        # Content that will be filtered out by thinking tags
        mock_chunk.choices[0].delta.content = "<think>all content</think>"
        mock_chunk.choices[0].delta.reasoning_content = None

        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.return_value = [mock_chunk]
        mock_llm_instance._prepare_completion_kwargs.return_value = {}

        result = call_llm_for_system_prompt(
            1,
            "user prompt",
            "system prompt",
        )

        assert result == ""
        # Verify warning was logged
        mock_logger.warning.assert_called_once()
        call_args = mock_logger.warning.call_args[0][0]
        assert "empty but" in call_args
        assert "content tokens were processed" in call_args

    def test_call_llm_for_system_prompt_with_tenant_id(self, mocker: MockFixture):
        """Test call_llm_for_system_prompt with tenant_id"""
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://example.com", "api_key": "fake-key"}

        mock_llm_instance = mock_adapter.return_value
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Generated prompt"

        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.return_value = [mock_chunk]
        mock_llm_instance._prepare_completion_kwargs.return_value = {}

        result = call_llm_for_system_prompt(
            1,
            "user prompt",
            "system prompt",
            tenant_id="test-tenant",
        )

        assert result == "Generated prompt"
        mock_get_model_by_id.assert_called_once_with(
            model_id=1,
            tenant_id="test-tenant",
        )

    def test_call_llm_for_system_prompt_with_none_model_config(self, mocker: MockFixture):
        """Test call_llm_for_system_prompt with None model config"""
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = None

        mock_llm_instance = mock_adapter.return_value
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Generated prompt"

        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.return_value = [mock_chunk]
        mock_llm_instance._prepare_completion_kwargs.return_value = {}

        result = call_llm_for_system_prompt(
            1,
            "user prompt",
            "system prompt",
        )

        assert result == "Generated prompt"
        # Verify the gateway adapter is still called when model_config is None
        mock_adapter.assert_called_once_with(
            None,
            None,
            temperature=0.3,
            top_p=0.95,
            display_name=None,
            timeout_seconds=None,
        )

    def test_call_llm_for_system_prompt_reasoning_content_logging(self, mocker: MockFixture):
        """Test call_llm_for_system_prompt logs when reasoning_content is received"""
        mock_logger = mocker.patch('management.services.model.invocation.logger')
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://example.com", "api_key": "fake-key"}

        mock_llm_instance = mock_adapter.return_value
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "Generated prompt"
        mock_chunk.choices[0].delta.reasoning_content = "Some reasoning"

        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.return_value = [mock_chunk]
        mock_llm_instance._prepare_completion_kwargs.return_value = {}

        result = call_llm_for_system_prompt(
            1,
            "user prompt",
            "system prompt",
        )

        assert result == "Generated prompt"
        # Verify debug log was called for reasoning_content
        mock_logger.debug.assert_called_once()
        call_args = mock_logger.debug.call_args[0][0]
        assert "reasoning_content" in call_args

    def test_call_llm_for_system_prompt_exception_logging(self, mocker: MockFixture):
        """Test call_llm_for_system_prompt exception handling and logging"""
        mock_logger = mocker.patch('management.services.model.invocation.logger')
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://example.com", "api_key": "fake-key"}

        mock_llm_instance = mock_adapter.return_value
        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.side_effect = Exception("LLM error")
        mock_llm_instance._prepare_completion_kwargs.return_value = {}

        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(
                1,
                "user prompt",
                "system prompt",
            )

        assert exc_info.value.error_code == ErrorCode.MODEL_PROMPT_GENERATION_FAILED
        # Verify the failure was logged ("Failed to generate prompt...") regardless of
        # whether logging uses logger.error or logger.exception (TRY400).
        logged_messages = [c.args[0] for c in mock_logger.method_calls if c.args]
        assert any("Failed to generate prompt" in m for m in logged_messages)


class TestCallLLMForSystemPromptErrorHandling:
    """Tests for error handling in call_llm_for_system_prompt function."""

    @pytest.fixture(autouse=True)
    def _noop_sleep(self, mocker: MockFixture):
        # Retryable errors (429/5xx/timeout) trigger exponential backoff sleeps
        # in the real implementation; mock them out so tests run instantly.
        mocker.patch("time.sleep")

    def _create_mock_llm_setup(self, mocker: MockFixture):
        """Helper to setup common mocks for LLM error tests."""
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://example.com", "api_key": "fake-key"}

        mock_llm_instance = mock_adapter.return_value
        mock_llm_instance._prepare_completion_kwargs.return_value = {}

        return mock_llm_instance

    def test_error_401_api_key_invalid(self, mocker: MockFixture):
        """Test error handling for 401 status code - API key invalid."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Error 401: Invalid API key"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_API_KEY_INVALID

    def test_error_unauthorized_lowercase(self, mocker: MockFixture):
        """Test error handling for 'unauthorized' in error message."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Unauthorized access to the resource"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_API_KEY_INVALID

    def test_error_api_key_in_message(self, mocker: MockFixture):
        """Test error handling for 'api key' in error message."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Invalid API key provided"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_API_KEY_INVALID

    def test_error_403_forbidden(self, mocker: MockFixture):
        """Test error handling for 403 status code - no permission."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Error 403: Access forbidden"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_API_KEY_NO_PERMISSION

    def test_error_forbidden_lowercase(self, mocker: MockFixture):
        """Test error handling for 'forbidden' in error message."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Request forbidden by the server"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_API_KEY_NO_PERMISSION

    def test_error_404_not_found(self, mocker: MockFixture):
        """Test error handling for 404 status code - model not found."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Error 404: Model not found"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_NOT_FOUND

    def test_error_not_found_lowercase(self, mocker: MockFixture):
        """Test error handling for 'not found' in error message."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "The requested model was not found"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_NOT_FOUND

    def test_error_429_rate_limit(self, mocker: MockFixture):
        """Test error handling for 429 status code - rate limit exceeded."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Error 429: Rate limit exceeded"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_RATE_LIMIT_EXCEEDED

    def test_error_rate_limit_lowercase(self, mocker: MockFixture):
        """Test error handling for 'rate limit' in error message."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Too many requests, rate limit reached"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_RATE_LIMIT_EXCEEDED

    def test_error_500_service_unavailable(self, mocker: MockFixture):
        """Test error handling for 500 status code - service unavailable."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Error 500: Internal server error"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_SERVICE_UNAVAILABLE

    def test_error_502_service_unavailable(self, mocker: MockFixture):
        """Test error handling for 502 status code - bad gateway."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Error 502: Bad gateway"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_SERVICE_UNAVAILABLE

    def test_error_503_service_unavailable(self, mocker: MockFixture):
        """Test error handling for 503 status code - service unavailable."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Error 503: Service temporarily unavailable"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_SERVICE_UNAVAILABLE

    def test_error_504_service_unavailable(self, mocker: MockFixture):
        """Test error handling for 504 status code - gateway timeout."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Error 504: Gateway timeout"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_SERVICE_UNAVAILABLE

    def test_error_connection_error(self, mocker: MockFixture):
        """Test error handling for connection error."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Connection error: Unable to reach the server"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_CONNECTION_ERROR

    def test_error_timeout(self, mocker: MockFixture):
        """Test error handling for timeout error."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Request timeout occurred"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_CONNECTION_ERROR

    def test_error_connection_refused(self, mocker: MockFixture):
        """Test error handling for connection refused error."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Connection refused by the server"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_CONNECTION_ERROR

    def test_error_generic_unmapped_error(self, mocker: MockFixture):
        """Test error handling for generic unmapped errors."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Some unexpected error occurred"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_PROMPT_GENERATION_FAILED

    def test_monitoring_context_set_with_tenant_id(self, mocker: MockFixture):
        """set_monitoring_context must be called with tenant_id when provided."""
        mock_set_ctx = mocker.patch('management.services.model.invocation.set_monitoring_context')
        mocker.patch('management.services.model.invocation.set_monitoring_operation')
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://x", "api_key": "k"}

        mock_instance = mock_adapter.return_value
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "result"
        mock_instance.client = MagicMock()
        mock_instance.client.chat.completions.create.return_value = [mock_chunk]
        mock_instance._prepare_completion_kwargs.return_value = {}

        call_llm_for_system_prompt(1, "u", "s", tenant_id="t-42")

        mock_set_ctx.assert_called_once_with(tenant_id="t-42")

    def test_monitoring_context_not_called_without_tenant_id(self, mocker: MockFixture):
        """set_monitoring_context must NOT be called when tenant_id is None."""
        mock_set_ctx = mocker.patch('management.services.model.invocation.set_monitoring_context')
        mocker.patch('management.services.model.invocation.set_monitoring_operation')
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://x", "api_key": "k"}

        mock_instance = mock_adapter.return_value
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "result"
        mock_instance.client = MagicMock()
        mock_instance.client.chat.completions.create.return_value = [mock_chunk]
        mock_instance._prepare_completion_kwargs.return_value = {}

        call_llm_for_system_prompt(1, "u", "s")

        mock_set_ctx.assert_not_called()

    def test_set_monitoring_operation_with_display_name(self, mocker: MockFixture):
        """set_monitoring_operation called with display_name from model config."""
        mock_set_op = mocker.patch('management.services.model.invocation.set_monitoring_operation')
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {
            "base_url": "http://x", "api_key": "k", "display_name": "MyModel"
        }

        mock_instance = mock_adapter.return_value
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "result"
        mock_instance.client = MagicMock()
        mock_instance.client.chat.completions.create.return_value = [mock_chunk]
        mock_instance._prepare_completion_kwargs.return_value = {}

        call_llm_for_system_prompt(1, "u", "s")

        mock_set_op.assert_called_once_with(
            "system_prompt_generation", display_name="MyModel"
        )

    def test_set_monitoring_operation_without_display_name(self, mocker: MockFixture):
        """set_monitoring_operation called with display_name=None when not in config."""
        mock_set_op = mocker.patch('management.services.model.invocation.set_monitoring_operation')
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://x", "api_key": "k"}

        mock_instance = mock_adapter.return_value
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "result"
        mock_instance.client = MagicMock()
        mock_instance.client.chat.completions.create.return_value = [mock_chunk]
        mock_instance._prepare_completion_kwargs.return_value = {}

        call_llm_for_system_prompt(1, "u", "s")

        mock_set_op.assert_called_once_with(
            "system_prompt_generation", display_name=None
        )

    def test_error_empty_message(self, mocker: MockFixture):
        """Test error handling for exception with empty message."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client.chat.completions.create.side_effect = Exception()

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_PROMPT_GENERATION_FAILED


class TestCallLLMForSystemPromptRetry:
    """Transient-error retry behavior for call_llm_for_system_prompt."""

    @pytest.fixture(autouse=True)
    def _noop_sleep(self, mocker: MockFixture):
        # Skip real exponential backoff sleeps during retry tests.
        mocker.patch("time.sleep")

    def _create_mock_llm_setup(self, mocker: MockFixture):
        """Helper to setup common mocks for LLM retry tests."""
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')

        mock_get_model_by_id.return_value = {"base_url": "http://example.com", "api_key": "fake-key"}
        mock_llm_instance = mock_adapter.return_value
        mock_llm_instance._prepare_completion_kwargs.return_value = {}
        return mock_llm_instance

    def test_recovers_after_transient_503(self, mocker: MockFixture):
        """A transient 503 on the first attempt must be retried and succeed."""
        mock_llm_instance = self._create_mock_llm_setup(mocker)
        calls = {"n": 0}

        def fake_create(stream=True, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise Exception("Error 503: Service temporarily unavailable")
            chunk = MagicMock()
            chunk.choices = [MagicMock()]
            chunk.choices[0].delta.content = "Generated prompt"
            return [chunk]

        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.side_effect = fake_create

        result = call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert result == "Generated prompt"
        assert calls["n"] == 2

    def test_transient_503_exhausts_then_unavailable(self, mocker: MockFixture):
        """Exhausting retries on 503 must surface MODEL_SERVICE_UNAVAILABLE."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.side_effect = Exception(
            "Error 503: Service temporarily unavailable"
        )

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_SERVICE_UNAVAILABLE

    def test_non_retryable_401_fails_immediately(self, mocker: MockFixture):
        """A 401 must not be retried; it fails on the first attempt."""
        from contracts.errors.codes import ErrorCode
        from contracts.errors.exceptions import AppException

        mock_llm_instance = self._create_mock_llm_setup(mocker)
        calls = {"n": 0}

        def fake_create(stream=True, **kwargs):
            calls["n"] += 1
            raise Exception("Error 401: Invalid API key")

        mock_llm_instance.client = MagicMock()
        mock_llm_instance.client.chat.completions.create.side_effect = fake_create

        with pytest.raises(AppException) as exc_info:
            call_llm_for_system_prompt(1, "user prompt", "system prompt")

        assert exc_info.value.error_code == ErrorCode.MODEL_API_KEY_INVALID
        assert calls["n"] == 1


class TestCallLLMForSystemPromptCoverageGaps:
    """Targeted tests to close Codecov patch coverage gaps (87% → 90%+).

    Missing lines targeted:
      L30  – status_code=int numeric branch in _is_transient_llm_error
      L146-147 – chunk with choices=None (not empty list)
      L149-150 – chunk with choices=[] (empty list)
      L154-155 – chunk with delta=None
      L178   – empty result but content_tokens_seen > 0
    """

    def _base_setup(self, mocker: MockFixture):
        mock_get_model_by_id = mocker.patch('management.services.model.invocation.get_model_by_model_id')
        mock_adapter = mocker.patch('management.services.model.invocation.get_llm_adapter_from_config')
        mock_get_model_by_id.return_value = {"base_url": "http://x", "api_key": "k"}
        mock_instance = mock_adapter.return_value
        mock_instance._prepare_completion_kwargs.return_value = {}
        return mock_instance

    # ------------------------------------------------------------------
    # L30: status_code=int branch (all existing error tests use string msgs)
    # ------------------------------------------------------------------

    def test_error_with_int_status_code_429_is_retryable(self, mocker: MockFixture):
        """Exception with status_code=429 as int hits numeric branch (L30)."""
        from management.services.model.invocation import _is_transient_llm_error

        exc = Exception("rate limited")
        exc.status_code = 429  # int, not string
        assert _is_transient_llm_error(exc) is True

    def test_error_with_int_status_code_500_is_retryable(self, mocker: MockFixture):
        """Exception with status_code=500 as int hits numeric branch (L30)."""
        from management.services.model.invocation import _is_transient_llm_error

        exc = Exception("server error")
        exc.status_code = 500
        assert _is_transient_llm_error(exc) is True

    def test_error_with_int_status_code_401_not_retryable(self, mocker: MockFixture):
        """Exception with status_code=401 as int is NOT retryable (L30)."""
        from management.services.model.invocation import _is_transient_llm_error

        exc = Exception("unauthorized")
        exc.status_code = 401
        assert _is_transient_llm_error(exc) is False

    # ------------------------------------------------------------------
    # L146-147: chunk where getattr(chunk, "choices") returns None
    # ------------------------------------------------------------------

    def test_stream_chunk_without_choices_attr(self, mocker: MockFixture):
        """Chunk that has no 'choices' attribute at all → choices=None (L146-147)."""
        mock_instance = self._base_setup(mocker)

        # A bare object with no 'choices' attribute
        bare_chunk = types.SimpleNamespace()

        valid_chunk = MagicMock()
        valid_chunk.choices = [MagicMock()]
        valid_chunk.choices[0].delta.content = "OK"
        valid_chunk.choices[0].delta.reasoning_content = None

        mock_instance.client = MagicMock()
        mock_instance.client.chat.completions.create.return_value = [bare_chunk, valid_chunk]

        result = call_llm_for_system_prompt(1, "u", "s")
        assert result == "OK"

    # ------------------------------------------------------------------
    # L149-150: chunk with choices=[] (empty list, falsy)
    # ------------------------------------------------------------------

    def test_stream_chunk_with_empty_choices_list(self, mocker: MockFixture):
        """Chunk where choices=[] triggers empty-choices debug log (L149-150)."""
        mock_instance = self._base_setup(mocker)

        empty_choices_chunk = MagicMock()
        # Explicitly set choices to an empty list (falsy but not None)
        empty_choices_chunk.choices = []

        valid_chunk = MagicMock()
        valid_chunk.choices = [MagicMock()]
        valid_chunk.choices[0].delta.content = "result"
        valid_chunk.choices[0].delta.reasoning_content = None

        mock_instance.client = MagicMock()
        mock_instance.client.chat.completions.create.return_value = [
            empty_choices_chunk, valid_chunk]

        result = call_llm_for_system_prompt(1, "u", "s")
        assert result == "result"

    # ------------------------------------------------------------------
    # L154-155: chunk where choices[0].delta is None
    # ------------------------------------------------------------------

    def test_stream_chunk_with_none_delta(self, mocker: MockFixture):
        """Chunk where choices[0].delta is explicitly None (L154-155)."""
        mock_instance = self._base_setup(mocker)

        none_delta_chunk = MagicMock()
        none_delta_chunk.choices = [MagicMock()]
        # Set delta to actual None (not a MagicMock)
        none_delta_chunk.choices[0].delta = None

        valid_chunk = MagicMock()
        valid_chunk.choices = [MagicMock()]
        valid_chunk.choices[0].delta.content = "data"
        valid_chunk.choices[0].delta.reasoning_content = None

        mock_instance.client = MagicMock()
        mock_instance.client.chat.completions.create.return_value = [
            none_delta_chunk, valid_chunk]

        result = call_llm_for_system_prompt(1, "u", "s")
        assert result == "data"

    # ------------------------------------------------------------------
    # L178: empty result but content_tokens_seen > 0 (warning path)
    # ------------------------------------------------------------------

    def test_stream_all_content_filtered_by_thinking_tags(self, mocker: MockFixture):
        """All content tokens are inside think tags → result="" but tokens>0 triggers warning (L178)."""
        mock_logger = mocker.patch('management.services.model.invocation.logger')
        mock_instance = self._base_setup(mocker)

        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        # Content wrapped in think tags: start+end tag in one token clears token_join,
        # leaving result="" while content_tokens_seen >= 1 -> L178 warning fires.
        mock_chunk.choices[0].delta.content = "<think>hidden reasoning</think>"
        mock_chunk.choices[0].delta.reasoning_content = None

        mock_instance.client = MagicMock()
        mock_instance.client.chat.completions.create.return_value = [mock_chunk]

        result = call_llm_for_system_prompt(1, "u", "s")
        assert result == ""
        mock_logger.warning.assert_any_call(
            "Generated prompt is empty but %d content tokens were processed. "
            "This suggests all content was filtered out.",
            ANY,
        )

    def test_stream_think_tags_produce_empty_result_with_warning(self, mocker: MockFixture):
        """Explicit ... tags filter all content → result="" + tokens>0 → L178 warning."""
        mock_logger = mocker.patch('management.services.model.invocation.logger')
        mock_instance = self._base_setup(mocker)

        # Chunk with content that starts a think block but never ends it in this chunk:
        # the  tag switches to thinking mode (token counted, not appended to token_join),
        # leaving result="" while content_tokens_seen >= 1 -> L178 warning fires.
        mock_chunk = MagicMock()
        mock_chunk.choices = [MagicMock()]
        mock_chunk.choices[0].delta.content = "<think>unterminated"
        mock_chunk.choices[0].delta.reasoning_content = None

        mock_instance.client = MagicMock()
        mock_instance.client.chat.completions.create.return_value = [mock_chunk]

        result = call_llm_for_system_prompt(1, "u", "s")
        assert result == ""
        mock_logger.warning.assert_any_call(
            "Generated prompt is empty but %d content tokens were processed. "
            "This suggests all content was filtered out.",
            ANY,
        )
