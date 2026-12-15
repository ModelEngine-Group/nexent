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
# Stub nexent.core.agents.contracts.config: backend/contracts/agent.py (reached via
# management.db.model.repository) imports AgentVerificationConfig/ToolConfig from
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

class TestAdditionalLLMUtilsTests:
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

    def test_error_with_int_status_code_500_is_retryable(self, mocker: MockFixture):
        """Exception with status_code=500 as int hits numeric branch (L30)."""
        from management.services.model.invocation import _is_transient_llm_error

        exc = Exception("server error")
        exc.status_code = 500
        assert _is_transient_llm_error(exc) is True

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
