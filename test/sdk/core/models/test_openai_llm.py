# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from copy import deepcopy
import sys
import traceback
import types
import importlib.util
from pathlib import Path
from types import SimpleNamespace
# Ensure SDK package is importable by adding sdk/ to sys.path (do not fallback to stubs)
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "sdk"))

# Ensure minimal `nexent` package structure exists in sys.modules so string-based
# patch targets like "nexent.core.models.openai_llm.asyncio.to_thread" can be
# resolved by unittest.mock during tests that run outside the temporary patch
# contexts used below.
_sdk_root = Path(__file__).resolve().parents[4] / "sdk" / "nexent"
if "nexent" not in sys.modules:
    _top_pkg = types.ModuleType("nexent")
    _top_pkg.__path__ = [str(_sdk_root)]
    sys.modules["nexent"] = _top_pkg
if "nexent.core" not in sys.modules:
    _core_pkg = types.ModuleType("nexent.core")
    _core_pkg.__path__ = [str(_sdk_root / "core")]
    sys.modules["nexent.core"] = _core_pkg
if "nexent.core.models" not in sys.modules:
    _models_pkg = types.ModuleType("nexent.core.models")
    _models_pkg.__path__ = [str(_sdk_root / "core" / "models")]
    sys.modules["nexent.core.models"] = _models_pkg

# Ensure the package attributes exist on the top-level `nexent` module so that
# string-based patch targets (e.g. "nexent.core.models.openai_llm.asyncio.to_thread")
# resolve via getattr during unittest.mock's import lookup.
try:
    top_mod = sys.modules.get("nexent")
    core_mod = sys.modules.get("nexent.core")
    models_mod = sys.modules.get("nexent.core.models")
    if top_mod and core_mod and not hasattr(top_mod, "core"):
        setattr(top_mod, "core", core_mod)
    if core_mod and models_mod and not hasattr(core_mod, "models"):
        setattr(core_mod, "models", models_mod)
except Exception:
    # If anything goes wrong, do not fail test import phase; the test will create
    # the necessary entries later within its patch context.
    pass

# Dynamically load the openai_llm module to avoid importing full sdk package
MODULE_NAME = "nexent.core.models.openai_llm"
MODULE_PATH = (
    Path(__file__).resolve().parents[4]
    / "sdk"
    / "nexent"
    / "core"
    / "models"
    / "openai_llm.py"
)
spec = importlib.util.spec_from_file_location(MODULE_NAME, MODULE_PATH)
openai_llm_module = importlib.util.module_from_spec(spec)
sys.modules[MODULE_NAME] = openai_llm_module
assert spec and spec.loader

def _setup_stubs():
    # Stub openai ChatCompletionMessage
    chat_mod = types.ModuleType("openai.types.chat.chat_completion_message")
    class ChatCompletionMessage:
        def __init__(self, role, content):
            self.role = role
            self.content = content
        def model_dump(self, include=None):
            return {"role": self.role, "content": self.content}
    chat_mod.ChatCompletionMessage = ChatCompletionMessage
    sys.modules["openai.types.chat.chat_completion_message"] = chat_mod

    # Stub smolagents.models and Tool
    smol_mod = types.ModuleType("smolagents")
    smol_models = types.ModuleType("smolagents.models")
    class ChatMessage:
        def __init__(self, role=None, content=None, tool_calls=None):
            self.role = role
            self.content = content
        @staticmethod
        def from_dict(d):
            return ChatMessage(role=d.get("role"), content=d.get("content"))
        def __repr__(self):
            return f"ChatMessage(role={self.role}, content={self.content})"
    smol_models.ChatMessage = ChatMessage
    mr = types.SimpleNamespace()
    mr.ASSISTANT = "assistant"
    smol_models.MessageRole = mr
    smol_mod.models = smol_models
    smol_mod.Tool = object
    sys.modules["smolagents"] = smol_mod
    sys.modules["smolagents.models"] = smol_models
    smol_memory = types.ModuleType("smolagents.memory")
    smol_memory.ActionStep = type("ActionStep", (), {})
    smol_memory.AgentMemory = type("AgentMemory", (), {})
    smol_memory.MemoryStep = type("MemoryStep", (), {})
    sys.modules["smolagents.memory"] = smol_memory
    smol_monitoring = types.ModuleType("smolagents.monitoring")

    class TokenUsage:
        def __init__(self, input_tokens=0, output_tokens=0):
            self.input_tokens = input_tokens
            self.output_tokens = output_tokens

    smol_monitoring.TokenUsage = TokenUsage
    sys.modules["smolagents.monitoring"] = smol_monitoring

    # Stub OpenAIServerModel base class
    sa_mod = types.ModuleType("smolagents.models") if "smolagents.models" not in sys.modules else sys.modules["smolagents.models"]
    class OpenAIServerModel:
        def __init__(self, *a, **k):
            self.client = types.SimpleNamespace()
    sa_mod.OpenAIServerModel = OpenAIServerModel
    sys.modules["smolagents.models"] = sa_mod

_setup_stubs()
# Now that stubs are in place, attempt to execute the module so imports resolve to our stubs.
# If this early import fails, clean up the partial module so the later, properly-patched import can run.
try:
    spec.loader.exec_module(openai_llm_module)
    OpenAIModel = getattr(openai_llm_module, "OpenAIModel", None)
except Exception:
    # Remove any partially-imported module to avoid interfering with later imports
    if MODULE_NAME in sys.modules:
        del sys.modules[MODULE_NAME]
    OpenAIModel = None


def make_chunk(content, reasoning=None, role=None):
    choice = types.SimpleNamespace()
    delta = types.SimpleNamespace()
    delta.content = content
    delta.reasoning_content = reasoning
    delta.role = role
    choice.delta = delta
    chunk = types.SimpleNamespace()
    chunk.choices = [choice]
    chunk.usage = None
    return chunk


def _make_modelengine_model():
    """Build a modelengine OpenAI model wired to capture completion kwargs."""
    ModelClass = OpenAIModel or globals().get("ImportedOpenAIModel")
    m = ModelClass(model_id="m", api_base="u", api_key="k", model_factory="modelengine")

    captured = {}

    def fake_prepare_completion_kwargs(messages=None, **kwargs):
        captured['messages'] = messages
        captured['flatten_messages_as_text'] = kwargs.get('flatten_messages_as_text', False)
        return {}

    m._prepare_completion_kwargs = fake_prepare_completion_kwargs
    m.model_id = "m"
    m.custom_role_conversions = {}
    m.observer = types.SimpleNamespace(current_mode=None,
                                      add_model_new_token=lambda token: None,
                                      add_model_reasoning_content=lambda rc: None,
                                      flush_remaining_tokens=lambda: None)

    chunk = make_chunk("hi")
    client_ns = types.SimpleNamespace()
    client_ns.chat = types.SimpleNamespace()

    def fake_create(stream=True, **kw):
        return [chunk]

    client_ns.chat.completions = types.SimpleNamespace(create=fake_create)
    m.client = client_ns
    return m, captured



def test_modelengine_message_flattening(monkeypatch):
    # Create instance with model_factory set to 'modelengine'
    m, captured = _make_modelengine_model()

    # Call with dict messages (as external callers might)
    messages = [{"role": "system", "content": "SYS"}, {"role": "user", "content": ["a", {"text": "b"}]}]
    msg = m.__call__(messages)

    # Ensure flatten_messages_as_text is True when model_factory == modelengine
    assert captured['flatten_messages_as_text'] is True
    # Ensure messages are ChatMessage instances (normalized), not raw dicts
    assert isinstance(captured['messages'], list)
    assert all(hasattr(x, 'role') and hasattr(x, 'content') for x in captured['messages'])
    # second message content should contain 'b' (either as list or flattened string)
    assert "b" in str(captured['messages'][1].content)


def test_modelengine_multimodal_not_flattened(monkeypatch):
    """ModelEngine must NOT flatten messages carrying audio/video/image blocks."""
    m, captured = _make_modelengine_model()

    # A multimodal user message carrying an audio_url block must stay structured.
    messages = [{"role": "user", "content": [
        {"type": "audio_url", "audio_url": {"url": "data:audio/mpeg;base64,xxx"}},
        {"type": "text", "text": "describe"},
    ]}]
    m.__call__(messages)

    # Must NOT flatten — audio payload would be lost.
    assert captured['flatten_messages_as_text'] is False
    # The audio_url block must survive into the messages handed to completion,
    # proving ModelEngine audio models receive the base64 payload intact.
    sent_content = captured['messages'][0].content
    assert isinstance(sent_content, list)
    assert sent_content[0]["type"] == "audio_url"
    assert sent_content[0]["audio_url"]["url"] == "data:audio/mpeg;base64,xxx"


def test_modelengine_message_flattening_can_be_disabled_for_vlm():
    ModelClass = OpenAIModel or globals().get("ImportedOpenAIModel")
    model = ModelClass(
        model_id="m",
        api_base="u",
        api_key="k",
        model_factory="modelengine",
        flatten_messages_as_text=False,
    )
    captured = {}

    def fake_prepare_completion_kwargs(messages=None, **kwargs):
        captured["messages"] = messages
        captured["flatten_messages_as_text"] = kwargs["flatten_messages_as_text"]
        return {}

    model._prepare_completion_kwargs = fake_prepare_completion_kwargs
    model.model_id = "m"
    model.custom_role_conversions = {}
    model.observer = types.SimpleNamespace(
        current_mode=None,
        add_model_new_token=lambda token: None,
        add_model_reasoning_content=lambda reasoning: None,
        flush_remaining_tokens=lambda: None,
    )
    model.client = types.SimpleNamespace(
        chat=types.SimpleNamespace(
            completions=types.SimpleNamespace(create=lambda stream=True, **kwargs: [make_chunk("ok")])
        )
    )
    messages = [
        {"role": "system", "content": [{"type": "text", "text": "Describe the image"}]},
        {
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,aW1hZ2U="}}
            ],
        },
    ]

    model(messages)

    assert captured["flatten_messages_as_text"] is False
    assert captured["messages"][1].content[0]["type"] == "image_url"


def test_ut_sdk_tlm_023_successful_attempt_closes_stream_once():
    model, _ = _make_modelengine_model()

    class CloseableStream:
        def __init__(self):
            self._chunks = iter([make_chunk("done")])
            self.close_calls = 0

        def __iter__(self):
            return self

        def __next__(self):
            return next(self._chunks)

        def close(self):
            self.close_calls += 1

    stream = CloseableStream()
    model.client.chat.completions.create = lambda stream=True, **kwargs: stream_instance
    stream_instance = stream

    message = model([{"role": "user", "content": "hello"}])

    assert message.content == "done"
    assert stream.close_calls == 1


def test_ut_sdk_tlm_024_cancel_closes_blocked_stream_and_stops_retry():
    ModelClass = OpenAIModel or globals().get("ImportedOpenAIModel")
    scope_class = openai_llm_module.RunCancellationScope
    model = ModelClass(
        model_id="m",
        api_base="u",
        api_key="k",
        model_factory="modelengine",
        retry_config=openai_llm_module.ModelRetryConfig(
            max_attempts=3,
            backoff_base_seconds=0,
            jitter=False,
        ),
    )
    model._prepare_completion_kwargs = lambda messages=None, **kwargs: {}
    model.model_id = "m"
    model.custom_role_conversions = {}
    model.observer = types.SimpleNamespace(
        current_mode=None,
        add_model_new_token=lambda token: None,
        add_model_reasoning_content=lambda reasoning: None,
        flush_remaining_tokens=lambda: None,
    )
    scope = scope_class(model.stop_event)
    model.cancellation_scope = scope
    entered = threading.Event()
    released = threading.Event()

    class BlockingStream:
        close_calls = 0

        def __iter__(self):
            return self

        def __next__(self):
            entered.set()
            released.wait(1)
            raise ConnectionError("stream closed")

        def close(self):
            self.close_calls += 1
            released.set()

    stream_instance = BlockingStream()
    create_calls = []
    model.client = types.SimpleNamespace(
        chat=types.SimpleNamespace(
            completions=types.SimpleNamespace(
                create=lambda **kwargs: (create_calls.append(kwargs), stream_instance)[1]
            )
        )
    )
    result = {}

    def invoke():
        try:
            model([{"role": "user", "content": "hello"}])
        except Exception as exc:
            result["error"] = exc

    worker = threading.Thread(target=invoke)
    worker.start()
    assert entered.wait(1)

    scope.cancel()
    worker.join(1)

    assert worker.is_alive() is False
    assert stream_instance.close_calls == 1
    assert len(create_calls) == 1
    assert str(result["error"]) == openai_llm_module.STOP_EVENT_INTERRUPTED_MESSAGE


def test_ut_sdk_tlm_024_supplied_cancellation_scope_owns_model_stop_event():
    ModelClass = OpenAIModel or globals().get("ImportedOpenAIModel")
    scope = openai_llm_module.RunCancellationScope()

    model = ModelClass(
        model_id="m",
        api_base="u",
        api_key="k",
        model_factory="modelengine",
        cancellation_scope=scope,
    )

    assert model.stop_event is scope.stop_event


def test_ut_sdk_tlm_031_model_timeout_emits_sanitized_warning(caplog):
    class TimeoutStream:
        def __init__(self, chunks_before_timeout):
            self.chunks = [make_chunk("partial-secret")] * chunks_before_timeout
            self.close_calls = 0

        def __iter__(self):
            return self

        def __next__(self):
            if self.chunks:
                return self.chunks.pop(0)
            raise openai_llm_module.httpx.ReadTimeout("sensitive-response-body")

        def close(self):
            self.close_calls += 1

    for chunks_before_timeout, expected_phase in ((0, "initial_chunk"), (1, "next_chunk")):
        caplog.clear()
        model, _ = _make_modelengine_model()
        model.retry_config = openai_llm_module.ModelRetryConfig(max_attempts=1)
        stream = TimeoutStream(chunks_before_timeout)
        model.client.chat.completions.create = lambda **kwargs: stream

        with pytest.raises(openai_llm_module.ModelInvocationTerminalError) as exc_info:
            model([{"role": "user", "content": "secret-prompt"}])
        assert exc_info.value.error_code is openai_llm_module.ModelErrorCode.TIMEOUT

        timeout_records = [
            record for record in caplog.records
            if "event=model_stream_timeout" in record.getMessage()
        ]
        assert len(timeout_records) == 1
        assert timeout_records[0].levelname == "WARNING"
        assert f"phase={expected_phase}" in timeout_records[0].getMessage()
        assert f"chunk_count={chunks_before_timeout}" in timeout_records[0].getMessage()
        assert "model_id=m" in timeout_records[0].getMessage()
        assert "secret-prompt" not in caplog.text
        assert "sensitive-response-body" not in caplog.text


def test_ut_sdk_tlm_028_no_http_stream_is_created_without_concurrency_permit(monkeypatch):
    model, _ = _make_modelengine_model()
    model.concurrency_limit = 1
    model.retry_config = openai_llm_module.ModelRetryConfig(max_attempts=1)
    create = MagicMock()
    model.client.chat.completions.create = create
    monkeypatch.setattr(
        openai_llm_module.model_concurrency_limiter,
        "acquire",
        MagicMock(
            side_effect=openai_llm_module.ModelConcurrencyExceeded(
                "permit unavailable"
            )
        ),
    )

    with pytest.raises(openai_llm_module.ModelConcurrencyExceeded):
        model([{"role": "user", "content": "hello"}])

    create.assert_not_called()

from unittest.mock import AsyncMock, MagicMock, patch, ANY
import importlib.util
import sys
import threading
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Prepare mocks for external dependencies similar to test_core_agent.py
# ---------------------------------------------------------------------------

# Mock smolagents and submodules
mock_smolagents = MagicMock()
mock_smolagents.Tool = MagicMock()

# Create dummy sub-modules and attributes
mock_models_module = MagicMock()


# Provide a minimal OpenAIServerModel base with the method needed by OpenAIModel
class DummyOpenAIServerModel:
    def __init__(self, *args, **kwargs):
        self.model_id = kwargs.get("model_id", None)
        self.client = types.SimpleNamespace(
            chat=types.SimpleNamespace(
                completions=types.SimpleNamespace(create=MagicMock())
            )
        )
        self.custom_role_conversions = {}

    def _prepare_completion_kwargs(self, *args, **kwargs):
        # In tests we will patch this method on the instance directly, so default impl is fine
        return {}


mock_models_module.OpenAIServerModel = DummyOpenAIServerModel
class SimpleChatMessage:
    def __init__(self, role=None, content=None, tool_calls=None):
        self.role = role
        self.content = content
        self.raw = None
    @staticmethod
    def from_dict(d):
        return SimpleChatMessage(role=d.get("role"), content=d.get("content"))
mock_models_module.ChatMessage = SimpleChatMessage
mock_models_module.MessageRole = MagicMock()
mock_smolagents.models = mock_models_module
mock_memory_module = MagicMock()
mock_memory_module.ActionStep = type("ActionStep", (), {})
mock_memory_module.AgentMemory = type("AgentMemory", (), {})
mock_memory_module.MemoryStep = type("MemoryStep", (), {})
mock_smolagents_monitoring = types.ModuleType("smolagents.monitoring")


class MockTokenUsage:
    def __init__(self, input_tokens=0, output_tokens=0):
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


mock_smolagents_monitoring.TokenUsage = MockTokenUsage

# Mock monitoring modules
monitoring_manager_mock = MagicMock()

# Define a decorator that simply returns the original function unchanged


def pass_through_decorator(*args, **kwargs):
    def decorator(func):
        return func
    return decorator


monitoring_manager_mock.monitor_endpoint = pass_through_decorator
monitoring_manager_mock.monitor_llm_call = pass_through_decorator
monitoring_manager_mock.setup_fastapi_app = MagicMock(return_value=True)
monitoring_manager_mock.configure = MagicMock()
monitoring_manager_mock.add_span_event = MagicMock()
monitoring_manager_mock.set_span_attributes = MagicMock()

# Mock nexent.monitor modules
nexent_monitor_mock = MagicMock()
nexent_monitor_mock.get_monitoring_manager = lambda: monitoring_manager_mock
nexent_monitor_mock.monitoring_manager = monitoring_manager_mock
nexent_monitor_mock.MonitoringManager = MagicMock
nexent_monitor_mock.MonitoringConfig = MagicMock

# Provide real ContextVar objects and monitoring symbols for wrapper tests
from contextvars import ContextVar as _RealContextVar
nexent_monitor_mock._monitoring_display_name = _RealContextVar(
    "_monitoring_display_name_test", default=None)
nexent_monitor_mock._monitoring_operation = _RealContextVar(
    "_monitoring_operation_test", default="unknown")
nexent_monitor_mock._detect_model_type = MagicMock(return_value="llm")
nexent_monitor_mock._MonitoredClient = type("_MonitoredClient", (), {
    "__init__": lambda self, client, model_id, model_type: setattr(self, "_wrapped", client),
})

# Create mock parent package structure for nexent module
nexent_mock = types.ModuleType("nexent")
nexent_mock.monitor = nexent_monitor_mock
# Create package-like module objects for nested package structure so relative imports work
nexent_core_mock = types.ModuleType("nexent.core")
nexent_core_mock.__path__ = []
nexent_core_models_mock = types.ModuleType("nexent.core.models")
nexent_core_models_mock.__path__ = []
nexent_core_utils_mock = types.ModuleType("nexent.core.utils")
nexent_core_utils_mock.__path__ = []

# Mock MessageObserver and ProcessType for utils.observer
class MockMessageObserver:
    def __init__(self, *args, **kwargs):
        self.add_model_new_token = MagicMock()
        self.add_model_reasoning_content = MagicMock()
        self.flush_remaining_tokens = MagicMock()

class MockProcessType:
    MODEL_OUTPUT_THINKING = "model_output_thinking"
    MODEL_OUTPUT = "model_output"

nexent_core_utils_mock.observer = MagicMock()
nexent_core_utils_mock.observer.MessageObserver = MockMessageObserver
nexent_core_utils_mock.observer.ProcessType = MockProcessType
nexent_core_utils_mock.token_estimation = types.ModuleType("nexent.core.utils.token_estimation")
nexent_core_utils_mock.token_estimation.estimate_tokens_text = lambda text: len(str(text).split())

# Assemble smolagents.* paths and monitoring mocks
module_mocks = {
    "smolagents": mock_smolagents,
    "smolagents.models": mock_models_module,
    "smolagents.memory": mock_memory_module,
    "smolagents.monitoring": mock_smolagents_monitoring,
    "openai.types": MagicMock(),
    "openai.types.chat": MagicMock(),
    "openai.types.chat.chat_completion_message": MagicMock(),
    "openai": MagicMock(),
    "openai.lib": MagicMock(),
    "nexent.monitor": nexent_monitor_mock,
    "nexent.monitor.monitoring": nexent_monitor_mock,
    "nexent.core.utils.observer": nexent_core_utils_mock.observer,
    "nexent.core.utils.token_estimation": nexent_core_utils_mock.token_estimation,
}

# Ensure the OpenAI package stub matches the submodule used by OpenAIModel.
class StubSDKTimeout:
    def __init__(self, *, connect, read, write, pool):
        self.connect = connect
        self.read = read
        self.write = write
        self.pool = pool


openai_mod = types.ModuleType("openai")
openai_mod.__path__ = []
openai_mod.DefaultHttpxClient = lambda *a, **k: None
openai_base_client_mod = types.ModuleType("openai._base_client")
openai_base_client_mod.httpx2 = types.SimpleNamespace(Timeout=StubSDKTimeout)
openai_mod._base_client = openai_base_client_mod
sys.modules["openai"] = openai_mod
sys.modules["openai._base_client"] = openai_base_client_mod
module_mocks["openai._base_client"] = openai_base_client_mod
# The patch.dict() import below uses the MagicMock registered in
# module_mocks["openai"]. Keep the client constructor available there too.
module_mocks["openai"].DefaultHttpxClient = openai_mod.DefaultHttpxClient

# Dynamically load the module directly by file path
MODULE_NAME = "nexent.core.models.openai_llm"
MODULE_PATH = (
    Path(__file__).resolve().parents[4]
    / "sdk"
    / "nexent"
    / "core"
    / "models"
    / "openai_llm.py"
)

with patch.dict("sys.modules", module_mocks):
    # Ensure package modules exist so relative imports in the SDK module
    # (e.g. `from .message_utils import ...`) resolve without executing
    # the package's __init__.py which would import OpenAIModel and cause a cycle.
    models_pkg = types.ModuleType("nexent.core.models")
    models_pkg.__path__ = [str(MODULE_PATH.parent)]
    sys.modules["nexent.core.models"] = models_pkg
    core_pkg = sys.modules.get("nexent.core")
    if core_pkg is None:
        core_pkg = types.ModuleType("nexent.core")
        core_pkg.__path__ = [str(MODULE_PATH.parent.parent)]
        sys.modules["nexent.core"] = core_pkg
    top_pkg = sys.modules.get("nexent")
    if top_pkg is None:
        top_pkg = types.ModuleType("nexent")
        top_pkg.__path__ = [str(MODULE_PATH.parent.parent.parent)]
        sys.modules["nexent"] = top_pkg

    spec = importlib.util.spec_from_file_location(MODULE_NAME, MODULE_PATH)
    openai_llm_module = importlib.util.module_from_spec(spec)
    sys.modules[MODULE_NAME] = openai_llm_module
    assert spec and spec.loader
    spec.loader.exec_module(openai_llm_module)
    # Expose the loaded submodule as an attribute on the package object so that
    # string-based patch targets like "nexent.core.models.openai_llm.asyncio.to_thread"
    # resolve via getattr during unittest.mock's import lookup.
    try:
        models_pkg = sys.modules.get("nexent.core.models")
        if models_pkg is not None:
            setattr(models_pkg, "openai_llm", openai_llm_module)
    except Exception:
        pass
    ImportedOpenAIModel = openai_llm_module.OpenAIModel

    # -----------------------------------------------------------------------
    # Fixtures
    # -----------------------------------------------------------------------

    @pytest.fixture()
    def openai_model_instance():
        """Return an OpenAIModel instance with minimal viable attributes for tests."""

        observer = MagicMock()
        model = ImportedOpenAIModel(observer=observer)

        # Inject dummy attributes required by the method under test
        model.model_id = "dummy-model"
        model.temperature = 0.7
        model.top_p = 0.9
        model.custom_role_conversions = {}  # Add missing attribute

        # Client hierarchy: client.chat.completions.create
        mock_client = MagicMock()
        mock_chat = MagicMock()
        mock_completions = MagicMock()
        mock_completions.create = MagicMock()
        mock_chat.completions = mock_completions
        mock_client.chat = mock_chat
        model.client = mock_client

        return model

    @pytest.fixture()
    def mock_chat_message():
        """Create a mock ChatMessage for testing"""
        mock_message = MagicMock()
        mock_message.raw = MagicMock()
        mock_message.role = MagicMock()
        return mock_message

sys.modules[MODULE_NAME] = openai_llm_module
models_pkg = sys.modules.get("nexent.core.models")
if models_pkg is not None:
    setattr(models_pkg, "openai_llm", openai_llm_module)

# ---------------------------------------------------------------------------
# Tests for check_connectivity
# ---------------------------------------------------------------------------


def test_check_connectivity_success(openai_model_instance):
    """check_connectivity should return True when no exception is raised."""
    with patch.object(
            openai_model_instance,
            "_prepare_completion_kwargs",
            return_value={},
    ) as mock_prepare_kwargs, patch(
        "nexent.core.models.openai_llm.run_blocking",
        new_callable=AsyncMock,
        return_value=None,
    ) as mock_to_thread:
        result = __import__("asyncio").run(openai_model_instance.check_connectivity())
        assert result is True
        mock_prepare_kwargs.assert_called_once()
        mock_to_thread.assert_awaited_once()


def test_check_connectivity_failure(openai_model_instance, caplog):
    """check_connectivity should return False when an exception is raised inside to_thread."""
    openai_model_instance.client.api_key = "synthetic-provider-key"
    with patch.object(
            openai_model_instance,
            "_prepare_completion_kwargs",
            return_value={},
    ), patch(
        "nexent.core.models.openai_llm.run_blocking",
        new_callable=AsyncMock,
        side_effect=_StatusErr(401, "Invalid credential synthetic-provider-key"),
    ):
        result = __import__("asyncio").run(openai_model_instance.check_connectivity())
        assert result is False
    assert "synthetic-provider-key" not in caplog.text
    assert "Invalid credential [redacted]" in caplog.text
    assert "401" in caplog.text


# ---------------------------------------------------------------------------
# Tests for sampling-parameter fallback in _dispatch_chat_completion
# ---------------------------------------------------------------------------


class _FakeBadRequest(Exception):
    """Stand-in for openai.BadRequestError with an injectable message."""


def _sampling_fallback_setup(model, message: str, sampled: bool):
    """Prepare the model for a _dispatch_chat_completion fallback test.

    Returns the mocked ``create`` callable; the first call raises the given
    400 message, the second one succeeds.
    """
    kwargs = {"messages": [{"role": "user", "content": "hi"}], "stream": True}
    if sampled:
        kwargs["temperature"] = 0.2
        kwargs["top_p"] = 0.95

    create = MagicMock()
    create.side_effect = [
        _FakeBadRequest(message),
        MagicMock(name="second_response"),
    ]
    model.client.chat.completions.create = create
    return create, kwargs


def test_dispatch_sampling_fallback_strips_params_on_temperature_400(openai_model_instance):
    """A 400 naming temperature must retry once without temperature/top_p."""
    create, kwargs = _sampling_fallback_setup(
        openai_model_instance,
        "Error code: 400 - invalid temperature: only 1 is allowed for this model",
        sampled=True,
    )

    with patch.object(
        openai_llm_module, "_bad_request_error_type", lambda: _FakeBadRequest
    ):
        result = openai_model_instance._dispatch_chat_completion(**kwargs)

    assert create.call_count == 2
    retried_kwargs = create.call_args_list[1].kwargs
    assert "temperature" not in retried_kwargs
    assert "top_p" not in retried_kwargs
    # Non-sampling params must survive the retry.
    assert retried_kwargs["stream"] is True


def test_dispatch_sampling_fallback_reraises_non_sampling_400(openai_model_instance):
    """A 400 that does not name temperature must surface unchanged."""
    create, kwargs = _sampling_fallback_setup(
        openai_model_instance,
        "Error code: 400 - invalid request: model not found",
        sampled=True,
    )

    with patch.object(
        openai_llm_module, "_bad_request_error_type", lambda: _FakeBadRequest
    ):
        with pytest.raises(_FakeBadRequest):
            openai_model_instance._dispatch_chat_completion(**kwargs)
    assert create.call_count == 1


def test_dispatch_sampling_fallback_reraises_when_params_absent(openai_model_instance):
    """A temperature 400 on a request WITHOUT sampling params must surface.

    The params can only come from the user's __custom__ extra_body in that
    case, and silently altering user-supplied config is worse than the error.
    """
    create, kwargs = _sampling_fallback_setup(
        openai_model_instance,
        "Error code: 400 - invalid temperature: only 1 is allowed for this model",
        sampled=False,
    )

    with patch.object(
        openai_llm_module, "_bad_request_error_type", lambda: _FakeBadRequest
    ):
        with pytest.raises(_FakeBadRequest):
            openai_model_instance._dispatch_chat_completion(**kwargs)
    assert create.call_count == 1


# ---------------------------------------------------------------------------
# Tests for __call__ method
# ---------------------------------------------------------------------------

def test_call_normal_operation(openai_model_instance):
    """Test __call__ method with normal operation flow"""

    # Setup test messages with correct format
    messages = [
        {"role": "user", "content": [{"text": "Hello"}]},
        {"role": "assistant", "content": [{"text": "Hi there"}]}
    ]

    # Mock the stream response
    mock_chunk1 = MagicMock()
    mock_chunk1.choices = [MagicMock()]
    mock_chunk1.choices[0].delta.content = "Hello"
    mock_chunk1.choices[0].delta.role = "assistant"

    mock_chunk2 = MagicMock()
    mock_chunk2.choices = [MagicMock()]
    mock_chunk2.choices[0].delta.content = " world"
    mock_chunk2.choices[0].delta.role = None

    mock_chunk3 = MagicMock()
    mock_chunk3.choices = [MagicMock()]
    mock_chunk3.choices[0].delta.content = None
    mock_chunk3.choices[0].delta.role = None
    mock_chunk3.usage = MagicMock()
    mock_chunk3.usage.prompt_tokens = 10
    mock_chunk3.usage.total_tokens = 15
    # Set completion_tokens for output token count
    mock_chunk3.usage.completion_tokens = 5

    mock_stream = [mock_chunk1, mock_chunk2, mock_chunk3]

    # Mock ChatMessage.from_dict to return a mock message
    mock_result_message = MagicMock()
    mock_result_message.raw = mock_stream
    mock_result_message.role = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}) as mock_prepare, \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        # Mock the client response
        openai_model_instance.client.chat.completions.create.return_value = mock_stream

        # Call the method
        result = openai_model_instance.__call__(messages)

        # Verify the result
        assert result == mock_result_message
        mock_prepare.assert_called_once()

        # Verify observer calls
        openai_model_instance.observer.add_model_new_token.assert_any_call(
            "Hello")
        openai_model_instance.observer.add_model_new_token.assert_any_call(
            " world")
        openai_model_instance.observer.flush_remaining_tokens.assert_called_once()

        # Verify token counts were set
        assert openai_model_instance.last_input_token_count == 10
        assert openai_model_instance.last_output_token_count == 5


def test_call_with_no_think_token_addition(openai_model_instance):
    """Test __call__ method adds /no_think token to user messages"""

    # Setup test messages with user as last message
    messages = [
        {"role": "assistant", "content": [{"text": "Hi there"}]},
        {"role": "user", "content": [{"text": "Hello"}]}
    ]

    # Mock the stream response
    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = "Response"
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.usage = MagicMock()
    mock_chunk.usage.prompt_tokens = 5
    mock_chunk.usage.total_tokens = 8

    # Mock ChatMessage.from_dict to return a mock message
    mock_result_message = MagicMock()
    mock_result_message.raw = [mock_chunk]
    mock_result_message.role = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = [
            mock_chunk]

        # Call the method
        openai_model_instance.__call__(messages)

        # Verify that /no_think was added to the last user message
        assert messages[-1]["content"][-1]["text"] == "Hello"


def test_call_without_no_think_token(openai_model_instance):
    """Test __call__ method doesn't add /no_think when last message is not user"""

    # Setup test messages with assistant as last message
    messages = [
        {"role": "user", "content": [{"text": "Hello"}]},
        {"role": "assistant", "content": [{"text": "Hi there"}]}
    ]

    # Mock the stream response
    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = "Response"
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.usage = MagicMock()
    mock_chunk.usage.prompt_tokens = 5
    mock_chunk.usage.total_tokens = 8

    # Mock ChatMessage.from_dict to return a mock message
    mock_result_message = MagicMock()
    mock_result_message.raw = [mock_chunk]
    mock_result_message.role = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = [
            mock_chunk]

        # Call the method
        openai_model_instance.__call__(messages)

        # Verify that /no_think was NOT added
        assert messages[-1]["content"][-1]["text"] == "Hi there"


def test_call_stop_event_interruption(openai_model_instance):
    """Test __call__ method raises RuntimeError when stop_event is set"""

    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    # Mock the stream response
    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = "Response"
    mock_chunk.choices[0].delta.role = "assistant"

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        openai_model_instance.client.chat.completions.create.return_value = [
            mock_chunk]

        # Set the stop event before calling
        openai_model_instance.stop_event.set()

        # Call the method and expect RuntimeError
        with pytest.raises(RuntimeError, match="Model is interrupted by stop event"):
            openai_model_instance.__call__(messages)


def test_call_context_length_exceeded_error(openai_model_instance):
    """Test __call__ method handles context_length_exceeded error correctly"""

    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        # Mock the client to raise context length exceeded error
        openai_model_instance.client.chat.completions.create.side_effect = Exception(
            "context_length_exceeded: token limit exceeded")

        with pytest.raises(openai_llm_module.ModelInvocationTerminalError, match="cannot be safely rebuilt"):
            openai_model_instance.__call__(messages)


def test_provider_context_overflow_rebuilds_and_retries(openai_model_instance):
    messages = [{"role": "user", "content": [{"text": "large"}]}]
    rebuilt_messages = [{"role": "user", "content": [{"text": "smaller"}]}]
    success_chunk = make_chunk("recovered", role="assistant")
    success_chunk.usage = None
    openai_model_instance.client.chat.completions.create.side_effect = [
        Exception("context_length_exceeded: maximum context length"),
        [success_chunk],
    ]
    rebuild = MagicMock(return_value=rebuilt_messages)

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=MagicMock()):
        openai_model_instance.__call__(messages, context_rebuild=rebuild)

    rebuild.assert_called_once_with()
    assert openai_model_instance.client.chat.completions.create.call_count == 2


def test_provider_context_overflow_rejects_non_list_rebuild(openai_model_instance):
    messages = [{"role": "user", "content": [{"text": "large"}]}]
    openai_model_instance.client.chat.completions.create.side_effect = Exception(
        "context_length_exceeded: maximum context length"
    )

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        with pytest.raises(TypeError, match="must return FinalContext or a message list"):
            openai_model_instance.__call__(messages, context_rebuild=lambda: object())


def test_provider_context_overflow_stops_after_two_recovery_dispatches(openai_model_instance):
    messages = [{"role": "user", "content": [{"text": "still too large"}]}]
    openai_model_instance.client.chat.completions.create.side_effect = Exception(
        "context_length_exceeded: maximum context length"
    )

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        with pytest.raises(openai_llm_module.ModelInvocationTerminalError) as exc_info:
            openai_model_instance.__call__(
                messages,
                context_rebuild=lambda: messages,
                _overflow_recovery_ordinal=2,
            )
        assert exc_info.value.error_code is openai_llm_module.ModelErrorCode.CONTEXT_OVERFLOW


def test_provider_context_overflow_without_rebuild_is_retry_unsafe(openai_model_instance):
    messages = [{"role": "user", "content": [{"text": "large"}]}]
    openai_model_instance.client.chat.completions.create.side_effect = Exception(
        "context_length_exceeded: maximum context length"
    )

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        with pytest.raises(openai_llm_module.ModelInvocationTerminalError) as exc_info:
            openai_model_instance.__call__(messages, context_rebuild=None)
        assert exc_info.value.error_code is openai_llm_module.ModelErrorCode.CONTEXT_OVERFLOW


def test_provider_context_overflow_does_not_recover_unrelated_error(openai_model_instance):
    messages = [{"role": "user", "content": [{"text": "hello"}]}]
    rebuild = MagicMock()
    openai_model_instance.client.chat.completions.create.side_effect = Exception(
        "authentication failed"
    )

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        with pytest.raises(openai_llm_module.ModelInvocationTerminalError, match="authentication failed"):
            openai_model_instance.__call__(messages, context_rebuild=rebuild)

    rebuild.assert_not_called()


def test_call_general_exception(openai_model_instance):
    """Unknown provider failures use a stable terminal error code."""

    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        # Mock the client to raise a general exception
        openai_model_instance.client.chat.completions.create.side_effect = Exception(
            "General error")

        with pytest.raises(openai_llm_module.ModelInvocationTerminalError, match="General error"):
            openai_model_instance.__call__(messages)


def test_call_with_no_usage_info(openai_model_instance):
    """Test __call__ method handles case where usage info is None"""

    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    # Mock the stream response with no usage info
    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = "Response"
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.usage = None

    # Mock ChatMessage.from_dict to return a mock message
    mock_result_message = MagicMock()
    mock_result_message.raw = [mock_chunk]
    mock_result_message.role = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = [
            mock_chunk]

        # Call the method
        openai_model_instance.__call__(messages)

        # Verify token counts are estimated when usage is None (not set to 0)
        # The implementation estimates tokens from input/output text
        assert openai_model_instance.last_input_token_count >= 0
        assert openai_model_instance.last_output_token_count >= 0


def test_call_with_null_tokens(openai_model_instance):
    """Test __call__ method handles null tokens in stream"""

    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    # Mock the stream response with null tokens
    mock_chunk1 = MagicMock()
    mock_chunk1.choices = [MagicMock()]
    mock_chunk1.choices[0].delta.content = None
    mock_chunk1.choices[0].delta.role = "assistant"

    mock_chunk2 = MagicMock()
    mock_chunk2.choices = [MagicMock()]
    mock_chunk2.choices[0].delta.content = "Response"
    mock_chunk2.choices[0].delta.role = None
    mock_chunk2.usage = MagicMock()
    mock_chunk2.usage.prompt_tokens = 5
    mock_chunk2.usage.total_tokens = 8

    # Mock ChatMessage.from_dict to return a mock message
    mock_result_message = MagicMock()
    mock_result_message.raw = [mock_chunk1, mock_chunk2]
    mock_result_message.role = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = [
            mock_chunk1, mock_chunk2]

        # Call the method
        openai_model_instance.__call__(messages)

        # Verify that null tokens are handled correctly (not added to observer)
        openai_model_instance.observer.add_model_new_token.assert_called_once_with(
            "Response")


def test_call_with_reasoning_content(openai_model_instance):
    """Test __call__ method handles reasoning_content when it is not None"""

    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    # Mock the stream response with reasoning_content
    mock_chunk1 = MagicMock()
    mock_chunk1.choices = [MagicMock()]
    mock_chunk1.choices[0].delta.content = "Let me think about this"
    mock_chunk1.choices[0].delta.role = "assistant"
    mock_chunk1.choices[0].delta.reasoning = None
    mock_chunk1.choices[0].delta.reasoning_content = "This is a reasoning step"

    mock_chunk2 = MagicMock()
    mock_chunk2.choices = [MagicMock()]
    mock_chunk2.choices[0].delta.content = "Response"
    mock_chunk2.choices[0].delta.role = None
    mock_chunk2.choices[0].delta.reasoning = None
    mock_chunk2.choices[0].delta.reasoning_content = None
    mock_chunk2.usage = MagicMock()
    mock_chunk2.usage.prompt_tokens = 5
    mock_chunk2.usage.total_tokens = 8

    # Mock ChatMessage.from_dict to return a mock message
    mock_result_message = MagicMock()
    mock_result_message.raw = [mock_chunk1, mock_chunk2]
    mock_result_message.role = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = [
            mock_chunk1, mock_chunk2]

        # Call the method
        result = openai_model_instance.__call__(messages)

        # Verify the result
        assert result == mock_result_message

        # Verify that reasoning_content was added to observer
        openai_model_instance.observer.add_model_reasoning_content.assert_called_once_with(
            "This is a reasoning step")

        # Verify that normal tokens were also added
        openai_model_instance.observer.add_model_new_token.assert_any_call(
            "Let me think about this")
        openai_model_instance.observer.add_model_new_token.assert_any_call(
            "Response")


def test_call_with_reasoning_field(openai_model_instance):
    """Test __call__ handles providers that stream reasoning in the reasoning field."""
    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = "Response"
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.choices[0].delta.reasoning = "Alternate reasoning field"
    mock_chunk.usage = MagicMock()
    mock_chunk.usage.prompt_tokens = 5
    mock_chunk.usage.total_tokens = 8

    mock_result_message = MagicMock()
    mock_result_message.raw = [mock_chunk]
    mock_result_message.role = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = [mock_chunk]

        result = openai_model_instance.__call__(messages)

        assert result == mock_result_message
        openai_model_instance.observer.add_model_reasoning_content.assert_called_once_with(
            "Alternate reasoning field"
        )
        openai_model_instance.observer.add_model_new_token.assert_called_once_with("Response")


def test_call_with_multiple_reasoning_content_chunks(openai_model_instance):
    """Test __call__ method handles multiple chunks with reasoning_content"""

    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    # Mock the stream response with multiple reasoning_content chunks
    mock_chunk1 = MagicMock()
    mock_chunk1.choices = [MagicMock()]
    mock_chunk1.choices[0].delta.content = "Let me"
    mock_chunk1.choices[0].delta.role = "assistant"
    mock_chunk1.choices[0].delta.reasoning = None
    mock_chunk1.choices[0].delta.reasoning_content = "First reasoning step"

    mock_chunk2 = MagicMock()
    mock_chunk2.choices = [MagicMock()]
    mock_chunk2.choices[0].delta.content = " think"
    mock_chunk2.choices[0].delta.role = None
    mock_chunk2.choices[0].delta.reasoning = None
    mock_chunk2.choices[0].delta.reasoning_content = "Second reasoning step"

    mock_chunk3 = MagicMock()
    mock_chunk3.choices = [MagicMock()]
    mock_chunk3.choices[0].delta.content = " about this"
    mock_chunk3.choices[0].delta.role = None
    mock_chunk3.choices[0].delta.reasoning = None
    mock_chunk3.choices[0].delta.reasoning_content = None
    mock_chunk3.usage = MagicMock()
    mock_chunk3.usage.prompt_tokens = 5
    mock_chunk3.usage.total_tokens = 8

    # Mock ChatMessage.from_dict to return a mock message
    mock_result_message = MagicMock()
    mock_result_message.raw = [mock_chunk1, mock_chunk2, mock_chunk3]
    mock_result_message.role = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = [
            mock_chunk1, mock_chunk2, mock_chunk3]

        # Call the method
        result = openai_model_instance.__call__(messages)

        # Verify the result
        assert result == mock_result_message

        # Verify that all reasoning_content chunks were added to observer
        openai_model_instance.observer.add_model_reasoning_content.assert_any_call(
            "First reasoning step")
        openai_model_instance.observer.add_model_reasoning_content.assert_any_call(
            "Second reasoning step")

        # Verify that normal tokens were also added
        openai_model_instance.observer.add_model_new_token.assert_any_call(
            "Let me")
        openai_model_instance.observer.add_model_new_token.assert_any_call(
            " think")
        openai_model_instance.observer.add_model_new_token.assert_any_call(
            " about this")


def test_call_with_reasoning_content_only(openai_model_instance):
    """Test __call__ method handles chunks with only reasoning_content (no content)"""

    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    # Mock the stream response with only reasoning_content
    mock_chunk1 = MagicMock()
    mock_chunk1.choices = [MagicMock()]
    mock_chunk1.choices[0].delta.content = None
    mock_chunk1.choices[0].delta.role = "assistant"
    mock_chunk1.choices[0].delta.reasoning = None
    mock_chunk1.choices[0].delta.reasoning_content = "Pure reasoning content"

    mock_chunk2 = MagicMock()
    mock_chunk2.choices = [MagicMock()]
    mock_chunk2.choices[0].delta.content = "Final response"
    mock_chunk2.choices[0].delta.role = None
    mock_chunk2.choices[0].delta.reasoning = None
    mock_chunk2.choices[0].delta.reasoning_content = None
    mock_chunk2.usage = MagicMock()
    mock_chunk2.usage.prompt_tokens = 5
    mock_chunk2.usage.total_tokens = 8

    # Mock ChatMessage.from_dict to return a mock message
    mock_result_message = MagicMock()
    mock_result_message.raw = [mock_chunk1, mock_chunk2]
    mock_result_message.role = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = [
            mock_chunk1, mock_chunk2]

        # Call the method
        result = openai_model_instance.__call__(messages)

        # Verify the result
        assert result == mock_result_message

        # Verify that reasoning_content was added to observer
        openai_model_instance.observer.add_model_reasoning_content.assert_called_once_with(
            "Pure reasoning content")

        # Verify that only the non-null content token was added
        openai_model_instance.observer.add_model_new_token.assert_called_once_with(
            "Final response")


@pytest.mark.parametrize("content_preview_enabled", [False, True])
def test_call_rejects_reasoning_only_response_and_records_diagnostics(
    openai_model_instance, caplog, content_preview_enabled
):
    """A reasoning stream that exhausts its budget must not become an empty success."""
    messages = [{"role": "user", "content": [{"text": "Hello"}]}]
    openai_model_instance.diagnostic_chunks_enabled = content_preview_enabled

    reasoning_chunk = MagicMock()
    reasoning_chunk.choices = [MagicMock()]
    reasoning_chunk.choices[0].delta.content = None
    reasoning_chunk.choices[0].delta.role = "assistant"
    reasoning_chunk.choices[0].delta.reasoning = None
    reasoning_chunk.choices[0].delta.reasoning_content = "Internal reasoning"
    reasoning_chunk.choices[0].finish_reason = None
    reasoning_chunk.usage = None

    final_chunk = MagicMock()
    final_chunk.choices = [MagicMock()]
    final_chunk.choices[0].delta.content = None
    final_chunk.choices[0].delta.role = None
    final_chunk.choices[0].delta.reasoning = None
    final_chunk.choices[0].delta.reasoning_content = None
    final_chunk.choices[0].finish_reason = "length"
    final_chunk.usage = MagicMock(prompt_tokens=10, completion_tokens=20)

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        openai_model_instance.client.chat.completions.create.return_value = [
            reasoning_chunk,
            final_chunk,
        ]

        with pytest.raises(
            openai_llm_module.ModelInvocationTerminalError,
            match="finish_reason=length",
        ) as exc_info:
            openai_model_instance.__call__(messages)
        assert exc_info.value.error_code is openai_llm_module.ModelErrorCode.EMPTY_RESPONSE_EXHAUSTED

    diagnostics = openai_model_instance.last_response_diagnostics
    assert diagnostics["finish_reason"] == "length"
    assert diagnostics["content_char_count"] == 0
    assert diagnostics["reasoning_chunk_count"] == 1
    assert diagnostics["reasoning_char_count"] == len("Internal reasoning")
    assert diagnostics["output_tokens"] == 20
    assert diagnostics["reasoning_only_budget_exhausted"] is True
    assert "event=empty_model_response" in caplog.text
    assert f"attempt_id={openai_model_instance.last_attempt_id}" in caplog.text
    assert "output_tokens=20" in caplog.text
    assert "Internal reasoning" not in caplog.text
    assert ('"chunks"' in caplog.text) is content_preview_enabled
    assert "request_fingerprint" in caplog.text


def test_call_with_reasoning_content_and_content_together(openai_model_instance):
    """Test __call__ method handles chunks with both reasoning_content and content simultaneously"""

    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    # Mock the stream response with both reasoning_content and content
    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = "Response text"
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.choices[0].delta.reasoning = None
    mock_chunk.choices[0].delta.reasoning_content = "Reasoning alongside content"
    mock_chunk.usage = MagicMock()
    mock_chunk.usage.prompt_tokens = 5
    mock_chunk.usage.total_tokens = 8

    # Mock ChatMessage.from_dict to return a mock message
    mock_result_message = MagicMock()
    mock_result_message.raw = [mock_chunk]
    mock_result_message.role = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = [
            mock_chunk]

        # Call the method
        result = openai_model_instance.__call__(messages)

        # Verify the result
        assert result == mock_result_message

        # Verify that both reasoning_content and content were processed
        openai_model_instance.observer.add_model_reasoning_content.assert_called_once_with(
            "Reasoning alongside content")
        openai_model_instance.observer.add_model_new_token.assert_called_once_with(
            "Response text")


# ---------------------------------------------------------------------------
# Tests for __init__ with ssl_verify parameter
# ---------------------------------------------------------------------------

def test_init_with_ssl_verify_false():
    """Test __init__ method creates http_client when ssl_verify=False"""

    observer = MagicMock()

    # Mock DefaultHttpxClient from openai module
    with patch("openai.DefaultHttpxClient") as mock_httpx_client:
        mock_httpx_client.return_value = MagicMock()

        # Create model with ssl_verify=False
        model = ImportedOpenAIModel(observer=observer, ssl_verify=False)

        mock_httpx_client.assert_called_once()
        kwargs = mock_httpx_client.call_args.kwargs
        assert kwargs["verify"] is False
        assert kwargs["timeout"].connect == 10.0
        assert kwargs["timeout"].read == 60.0
        assert kwargs["timeout"].write == 30.0
        assert kwargs["timeout"].pool == 10.0


def test_init_with_ssl_verify_true():
    """Default SSL mode still applies finite HTTP phase timeouts."""

    observer = MagicMock()

    # Mock DefaultHttpxClient from openai module
    with patch("openai.DefaultHttpxClient") as mock_httpx_client:
        # Create model with ssl_verify=True (default)
        model = ImportedOpenAIModel(observer=observer, ssl_verify=True)

        mock_httpx_client.assert_called_once()
        kwargs = mock_httpx_client.call_args.kwargs
        assert kwargs["verify"] is True
        assert kwargs["timeout"].read == 60.0


def test_cmsr_001_init_disables_hidden_openai_transport_retries():
    captured = {}

    def fake_base_init(self, *args, **kwargs):
        captured.update(kwargs)
        self.client = SimpleNamespace()

    with patch.object(
        openai_llm_module.OpenAIServerModel,
        "__init__",
        fake_base_init,
    ):
        ImportedOpenAIModel(observer=MagicMock())

    assert captured["client_kwargs"]["max_retries"] == 0


def test_ut_sdk_tlm_035_falls_back_to_public_httpx_timeout_for_test_double():
    """Use public httpx when the injected OpenAI client has no HTTP base."""

    class SDKTimeout:
        def __init__(self, *, connect, read, write, pool):
            self.connect = connect
            self.read = read
            self.write = write
            self.pool = pool

    with patch.object(openai_llm_module.httpx, "Timeout", SDKTimeout), \
            patch("openai.DefaultHttpxClient") as mock_httpx_client:
        ImportedOpenAIModel(observer=MagicMock(), ssl_verify=True)

    timeout = mock_httpx_client.call_args.kwargs["timeout"]
    assert isinstance(timeout, SDKTimeout)
    assert (timeout.connect, timeout.read, timeout.write, timeout.pool) == (
        10.0, 60.0, 30.0, 10.0,
    )


def test_cmsr_compatible_timeout_uses_default_clients_http_implementation():
    """OpenAI's httpx2 client must receive an httpx2 timeout, not httpx.Timeout."""

    compatible_timeout = MagicMock()
    timeout_type = MagicMock(return_value=compatible_timeout)
    http_module = SimpleNamespace(Timeout=timeout_type)
    compatible_client_base = type("Client", (), {})
    compatible_client_base.__module__ = "httpx2._client"
    default_client = type("DefaultClient", (compatible_client_base,), {})

    with patch.object(openai_llm_module.importlib, "import_module", return_value=http_module):
        result = openai_llm_module._build_compatible_http_timeout(
            default_client,
            connect=10.0,
            read=60.0,
            write=30.0,
            pool=10.0,
        )

    assert result is compatible_timeout
    timeout_type.assert_called_once_with(connect=10.0, read=60.0, write=30.0, pool=10.0)


# ---------------------------------------------------------------------------
# Tests for monitoring and token_tracker integration
# ---------------------------------------------------------------------------

def test_call_with_monitoring_and_token_tracker(openai_model_instance):
    """Test __call__ method with monitoring and token_tracker enabled"""

    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    # Create mock token_tracker
    mock_token_tracker = MagicMock()
    mock_token_tracker.record_first_token = MagicMock()
    mock_token_tracker.record_token = MagicMock()
    mock_token_tracker.record_completion = MagicMock()

    # Mock the stream response
    mock_chunk1 = MagicMock()
    mock_chunk1.choices = [MagicMock()]
    mock_chunk1.choices[0].delta.content = "Hello"
    mock_chunk1.choices[0].delta.role = "assistant"
    mock_chunk1.choices[0].delta.reasoning = None
    mock_chunk1.choices[0].delta.reasoning_content = None

    mock_chunk2 = MagicMock()
    mock_chunk2.choices = [MagicMock()]
    mock_chunk2.choices[0].delta.content = " world"
    mock_chunk2.choices[0].delta.role = None
    mock_chunk2.choices[0].delta.reasoning = None
    mock_chunk2.choices[0].delta.reasoning_content = None

    mock_chunk3 = MagicMock()
    mock_chunk3.choices = [MagicMock()]
    mock_chunk3.choices[0].delta.content = None
    mock_chunk3.choices[0].delta.role = None
    mock_chunk3.choices[0].delta.reasoning = None
    mock_chunk3.choices[0].delta.reasoning_content = None
    mock_chunk3.usage = MagicMock()
    mock_chunk3.usage.prompt_tokens = 10
    mock_chunk3.usage.completion_tokens = 5
    mock_chunk3.usage.total_tokens = 15

    mock_stream = [mock_chunk1, mock_chunk2, mock_chunk3]

    # Mock ChatMessage.from_dict
    mock_result_message = MagicMock()
    mock_result_message.raw = mock_stream
    mock_result_message.role = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = mock_stream

        # Call with _token_tracker kwarg
        result = openai_model_instance.__call__(messages, _token_tracker=mock_token_tracker)

        # Verify monitoring calls
        monitoring_manager_mock.add_span_event.assert_any_call("completion_started")
        monitoring_manager_mock.set_span_attributes.assert_called()
        monitoring_manager_mock.add_span_event.assert_any_call("completion_finished", ANY)

        # Verify token_tracker calls
        mock_token_tracker.record_first_token.assert_called_once()
        assert mock_token_tracker.record_token.call_count == 2  # "Hello" and " world"
        mock_token_tracker.record_completion.assert_called_once_with(10, 5)


def test_call_with_token_tracker_on_reasoning_content(openai_model_instance):
    """Test __call__ method tracks first token on reasoning_content"""

    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    # Create mock token_tracker
    mock_token_tracker = MagicMock()
    mock_token_tracker.record_first_token = MagicMock()
    mock_token_tracker.record_token = MagicMock()
    mock_token_tracker.record_completion = MagicMock()

    # Mock the stream response with reasoning_content first
    mock_chunk1 = MagicMock()
    mock_chunk1.choices = [MagicMock()]
    mock_chunk1.choices[0].delta.content = None
    mock_chunk1.choices[0].delta.role = "assistant"
    mock_chunk1.choices[0].delta.reasoning = None
    mock_chunk1.choices[0].delta.reasoning_content = "Thinking..."

    mock_chunk2 = MagicMock()
    mock_chunk2.choices = [MagicMock()]
    mock_chunk2.choices[0].delta.content = "Response"
    mock_chunk2.choices[0].delta.role = None
    mock_chunk2.choices[0].delta.reasoning = None
    mock_chunk2.choices[0].delta.reasoning_content = None
    mock_chunk2.usage = MagicMock()
    mock_chunk2.usage.prompt_tokens = 5
    mock_chunk2.usage.completion_tokens = 3
    mock_chunk2.usage.total_tokens = 8

    mock_stream = [mock_chunk1, mock_chunk2]

    # Mock ChatMessage.from_dict
    mock_result_message = MagicMock()
    mock_result_message.raw = mock_stream
    mock_result_message.role = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = mock_stream

        # Call with _token_tracker kwarg
        result = openai_model_instance.__call__(messages, _token_tracker=mock_token_tracker)

        # Verify token_tracker.record_first_token was called when reasoning_content was received
        mock_token_tracker.record_first_token.assert_called()
        mock_token_tracker.record_token.assert_called_once_with("Response")


def test_call_with_stop_event_and_token_tracker(openai_model_instance):
    """Test __call__ method adds monitoring event when stop_event is set with token_tracker"""

    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    # Create mock token_tracker
    mock_token_tracker = MagicMock()

    # Mock the stream response
    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = "Response"
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.choices[0].delta.reasoning = None
    mock_chunk.choices[0].delta.reasoning_content = None

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        openai_model_instance.client.chat.completions.create.return_value = [mock_chunk]

        # Set the stop event before calling
        openai_model_instance.stop_event.set()

        # Call the method with token_tracker and expect RuntimeError
        with pytest.raises(RuntimeError, match="Model is interrupted by stop event"):
            openai_model_instance.__call__(messages, _token_tracker=mock_token_tracker)

        # Verify monitoring event was added
        monitoring_manager_mock.add_span_event.assert_any_call("model_stopped", {"reason": "stop_event_set"})


def test_call_exception_with_token_tracker(openai_model_instance):
    """Test __call__ method adds error event when exception occurs with token_tracker"""

    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    # Create mock token_tracker
    mock_token_tracker = MagicMock()
    openai_model_instance.client.api_key = "synthetic-provider-key"

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        # Mock the client to raise an exception
        openai_model_instance.client.chat.completions.create.side_effect = _StatusErr(
            401, "Invalid credential synthetic-provider-key"
        )

        # Call the method with token_tracker and expect exception
        with pytest.raises(openai_llm_module.ModelInvocationTerminalError, match=r"Invalid credential \[redacted\]"):
            openai_model_instance.__call__(messages, _token_tracker=mock_token_tracker)

        # Verify error event was added
        monitoring_manager_mock.add_span_event.assert_any_call(
            "error_occurred",
            {"error_type": "_StatusErr", "http_status": 401, "error_message": "Invalid credential [redacted]"},
        )


def test_call_context_length_exceeded_with_token_tracker(openai_model_instance):
    """Test __call__ method adds error event for context_length_exceeded with token_tracker"""

    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    # Create mock token_tracker
    mock_token_tracker = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        # Mock the client to raise context length exceeded error
        openai_model_instance.client.chat.completions.create.side_effect = Exception(
            "context_length_exceeded: token limit exceeded")

        # Call the method with token_tracker and expect exception
        with pytest.raises(openai_llm_module.ModelInvocationTerminalError, match="cannot be safely rebuilt"):
            openai_model_instance.__call__(messages, _token_tracker=mock_token_tracker)

        # Verify error event was added
        monitoring_manager_mock.add_span_event.assert_any_call("error_occurred", ANY)

def test_call_with_chatmessage_instance_passed_through(openai_model_instance):
    """Passing a ChatMessage instance should be preserved and passed to _prepare_completion_kwargs."""

    # Create a ChatMessage instance (should be preserved as-is)
    chat_msg = mock_models_module.ChatMessage(role="user", content=[{"text": "Hello"}])

    captured = {}

    def fake_prepare_completion_kwargs(messages=None, **kwargs):
        captured["messages"] = messages
        return {}

    # Prepare a simple stream response to satisfy __call__ output handling
    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = "Response"
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.usage = MagicMock()
    mock_chunk.usage.prompt_tokens = 1
    mock_chunk.usage.completion_tokens = 1

    mock_result_message = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", side_effect=fake_prepare_completion_kwargs), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = [mock_chunk]
        result = openai_model_instance.__call__([chat_msg])

    # Ensure the same ChatMessage object instance was passed through unchanged
    assert "messages" in captured
    assert captured["messages"][0] is chat_msg

    # Ensure the final returned message is the constructed result (from_dict used for output)
    assert result == mock_result_message

def test_call_invalid_dict_message_raises_value_error(openai_model_instance):
    """Passing a dict missing 'content' should raise ValueError during normalization."""
    messages = [{"role": "user"}]  # missing 'content'
    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        with pytest.raises(ValueError, match="Each message dict must include 'role' and 'content'."):
            openai_model_instance.__call__(messages)


def test_call_invalid_message_type_raises_type_error(openai_model_instance):
    """Passing a message that is neither dict nor ChatMessage should raise TypeError."""
    messages = [42]  # invalid type
    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        with pytest.raises(TypeError, match="Messages must be ChatMessage or dict objects."):
            openai_model_instance.__call__(messages)


# ---------------------------------------------------------------------------
# Tests for API response type validation
# ---------------------------------------------------------------------------


def test_call_api_returns_string_raises_value_error(openai_model_instance):
    """A provider error string is classified without exposing its content."""
    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        openai_model_instance.retry_config = _retry_model_config()
        # Mock the client to return a string instead of a stream
        openai_model_instance.client.chat.completions.create.return_value = "error: rate limit exceeded"

        with pytest.raises(openai_llm_module.ModelInvocationTerminalError, match="LLM API returned error string: error: rate limit exceeded"):
            openai_model_instance.__call__(messages)


def test_call_api_returns_dict_with_error_raises_value_error(openai_model_instance):
    """API returning a dict with 'error' field should raise ValueError with the error content."""
    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        openai_model_instance.retry_config = _retry_model_config()
        # Mock the client to return a dict error response
        openai_model_instance.client.chat.completions.create.return_value = {"error": "rate limit exceeded"}

        with pytest.raises(openai_llm_module.ModelInvocationTerminalError, match="LLM API returned error: rate limit exceeded"):
            openai_model_instance.__call__(messages)


def test_call_api_returns_dict_with_message_raises_value_error(openai_model_instance):
    """API returning a dict with 'message' field should raise ValueError with the message content."""
    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        openai_model_instance.retry_config = _retry_model_config()
        # Mock the client to return a dict with 'message' field
        openai_model_instance.client.chat.completions.create.return_value = {"message": "invalid api key"}

        with pytest.raises(openai_llm_module.ModelInvocationTerminalError, match="LLM API returned error: invalid api key"):
            openai_model_instance.__call__(messages)


def test_call_api_returns_plain_dict_raises_value_error(openai_model_instance):
    """API returning a plain dict without error/message fields should raise ValueError."""
    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        openai_model_instance.retry_config = _retry_model_config()
        # Mock the client to return a plain dict
        openai_model_instance.client.chat.completions.create.return_value = {"status": "fail"}

        with pytest.raises(openai_llm_module.ModelInvocationTerminalError, match="LLM API returned error:"):
            openai_model_instance.__call__(messages)


# ---------------------------------------------------------------------------
# Tests for non-standard chunk handling
# ---------------------------------------------------------------------------


def test_call_chunk_without_choices_attribute_continues_processing(openai_model_instance, caplog):
    """Chunks without 'choices' attribute should be skipped with a warning."""
    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    # Mock the stream response with a mix of normal chunks and non-standard chunks
    mock_chunk1 = MagicMock()
    mock_chunk1.choices = [MagicMock()]
    mock_chunk1.choices[0].delta.content = "Hello"
    mock_chunk1.choices[0].delta.role = "assistant"

    # Non-standard chunk without 'choices' attribute (string-like error)
    non_standard_chunk = "error: something went wrong"

    mock_chunk2 = MagicMock()
    mock_chunk2.choices = [MagicMock()]
    mock_chunk2.choices[0].delta.content = " world"
    mock_chunk2.choices[0].delta.role = None
    mock_chunk2.usage = MagicMock()
    mock_chunk2.usage.prompt_tokens = 5
    mock_chunk2.usage.completion_tokens = 5
    mock_chunk2.usage.total_tokens = 10

    # Mock ChatMessage.from_dict to return a mock message
    mock_result_message = MagicMock()
    mock_result_message.raw = [mock_chunk1, non_standard_chunk, mock_chunk2]
    mock_result_message.role = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = [
            mock_chunk1, non_standard_chunk, mock_chunk2]

        # Call should complete without raising exception
        result = openai_model_instance.__call__(messages)

        # Verify normal chunks were processed
        openai_model_instance.observer.add_model_new_token.assert_any_call("Hello")
        openai_model_instance.observer.add_model_new_token.assert_any_call(" world")


def test_call_chunk_without_choices_attribute_empty_choices_continues(openai_model_instance):
    """Chunks with 'choices' but empty choices list should continue processing."""
    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    # Mock the stream response with an empty choices chunk
    mock_chunk1 = MagicMock()
    mock_chunk1.choices = []  # Empty choices

    mock_chunk2 = MagicMock()
    mock_chunk2.choices = [MagicMock()]
    mock_chunk2.choices[0].delta.content = "Response"
    mock_chunk2.choices[0].delta.role = "assistant"
    mock_chunk2.usage = MagicMock()
    mock_chunk2.usage.prompt_tokens = 5
    mock_chunk2.usage.completion_tokens = 5
    mock_chunk2.usage.total_tokens = 10

    # Mock ChatMessage.from_dict to return a mock message
    mock_result_message = MagicMock()
    mock_result_message.raw = [mock_chunk1, mock_chunk2]
    mock_result_message.role = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = [mock_chunk1, mock_chunk2]

        # Call should complete without raising exception
        result = openai_model_instance.__call__(messages)

        # Verify normal chunk was processed
        openai_model_instance.observer.add_model_new_token.assert_called_with("Response")

# ---------------------------------------------------------------------------
# Tests for monitoring wrapper in __init__
# ---------------------------------------------------------------------------


def test_init_client_wrapped_with_monitored_client():
    """When model_id is set, __init__ wraps self.client with _MonitoredClient."""
    _MonitoredClient = openai_llm_module._MonitoredClient
    observer = MagicMock()
    model = ImportedOpenAIModel(
        observer=observer, model_id="test-model",
        api_base="http://localhost", api_key="k")
    assert isinstance(model.client, _MonitoredClient)


def test_init_display_name_sets_context_variable():
    """When display_name is provided, _monitoring_display_name context var is set."""
    _monitoring_display_name = openai_llm_module._monitoring_display_name
    observer = MagicMock()
    model = ImportedOpenAIModel(
        observer=observer, model_id="test-model",
        api_base="http://localhost", api_key="k", display_name="GPT-4")
    assert _monitoring_display_name.get() == "GPT-4"


def test_init_no_client_logs_warning():
    """When base_client is None after init, a warning is logged and client is not wrapped."""
    _MonitoredClient = openai_llm_module._MonitoredClient
    observer = MagicMock()
    model = ImportedOpenAIModel(observer=observer)
    assert not isinstance(model.client, _MonitoredClient)


def test_call_with_token_tracker_uses_provided_tracker(openai_model_instance):
    """When _token_tracker is passed, __call__ uses it instead of creating one."""
    mock_tracker = MagicMock()
    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = "hi"
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.usage = MagicMock()
    mock_chunk.usage.prompt_tokens = 1
    mock_chunk.usage.completion_tokens = 1

    mock_result_message = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = [mock_chunk]
        openai_model_instance(
            messages=[{"role": "user", "content": "hello"}], _token_tracker=mock_tracker)

    mock_tracker.record_token.assert_called()


def _context_budget_snapshot(requested_output_tokens=128):
    from nexent.core.models.capacity_budget import compute_context_budget_fingerprint

    payload = {
        "w1_fingerprint": "w1fingerprint",
        "provider": "openai",
        "model_name": "gpt-test",
        "requested_output_tokens": requested_output_tokens,
        "output_reserve_source": "model_default",
        "effective_input_limit_tokens": 1000,
        "uncertainty_reserve_tokens": 0,
        "uncertainty_reserve_basis": "none",
        "approved_profile_reserve_tokens": None,
        "compaction_trigger_ratio": 0.8,
        "compaction_trigger_ratio_source": "code_default",
        "compaction_trigger_threshold_tokens": 800,
        "compaction_target_ratio": 0.6,
        "compaction_target_ratio_source": "code_default",
        "compaction_target_tokens": 600,
        "field_sources": {},
        "warnings": [],
        "schema_version": 3,
        "resolver_version": "3.0.0",
    }
    payload["fingerprint"] = compute_context_budget_fingerprint(
        resolver_version=payload["resolver_version"],
        w1_fingerprint=payload["w1_fingerprint"],
        provider=payload["provider"],
        model_name=payload["model_name"],
        requested_output_tokens=payload["requested_output_tokens"],
        output_reserve_source=payload["output_reserve_source"],
        uncertainty_reserve_tokens=payload["uncertainty_reserve_tokens"],
        uncertainty_reserve_basis=payload["uncertainty_reserve_basis"],
        approved_profile_reserve_tokens=payload["approved_profile_reserve_tokens"],
        effective_input_limit_tokens=payload["effective_input_limit_tokens"],
        compaction_trigger_ratio=payload["compaction_trigger_ratio"],
        compaction_trigger_ratio_source=payload["compaction_trigger_ratio_source"],
        compaction_trigger_threshold_tokens=payload["compaction_trigger_threshold_tokens"],
        compaction_target_ratio=payload["compaction_target_ratio"],
        compaction_target_ratio_source=payload["compaction_target_ratio_source"],
        compaction_target_tokens=payload["compaction_target_tokens"],
        field_sources=payload["field_sources"],
        warnings=payload["warnings"],
    )
    return payload


def test_monitoring_projection_cannot_be_assigned_to_dispatch_model(
    openai_model_instance,
):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        openai_model_instance.context_budget_snapshot = {
            "provider": "openai",
            "effective_input_limit_tokens": 1000,
            "compaction_trigger_threshold_tokens": 800,
            "compaction_target_tokens": 600,
        }

    openai_model_instance.client.chat.completions.create.assert_not_called()


def test_call_with_snapshot_does_not_autofill_max_tokens_from_max_output_tokens(
    openai_model_instance,
):
    """Saved output capability and retired budget values cannot limit the wire request."""
    snapshot = _context_budget_snapshot(requested_output_tokens=8192)
    openai_model_instance.max_output_tokens = 131072
    openai_model_instance.context_budget_snapshot = snapshot

    messages = [{"role": "user", "content": [{"text": "Hi"}]}]

    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = "ok"
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.usage = MagicMock()
    mock_chunk.usage.prompt_tokens = 1
    mock_chunk.usage.total_tokens = 2
    mock_chunk.usage.completion_tokens = 1
    mock_stream = [mock_chunk]

    mock_result_message = MagicMock()
    mock_result_message.raw = mock_stream
    mock_result_message.role = MagicMock()

    with patch.object(
        openai_model_instance, "_prepare_completion_kwargs", return_value={}
    ), patch.object(
        mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message
    ):
        openai_model_instance.client.chat.completions.create.return_value = mock_stream
        openai_model_instance.__call__(messages)

    create_kwargs = openai_model_instance.client.chat.completions.create.call_args.kwargs
    assert "max_tokens" not in create_kwargs


def test_dispatch_without_w2_snapshot_omits_existing_max_tokens(openai_model_instance):
    openai_model_instance._dispatch_chat_completion(
        stream=True,
        messages=[],
        max_tokens=64,
    )

    openai_model_instance.client.chat.completions.create.assert_called_once_with(
        stream=True,
        messages=[],
    )


def test_dispatch_with_w2_snapshot_omits_requested_output_tokens(openai_model_instance):
    openai_model_instance._dispatch_chat_completion(
        context_budget_snapshot=_context_budget_snapshot(256),
        stream=True,
        messages=[],
    )

    openai_model_instance.client.chat.completions.create.assert_called_once_with(
        stream=True,
        messages=[],
    )


def test_dispatch_with_matching_caller_max_tokens_is_allowed(openai_model_instance):
    openai_model_instance._dispatch_chat_completion(
        context_budget_snapshot=_context_budget_snapshot(256),
        stream=True,
        messages=[],
        max_tokens=256,
    )

    openai_model_instance.client.chat.completions.create.assert_called_once_with(
        stream=True,
        messages=[],
    )


def test_dispatch_ignores_caller_max_tokens_override(openai_model_instance):
    openai_model_instance._dispatch_chat_completion(
        context_budget_snapshot=_context_budget_snapshot(256),
        stream=True, messages=[], max_tokens=128,
    )
    openai_model_instance.client.chat.completions.create.assert_called_once_with(
        stream=True, messages=[],
    )


def test_dispatch_rejects_tampered_w2_snapshot(openai_model_instance):
    snapshot = _context_budget_snapshot(256)
    snapshot["compaction_target_tokens"] = 999

    from nexent.core.models.capacity_budget import ContextBudgetFingerprintMismatch

    with pytest.raises(ContextBudgetFingerprintMismatch):
        openai_model_instance._dispatch_chat_completion(
            context_budget_snapshot=snapshot,
            stream=True,
            messages=[],
        )

    openai_model_instance.client.chat.completions.create.assert_not_called()


def _matching_capacity_snapshot(budget_snapshot):
    return {
        "provider": budget_snapshot["provider"],
        "model_name": budget_snapshot["model_name"],
        "capacity_fingerprint": budget_snapshot["w1_fingerprint"],
    }


def test_dispatch_accepts_matching_w1_capacity_snapshot(openai_model_instance):
    snapshot = _context_budget_snapshot(256)
    openai_model_instance._dispatch_chat_completion(
        context_budget_snapshot=snapshot,
        capacity_snapshot=_matching_capacity_snapshot(snapshot),
        stream=True,
        messages=[],
    )

    openai_model_instance.client.chat.completions.create.assert_called_once_with(
        stream=True,
        messages=[],
    )


def test_dispatch_rejects_stale_w1_fingerprint(openai_model_instance):
    snapshot = _context_budget_snapshot(256)
    capacity = _matching_capacity_snapshot(snapshot)
    capacity["capacity_fingerprint"] = "different-w1-fingerprint"

    with pytest.raises(openai_llm_module.ContextBudgetCapacityMismatch) as exc_info:
        openai_model_instance._dispatch_chat_completion(
            context_budget_snapshot=snapshot,
            capacity_snapshot=capacity,
            stream=True,
            messages=[],
        )

    assert exc_info.value.field == "w1_fingerprint"
    openai_model_instance.client.chat.completions.create.assert_not_called()


def test_dispatch_rejects_cross_provider_w2_snapshot(openai_model_instance):
    snapshot = _context_budget_snapshot(256)
    capacity = _matching_capacity_snapshot(snapshot)
    capacity["provider"] = "dashscope"

    with pytest.raises(openai_llm_module.ContextBudgetCapacityMismatch) as exc_info:
        openai_model_instance._dispatch_chat_completion(
            context_budget_snapshot=snapshot,
            capacity_snapshot=capacity,
            stream=True,
            messages=[],
        )

    assert exc_info.value.field == "provider"
    openai_model_instance.client.chat.completions.create.assert_not_called()


def test_dispatch_rejects_cross_model_w2_snapshot(openai_model_instance):
    snapshot = _context_budget_snapshot(256)
    capacity = _matching_capacity_snapshot(snapshot)
    capacity["model_name"] = "gpt-other"

    with pytest.raises(openai_llm_module.ContextBudgetCapacityMismatch) as exc_info:
        openai_model_instance._dispatch_chat_completion(
            context_budget_snapshot=snapshot,
            capacity_snapshot=capacity,
            stream=True,
            messages=[],
        )

    assert exc_info.value.field == "model_name"
    openai_model_instance.client.chat.completions.create.assert_not_called()


def test_dispatch_skips_w1_w2_consistency_when_capacity_snapshot_absent(openai_model_instance):
    snapshot = _context_budget_snapshot(256)

    openai_model_instance._dispatch_chat_completion(
        context_budget_snapshot=snapshot,
        capacity_snapshot=None,
        stream=True,
        messages=[],
    )

    openai_model_instance.client.chat.completions.create.assert_called_once_with(
        stream=True,
        messages=[],
    )


def test_context_budget_trace_attributes_are_prefixed():
    attrs = ImportedOpenAIModel._context_budget_trace_attributes(
        _context_budget_snapshot(256)
    )

    assert len(attrs["w2.budget_fingerprint"]) == 32
    assert attrs["w2.w1_fingerprint"] == "w1fingerprint"
    assert attrs["w2.requested_output_tokens"] is None
    assert attrs["context.effective_input_limit_tokens"] == 1000
    assert attrs["context.compaction_trigger_threshold_tokens"] == 800
    assert attrs["context.compaction_target_tokens"] == 600
    assert "context.compaction_target_tokens" in attrs


def test_call_without_tracker_creates_tracker(openai_model_instance):
    """When no _token_tracker is passed, __call__ creates one from monitoring manager."""
    mock_tracker = MagicMock()
    openai_model_instance._monitoring.create_token_tracker = MagicMock(return_value=mock_tracker)

    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = "hi"
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.usage = MagicMock()
    mock_chunk.usage.prompt_tokens = 1
    mock_chunk.usage.completion_tokens = 1

    mock_result_message = MagicMock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(mock_models_module.ChatMessage, "from_dict", return_value=mock_result_message):
        openai_model_instance.client.chat.completions.create.return_value = [mock_chunk]
        openai_model_instance(messages=[{"role": "user", "content": "hello"}])

    openai_model_instance._monitoring.create_token_tracker.assert_called_once()
    assert openai_model_instance._monitoring.create_token_tracker.call_args.args[0] == "dummy-model"
    mock_tracker.record_token.assert_called()


def test_call_can_defer_successful_attempt_commit_for_core_agent(openai_model_instance):
    """CoreAgent may validate a successful stream before committing it to clients."""
    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = '<final_answer>ok</final_answer>'
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.choices[0].delta.reasoning = None
    mock_chunk.choices[0].delta.reasoning_content = None
    mock_chunk.choices[0].finish_reason = "stop"
    mock_chunk.usage = MagicMock(prompt_tokens=1, completion_tokens=1)
    openai_model_instance.observer.reset_mock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        openai_model_instance.client.chat.completions.create.return_value = [mock_chunk]
        result = openai_model_instance(
            messages=[{"role": "user", "content": "hello"}],
            _token_tracker=MagicMock(),
            _defer_attempt_commit=True,
        )

    openai_model_instance.observer.begin_model_attempt.assert_called_once()
    openai_model_instance.observer.commit_model_attempt.assert_not_called()
    openai_model_instance.observer.rollback_model_attempt.assert_not_called()
    assert result.model_attempt_commit_deferred is True
    assert isinstance(result.model_attempt_id, str)
    assert result.model_attempt_number == 1


def test_call_can_suppress_semantic_repair_stream(openai_model_instance):
    """A semantic repair is observed internally without publishing raw tokens."""
    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = '<final_answer>ok</final_answer>'
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.choices[0].delta.reasoning = "internal repair reasoning"
    mock_chunk.choices[0].delta.reasoning_content = None
    mock_chunk.choices[0].finish_reason = "stop"
    mock_chunk.usage = MagicMock(prompt_tokens=1, completion_tokens=1)
    openai_model_instance.observer.reset_mock()

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        openai_model_instance.client.chat.completions.create.return_value = [mock_chunk]
        result = openai_model_instance(
            messages=[{"role": "user", "content": "repair"}],
            _token_tracker=MagicMock(),
            _defer_attempt_commit=True,
            _suppress_attempt_stream=True,
        )

    openai_model_instance.observer.begin_model_attempt.assert_not_called()
    openai_model_instance.observer.add_model_reasoning_content.assert_not_called()
    openai_model_instance.observer.add_model_new_token.assert_not_called()
    openai_model_instance.observer.flush_remaining_tokens.assert_not_called()
    openai_model_instance.observer.commit_model_attempt.assert_not_called()
    openai_model_instance.observer.rollback_model_attempt.assert_not_called()
    assert result.model_attempt_commit_deferred is False



def test_call_token_estimation_with_list_content(openai_model_instance):
    """Test __call__ method extracts text from list-formatted content when usage info is None (line 220)."""

    # Use a dict that will be normalized to ChatMessage with list content
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "Hello world"}]}
    ]

    # Mock the stream response with no usage info
    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = "Response"
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.choices[0].delta.reasoning = None
    mock_chunk.choices[0].delta.reasoning_content = None
    mock_chunk.usage = None  # No usage info to trigger token estimation

    mock_result_message = MagicMock()
    mock_result_message.raw = [mock_chunk]
    mock_result_message.role = MagicMock()

    # Don't patch from_dict so the normalization preserves list content
    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        openai_model_instance.client.chat.completions.create.return_value = [mock_chunk]

        # Call the method with dict message (will be normalized)
        result = openai_model_instance.__call__(messages)

        # Verify token counts are estimated (input text extracted from list content)
        assert openai_model_instance.last_input_token_count >= 0
        assert openai_model_instance.last_output_token_count >= 0


def test_call_context_length_exceeded_during_iteration_is_not_replayed(openai_model_instance):
    """An iteration-time overflow is unsafe because a response may have started."""

    messages = [{"role": "user", "content": [{"text": "Hello"}]}]

    # Create an iterable that raises context_length_exceeded during iteration
    def iter_that_raises():
        raise Exception("context_length_exceeded: too many tokens")
        yield  # never reached but makes this a generator

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        openai_model_instance.client.chat.completions.create.return_value = iter_that_raises()

        with pytest.raises(Exception, match="cannot be safely rebuilt"):
            openai_model_instance.__call__(messages)


def test_prompt_cache_plan_records_unknown_capability_without_payload_directive(openai_model_instance):
    openai_model_instance.model_factory = "unrecognized-provider"
    messages = [
        {"role": "system", "content": "Stable system prompt"},
        {"role": "user", "content": "Hello"},
    ]

    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = "Response"
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.choices[0].delta.reasoning = None
    mock_chunk.choices[0].delta.reasoning_content = None
    mock_chunk.usage = MagicMock()
    mock_chunk.usage.prompt_tokens = 10
    mock_chunk.usage.completion_tokens = 2

    with patch.object(
        openai_model_instance,
        "_prepare_completion_kwargs",
        return_value={"tools": [{"function": {"name": "search", "parameters": {"type": "object"}}}]},
    ):
        openai_model_instance.client.chat.completions.create.return_value = [mock_chunk]
        openai_model_instance.__call__(messages)

    create_kwargs = openai_model_instance.client.chat.completions.create.call_args.kwargs
    assert "cache_control" not in str(create_kwargs)
    assert openai_model_instance.last_provider_cache_advice.supported is False
    assert openai_model_instance.last_prompt_cache_usage.provider_cache_hit is False


def test_prompt_cache_usage_extracts_openai_cached_tokens(openai_model_instance):
    openai_model_instance.prompt_cache = {"mode": "openai_automatic", "enabled": True}

    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = "Response"
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.choices[0].delta.reasoning = None
    mock_chunk.choices[0].delta.reasoning_content = None
    mock_chunk.usage = MagicMock()
    mock_chunk.usage.prompt_tokens = 100
    mock_chunk.usage.completion_tokens = 5
    mock_chunk.usage.prompt_tokens_details = MagicMock()
    mock_chunk.usage.prompt_tokens_details.cached_tokens = 40

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        openai_model_instance.client.chat.completions.create.return_value = [mock_chunk]
        openai_model_instance.__call__([
            {"role": "system", "content": "Stable"},
            {"role": "user", "content": "Hello"},
        ])

    assert openai_model_instance.last_provider_cache_advice.supported is True
    assert openai_model_instance.last_cached_input_token_count == 40
    assert openai_model_instance.last_prompt_cache_usage.uncached_input_tokens == 60
    assert openai_model_instance.last_prompt_cache_usage.provider_cache_hit is True
    assert openai_model_instance.last_prompt_cache_usage.estimated_saved_input_tokens == 0


def test_provider_adapter_preserves_context_manager_tool_order(openai_model_instance):
    openai_model_instance.model_factory = "openai"
    openai_model_instance.prompt_cache = {"mode": "openai_automatic", "enabled": True}

    mock_chunk = MagicMock()
    mock_chunk.choices = [MagicMock()]
    mock_chunk.choices[0].delta.content = "ok"
    mock_chunk.choices[0].delta.role = "assistant"
    mock_chunk.choices[0].delta.reasoning = None
    mock_chunk.choices[0].delta.reasoning_content = None
    mock_chunk.choices[0].finish_reason = "stop"
    mock_chunk.usage = MagicMock(prompt_tokens=1, completion_tokens=1)
    tools = [
        {"type": "function", "function": {"name": "zebra"}},
        {"type": "function", "function": {"name": "alpha"}},
    ]
    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={"tools": tools}):
        openai_model_instance.client.chat.completions.create.return_value = [mock_chunk]
        openai_model_instance.__call__([{"role": "system", "content": "Stable"}])

    create_kwargs = openai_model_instance.client.chat.completions.create.call_args.kwargs
    assert create_kwargs["tools"] == tools
    assert create_kwargs["stream"] is True
    assert openai_model_instance.last_provider_cache_advice.supported is True


# ---------------------------------------------------------------------------
# Tests for retry-with-exponential-backoff in OpenAIModel.__call__
# ---------------------------------------------------------------------------


class _StatusErr(Exception):
    """Minimal stand-in for an OpenAI-style error exposing status_code."""

    def __init__(self, status_code: int, message: str = ""):
        super().__init__(message or f"HTTP {status_code}")
        self.status_code = status_code


def _make_content_chunk(content: str = "hi"):
    chunk = MagicMock()
    chunk.choices = [MagicMock()]
    chunk.choices[0].delta.content = content
    chunk.choices[0].delta.role = "assistant"
    chunk.choices[0].delta.reasoning = None
    chunk.choices[0].delta.reasoning_content = None
    chunk.usage = MagicMock()
    chunk.usage.prompt_tokens = 1
    chunk.usage.completion_tokens = 1
    return chunk


def _retry_model_config(max_attempts: int = 3, backoff_base: float = 0.0):
    """Build a ModelRetryConfig with no real sleep so tests run fast."""
    from nexent.core.models.retry import ModelRetryConfig

    return ModelRetryConfig(
        max_attempts=max_attempts,
        backoff_base_seconds=backoff_base,
        max_backoff_seconds=backoff_base,
        jitter=False,
    )


@pytest.mark.parametrize("error_usage", [True, False])
def test_retry_succeeds_after_transient_failure(openai_model_instance, error_usage):
    """A 503 on the first attempt must be retried and succeed on the next."""
    from nexent.core.model_service.turn_usage import TurnMetrics, turn_usage_scope

    calls = {"n": 0}
    metrics = TurnMetrics("legacy")

    def fake_create(stream=True, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            error = _StatusErr(503, "Service Unavailable")
            error.response = MagicMock()
            if error_usage:
                error.response.json.return_value = {"usage": {"prompt_tokens": 4, "completion_tokens": 1}}
            else:
                error.response.json.side_effect = ValueError("invalid JSON")
            raise error
        chunk = _make_content_chunk("ok")
        chunk.usage.model_dump.return_value = {"prompt_tokens": 1, "completion_tokens": 1}
        return [chunk]

    openai_model_instance.retry_config = _retry_model_config()
    openai_model_instance.client.chat.completions.create.side_effect = fake_create

    with turn_usage_scope(metrics, "root"):
        result = openai_model_instance.__call__([{"role": "user", "content": "hello"}])

    assert calls["n"] == 2
    assert openai_model_instance.last_retry_count == 1
    assert result is not None
    usage = metrics.finish()["usage"]
    assert usage["total_tokens"] == (7 if error_usage else 2)
    assert usage["coverage"]["total"] == ("complete" if error_usage else "partial")


def test_retry_exhausts_after_max_attempts(openai_model_instance, caplog):
    """Repeated 503 responses exhaust retries without logging provider text."""
    calls = {"n": 0}
    max_attempts = 3
    openai_model_instance.client.api_key = "synthetic-provider-key"

    def fake_create(stream=True, **kwargs):
        calls["n"] += 1
        raise _StatusErr(503, "Service unavailable for synthetic-provider-key")

    openai_model_instance.retry_config = _retry_model_config(max_attempts=max_attempts)
    openai_model_instance.client.chat.completions.create.side_effect = fake_create

    with pytest.raises(openai_llm_module.ModelInvocationTerminalError) as exc_info:
        openai_model_instance.__call__([{"role": "user", "content": "hello"}])

    assert exc_info.value.error_code is openai_llm_module.ModelErrorCode.SERVICE_UNAVAILABLE
    assert exc_info.value.attempts == max_attempts
    assert calls["n"] == max_attempts
    assert openai_model_instance.last_retry_count == max_attempts - 1
    assert "event=model_retry_exhausted" in caplog.text
    assert "synthetic-provider-key" not in caplog.text
    assert "Service unavailable for [redacted]" in caplog.text
    assert str(exc_info.value) == "Service unavailable for [redacted]"
    assert "synthetic-provider-key" not in "".join(traceback.format_exception(exc_info.value))


def test_cmsr_001_default_retry_budget_makes_exactly_five_physical_calls(
    openai_model_instance,
):
    calls = {"n": 0}

    def fake_create(stream=True, **kwargs):
        calls["n"] += 1
        raise _StatusErr(503, "Service Unavailable")

    openai_model_instance.retry_config = openai_llm_module.ModelRetryConfig(
        backoff_base_seconds=0,
        max_backoff_seconds=0,
        jitter=False,
    )
    openai_model_instance.client.chat.completions.create.side_effect = fake_create

    with pytest.raises(openai_llm_module.ModelInvocationTerminalError) as exc_info:
        openai_model_instance.__call__([{"role": "user", "content": "hello"}])

    assert calls["n"] == 5
    assert exc_info.value.attempts == 5


@pytest.mark.parametrize(
    ("failure", "expected_code"),
    [
        (_StatusErr(401, "Unauthorized"), openai_llm_module.ModelErrorCode.AUTHENTICATION_ERROR),
        (_StatusErr(400, "Bad request"), openai_llm_module.ModelErrorCode.INVALID_REQUEST),
        (RuntimeError("unclassified provider bug"), openai_llm_module.ModelErrorCode.UNKNOWN_ERROR),
    ],
)
def test_non_retryable_fails_immediately(openai_model_instance, failure, expected_code):
    """Authentication, request and unknown failures must fail on the first call."""
    calls = {"n": 0}

    def fake_create(stream=True, **kwargs):
        calls["n"] += 1
        raise failure

    openai_model_instance.retry_config = _retry_model_config()
    openai_model_instance.client.chat.completions.create.side_effect = fake_create

    with pytest.raises(openai_llm_module.ModelInvocationTerminalError) as exc_info:
        openai_model_instance.__call__([{"role": "user", "content": "hello"}])

    assert exc_info.value.error_code is expected_code
    assert calls["n"] == 1


def test_cmsr_002_retry_after_controls_retry_wait(openai_model_instance):
    calls = {"n": 0}
    rate_limit = _StatusErr(429, "Rate limit")
    rate_limit.response = SimpleNamespace(headers={"Retry-After": "3.5"})

    def fake_create(stream=True, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise rate_limit
        return [_make_content_chunk("ok")]

    wait_event = MagicMock()
    wait_event.is_set.return_value = False
    openai_model_instance.stop_event = wait_event
    openai_model_instance.retry_config = _retry_model_config(backoff_base=1.0)
    openai_model_instance.client.chat.completions.create.side_effect = fake_create

    result = openai_model_instance.__call__([{"role": "user", "content": "hello"}])

    assert result is not None
    wait_event.wait.assert_called_once_with(3.5)


@pytest.mark.parametrize("max_attempts", [1, 3, 5])
def test_reasoning_only_stop_response_has_one_retry_within_shared_budget(openai_model_instance, max_attempts):
    """An empty stop gets at most one retry within the configured total budget."""
    calls = {"n": 0}

    def fake_create(stream=True, **kwargs):
        calls["n"] += 1
        chunk = _make_content_chunk(None)
        chunk.choices[0].delta.content = None
        chunk.choices[0].finish_reason = "stop"
        chunk.usage = MagicMock(prompt_tokens=1, completion_tokens=1)
        return [chunk]

    openai_model_instance.retry_config = _retry_model_config(max_attempts=max_attempts)
    openai_model_instance.client.chat.completions.create.side_effect = fake_create

    with pytest.raises(openai_llm_module.ModelInvocationTerminalError) as exc_info:
        openai_model_instance.__call__([{"role": "user", "content": "hello"}])

    assert exc_info.value.error_code is openai_llm_module.ModelErrorCode.EMPTY_RESPONSE_EXHAUSTED
    assert calls["n"] == min(2, max_attempts)


@pytest.mark.parametrize("provider_id", ["OpenAI-API-Compatible", "deepseek", "openai"])
def test_explicit_toggle_wire_overrides_models_dev_without_changing_effort(openai_model_instance, provider_id):
    openai_model_instance.reasoning_capability = {
        "source": "models_dev", "provider_id": provider_id,
        "wire_format": "reasoning_effort", "toggle_wire_format": "thinking_object",
    }
    profile = openai_model_instance._reasoning_wire_profile()
    assert profile == {"effort": "reasoning_effort", "budget": None, "toggle": "thinking_object"}
    assert openai_model_instance._translate_thinking_flag({"enable_thinking": False}) == {
        "thinking": {"type": "disabled"},
    }


def test_reasoning_only_stop_response_recovers_on_retry(openai_model_instance):
    calls = {"n": 0}

    def fake_create(stream=True, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            chunk = _make_content_chunk(None)
            chunk.choices[0].finish_reason = "stop"
            return [chunk]
        chunk = _make_content_chunk("Recovered response")
        chunk.choices[0].finish_reason = "stop"
        return [chunk]

    openai_model_instance.retry_config = _retry_model_config()
    openai_model_instance.client.chat.completions.create.side_effect = fake_create

    openai_model_instance.__call__([{"role": "user", "content": "hello"}])

    openai_model_instance.observer.add_model_new_token.assert_called_with("Recovered response")
    assert openai_model_instance.last_response_diagnostics["content_char_count"] == len(
        "Recovered response"
    )
    assert calls["n"] == 2
    assert openai_model_instance.last_retry_count == 1


def test_oc_033_empty_response_retry_can_be_disabled_for_one_call(openai_model_instance):
    """A disabled CodeAgent call rolls back its first empty generation and stops."""
    calls = {"n": 0}

    def fake_create(stream=True, **kwargs):
        calls["n"] += 1
        chunk = _make_content_chunk(None)
        chunk.choices[0].finish_reason = "stop"
        return [chunk]

    openai_model_instance.retry_config = _retry_model_config()
    openai_model_instance.client.chat.completions.create.side_effect = fake_create

    with pytest.raises(openai_llm_module.ModelInvocationTerminalError) as exc_info:
        openai_model_instance.__call__(
            [{"role": "user", "content": "hello"}],
            _retry_empty_response=False,
        )

    assert exc_info.value.error_code is openai_llm_module.ModelErrorCode.EMPTY_RESPONSE_EXHAUSTED
    assert exc_info.value.attempts == 1
    assert calls["n"] == 1
    openai_model_instance.observer.rollback_model_attempt.assert_called_once()
    openai_model_instance.observer.commit_model_attempt.assert_not_called()


def test_reasoning_only_retry_is_interrupted_by_stop_event(openai_model_instance):
    def fake_create(stream=True, **kwargs):
        chunk = _make_content_chunk(None)
        chunk.choices[0].finish_reason = "stop"
        return [chunk]

    openai_model_instance.stop_event = MagicMock()
    openai_model_instance.stop_event.is_set.side_effect = [False, False, True]
    openai_model_instance.retry_config = _retry_model_config()
    openai_model_instance.client.chat.completions.create.side_effect = fake_create

    with pytest.raises(RuntimeError, match="Model is interrupted by stop event"):
        openai_model_instance.__call__([{"role": "user", "content": "hello"}])

    assert openai_model_instance.last_retry_count == 1


# ---------------------------------------------------------------------------
# Coverage gap tests – target Codecov patch coverage from 89% → 90%+
#
# Missing lines targeted:
#   L119-124  legacy max_tokens→max_output_tokens conversion
#   L136      timeout_seconds set into client_config (with ssl_verify=False)
#   L270      extra_body passed to completion_kwargs
#   L288      max_output_tokens set when budget=None and not in kwargs
#   L314      context_evidence monitoring span attributes
#   L425-428  stop_event inside streaming loop with token_tracker present
#   L460      string content path in input_text extraction
#   L590      stop_event check during retry backoff wait
#   L652      all-None capacity_snapshot early return in _check_capacity_consistency
#   L679      canonical ContextBudgetSnapshot passthrough
#   L683      _resolve_budget_snapshot TypeError for invalid type
# ---------------------------------------------------------------------------

def test_init_legacy_max_tokens_converted_to_max_output_tokens():
    """When max_output_tokens is None and max_tokens is set, legacy alias kicks in (L119-124)."""
    observer = MagicMock()
    model = ImportedOpenAIModel(
        observer=observer, max_output_tokens=None, max_tokens=512)
    # Legacy max_tokens should be promoted to max_output_tokens
    assert model.max_output_tokens == 512
    assert model.max_tokens == 512


def test_init_with_ssl_verify_false_and_timeout():
    """Both ssl_verify=False and timeout_seconds set → timeout in client_config (L136)."""
    observer = MagicMock()
    with patch("openai.DefaultHttpxClient") as mock_httpx:
        mock_httpx.return_value = MagicMock()
        model = ImportedOpenAIModel(
            observer=observer, ssl_verify=False, timeout_seconds=45)
        mock_httpx.assert_called_once()
        call_kwargs = mock_httpx.call_args[1]
        assert call_kwargs["verify"] is False
        timeout = call_kwargs["timeout"]
        assert timeout.connect == 10.0
        assert timeout.read == 45
        assert timeout.write == 30.0
        assert timeout.pool == 10.0


def test_dispatch_extra_body_forwarded(openai_model_instance):
    """When extra_body is set on the model, it is forwarded to completion_kwargs (L270)."""
    openai_model_instance.extra_body = {"some_flag": True}
    openai_model_instance.max_output_tokens = None

    with patch.object(openai_model_instance, "_prepare_completion_kwargs",
                      return_value={}) as mock_prep:
        with patch.object(openai_model_instance, "_dispatch_chat_completion",
                          return_value=[_make_content_chunk("ok")]) as mock_dispatch:
            openai_model_instance.__call__([{"role": "user", "content": "hi"}])
            # Verify _dispatch_chat_completion was called; inspect kwargs via call_args
            dispatch_kw = mock_dispatch.call_args[1]
            assert dispatch_kw.get("extra_body") == {"some_flag": True}


def test_dispatch_does_not_autofill_output_capability_when_budget_none(openai_model_instance):
    """Model output capability is metadata even without a runtime budget."""
    openai_model_instance.max_output_tokens = 256
    openai_model_instance.context_budget_snapshot = None

    with patch.object(openai_model_instance, "_prepare_completion_kwargs",
                      return_value={}) as mock_prep:
        with patch.object(openai_model_instance, "_dispatch_chat_completion",
                          return_value=[_make_content_chunk("x")]) as mock_dispatch:
            openai_model_instance.__call__([{"role": "user", "content": "hi"}])
            dispatch_kw = mock_dispatch.call_args[1]
            assert "max_tokens" not in dispatch_kw


def test_context_evidence_sets_span_attributes(openai_model_instance):
    """When last_context_evidence exists, monitoring attributes are set (L314)."""
    fake_evidence = types.SimpleNamespace(stable_prefix_fingerprint="fp123")
    openai_model_instance.last_context_evidence = fake_evidence

    with patch.object(openai_model_instance, "_prepare_completion_kwargs",
                      return_value={}):
        with patch.object(openai_model_instance, "_dispatch_chat_completion",
                          return_value=[_make_content_chunk("ok")]):
            openai_model_instance.__call__([{"role": "user", "content": "hi"}])

    # Verify set_span_attributes was called and included the context evidence field
    call_args_list = openai_model_instance._monitoring.set_span_attributes.call_args_list
    assert any(
        "llm.prompt_cache.stable_prefix_fingerprint" in str(ca)
        for ca in call_args_list
    )


def test_stop_event_during_streaming_with_token_tracker(openai_model_instance):
    """stop_event set mid-stream inside retry loop with token_tracker (L425-428)."""
    import threading

    calls = {"n": 0}
    original_event = openai_model_instance.stop_event
    openai_model_instance.stop_event = threading.Event()

    def fake_create(stream=True, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            chunk = _make_content_chunk("partial")
            # After first chunk, set stop event for next iteration's pre-check
            openai_model_instance.stop_event.set()
            return [chunk]
        return [_make_content_chunk("done")]

    mock_tracker = MagicMock()

    openai_model_instance.retry_config = _retry_model_config(max_attempts=3)
    openai_model_instance.client.chat.completions.create.side_effect = fake_create

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        with pytest.raises(RuntimeError, match="Model is interrupted by stop event"):
            openai_model_instance.__call__(
                [{"role": "user", "content": "hello"}], _token_tracker=mock_tracker)

    openai_model_instance.stop_event = original_event


def test_retry_backoff_interrupted_by_stop_event(openai_model_instance):
    """stop_event is checked during backoff wait between retries (L590)."""
    import threading

    calls = {"n": 0}
    original_event = openai_model_instance.stop_event
    openai_model_instance.stop_event = threading.Event()

    def fake_create(stream=True, **kwargs):
        calls["n"] += 1
        # After first failure, set stop_event so L589 catches it before wait()
        if calls["n"] >= 1:
            openai_model_instance.stop_event.set()
        raise _StatusErr(503, "unavailable")

    openai_model_instance.retry_config = _retry_model_config(max_attempts=3)
    openai_model_instance.client.chat.completions.create.side_effect = fake_create

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        with pytest.raises(RuntimeError, match="Model is interrupted by stop event"):
            openai_model_instance.__call__([{"role": "user", "content": "hi"}])

    openai_model_instance.stop_event = original_event


def test_verify_w1_w2_consistency_all_none_returns_early():
    from nexent.core.models.openai_llm import OpenAIModel

    budget_snapshot = OpenAIModel._coerce_context_budget_snapshot(
        _context_budget_snapshot()
    )
    OpenAIModel._verify_w1_w2_consistency(
        budget_snapshot=budget_snapshot,
        capacity_snapshot={"irrelevant": "data"},
    )


def test_coerce_context_budget_snapshot_passes_current_instance():
    from nexent.core.models.openai_llm import OpenAIModel

    snapshot = OpenAIModel._coerce_context_budget_snapshot(
        _context_budget_snapshot()
    )
    assert OpenAIModel._coerce_context_budget_snapshot(snapshot) is snapshot


def test_coerce_context_budget_snapshot_raises_type_error():
    from nexent.core.models.openai_llm import OpenAIModel

    with pytest.raises(TypeError, match="context_budget_snapshot must be"):
        OpenAIModel._coerce_context_budget_snapshot("not_a_dict_or_snapshot")


def test_coerce_context_budget_snapshot_from_dict():
    from nexent.core.models.openai_llm import OpenAIModel

    result = OpenAIModel._coerce_context_budget_snapshot(
        _context_budget_snapshot()
    )
    assert result is not None
    assert result.w1_fingerprint == "w1fingerprint"


def test_streaming_without_usage_falls_back_to_input_text(openai_model_instance):
    """When chunk has no usage info, input_text is extracted from messages (L454-L465).

    This covers:
      L460: string content concatenation into input_text
      The else branch at L454 (chunk_list[-1].usage is None)
    """
    # Create chunk with usage explicitly set to None to trigger fallback path
    clean_chunk = types.SimpleNamespace()
    clean_choice = types.SimpleNamespace()
    clean_delta = types.SimpleNamespace()
    clean_delta.content = "ok"
    clean_delta.role = "assistant"
    clean_delta.reasoning = None
    clean_delta.reasoning_content = None
    clean_choice.delta = clean_delta
    clean_chunk.choices = [clean_choice]
    clean_chunk.usage = None  # Explicitly None → else branch at L454 → L460 string concat

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}):
        openai_model_instance.client.chat.completions.create.return_value = [clean_chunk]
        result = openai_model_instance.__call__([{"role": "user", "content": "hello"}])
        assert result is not None


if __name__ == "__main__":
    pytest.main([__file__])


# ---------------------------------------------------------------------------
# Tests for enable_thinking wire-format translation
# ---------------------------------------------------------------------------


def test_translate_thinking_wraps_qwen_in_chat_template_kwargs(openai_model_instance):
    """Qwen-family models only read chat_template_kwargs.enable_thinking."""
    openai_model_instance.model_id = "Qwen/Qwen3-235B-A22B"
    result = openai_model_instance._translate_thinking_flag(
        {"enable_thinking": False}
    )
    assert result == {"chat_template_kwargs": {"enable_thinking": False}}
    assert "enable_thinking" not in result


def test_translate_thinking_keeps_top_level_for_non_qwen(openai_model_instance):
    """Generic OpenAI-compatible gateways retain an explicit caller toggle."""
    openai_model_instance.model_id = "deepseek-ai/DeepSeek-V3"
    result = openai_model_instance._translate_thinking_flag(
        {"enable_thinking": False}
    )
    assert result == {"enable_thinking": False}


def test_generic_gateway_keeps_explicit_thinking_toggle(openai_model_instance):
    openai_model_instance.model_id = "deepseek-v4-flash"
    openai_model_instance.model_factory = "OpenAI-API-Compatible"
    openai_model_instance.reasoning_capability = None
    openai_model_instance.api_base_url = (
        "https://example.apigateway-cn-beijing.volceapi.com/v1"
    )

    assert openai_model_instance._translate_thinking_flag(
        {"enable_thinking": False, "custom": 1}
    ) == {"enable_thinking": False, "custom": 1}


def test_known_openai_provider_does_not_receive_unknown_toggle(openai_model_instance):
    openai_model_instance.model_id = "gpt-4o"
    openai_model_instance.reasoning_capability = {
        "source": "models_dev",
        "provider_id": "openai",
    }

    assert openai_model_instance._translate_thinking_flag(
        {"enable_thinking": False}
    ) == {}


def test_translate_thinking_merges_existing_chat_template_kwargs(openai_model_instance):
    """Existing chat_template_kwargs must survive the merge."""
    openai_model_instance.model_id = "qwen3-max"
    result = openai_model_instance._translate_thinking_flag(
        {"enable_thinking": True, "chat_template_kwargs": {"custom": 1}}
    )
    assert result == {
        "chat_template_kwargs": {"custom": 1, "enable_thinking": True}
    }


def test_translate_thinking_passthrough_without_flag(openai_model_instance):
    """No enable_thinking in extra_body -> the dict is returned unchanged."""
    openai_model_instance.model_id = "Qwen/Qwen3"
    original = {"other_param": "x"}
    assert openai_model_instance._translate_thinking_flag(original) == original


def test_reasoning_effort_uses_top_level_wire_field(openai_model_instance):
    openai_model_instance.reasoning_effort = "max"
    openai_model_instance.reasoning_capability = {
        "wire_format": "reasoning_effort",
        "budget_wire_format": "thinking_budget",
    }
    completion_kwargs = {}

    openai_model_instance._apply_reasoning_control(completion_kwargs)

    assert completion_kwargs == {"reasoning_effort": "max"}


def test_budget_control_takes_precedence_over_effort(openai_model_instance):
    openai_model_instance.reasoning_effort = "high"
    openai_model_instance.reasoning_budget_tokens = 4096
    openai_model_instance.reasoning_capability = {
        "wire_format": "reasoning_effort",
        "budget_wire_format": "thinking_budget",
        "controls": [
            {"type": "effort", "values": ["low", "high"]},
            {"type": "budget_tokens", "min": 0, "max": 32768},
        ],
    }
    completion_kwargs = {}

    openai_model_instance._apply_reasoning_control(completion_kwargs)

    assert completion_kwargs == {
        "extra_body": {"thinking_budget": 4096},
    }


def test_budget_control_auto_omits_legacy_effort(openai_model_instance):
    openai_model_instance.reasoning_effort = "high"
    openai_model_instance.reasoning_capability = {
        "wire_format": "reasoning_effort",
        "controls": [
            {"type": "effort", "values": ["low", "high"]},
            {"type": "budget_tokens", "min": 0, "max": 32768},
        ],
    }
    completion_kwargs = {}

    openai_model_instance._apply_reasoning_control(completion_kwargs)

    assert completion_kwargs == {}


def test_models_dev_dashscope_budget_uses_confirmed_thinking_budget_field(openai_model_instance):
    openai_model_instance.model_id = "qwen3.8-max"
    openai_model_instance.model_factory = "openai-api-compatible"
    openai_model_instance.reasoning_effort = "high"
    openai_model_instance.reasoning_budget_tokens = 8192
    openai_model_instance.reasoning_capability = {
        "status": "supported",
        "source": "models_dev",
        "provider_id": "alibaba-cn",
        "controls": [
            {"type": "effort", "values": ["low", "medium", "xhigh"]},
            {"type": "budget_tokens", "min": 0, "max": 262144},
        ],
    }

    completion_kwargs = {}
    openai_model_instance._apply_reasoning_control(completion_kwargs)

    assert completion_kwargs == {"extra_body": {"thinking_budget": 8192}}


def test_models_dev_unknown_provider_does_not_guess_budget_wire_field(openai_model_instance):
    openai_model_instance.reasoning_budget_tokens = 4096
    openai_model_instance.reasoning_capability = {
        "status": "supported",
        "source": "models_dev",
        "provider_id": "siliconflow",
        "controls": [{"type": "budget_tokens", "min": 128, "max": 32768}],
    }

    completion_kwargs = {}
    openai_model_instance._apply_reasoning_control(completion_kwargs)

    assert completion_kwargs == {}


def test_models_dev_deepseek_toggle_uses_thinking_object(openai_model_instance):
    openai_model_instance.model_id = "deepseek-v4-pro"
    openai_model_instance.reasoning_capability = {
        "status": "supported",
        "source": "models_dev",
        "provider_id": "deepseek",
        "controls": [
            {"type": "toggle"},
            {"type": "effort", "values": ["low", "high", "max"]},
        ],
    }

    assert openai_model_instance._translate_thinking_flag(
        {"enable_thinking": True}
    ) == {"thinking": {"type": "enabled"}}


def test_effort_control_with_declared_values_sends_selected_effort(openai_model_instance):
    openai_model_instance.reasoning_effort = "high"
    openai_model_instance.reasoning_capability = {
        "wire_format": "reasoning_effort",
        "controls": [{"type": "effort", "values": ["low", "high"]}],
    }
    completion_kwargs = {}

    openai_model_instance._apply_reasoning_control(completion_kwargs)

    assert completion_kwargs == {"reasoning_effort": "high"}


def test_budget_control_without_budget_selection_omits_effort(openai_model_instance):
    openai_model_instance.reasoning_effort = "high"
    openai_model_instance.reasoning_capability = {
        "wire_format": "thinking_budget",
        "controls": [{"type": "budget_tokens", "min": 128, "max": 32768}],
    }
    completion_kwargs = {}

    openai_model_instance._apply_reasoning_control(completion_kwargs)

    assert completion_kwargs == {}


def test_auto_reasoning_effort_is_omitted_from_provider_request(openai_model_instance):
    openai_model_instance.reasoning_effort = "auto"
    openai_model_instance.reasoning_capability = {
        "wire_format": "reasoning_effort",
    }
    completion_kwargs = {}

    openai_model_instance._apply_reasoning_control(completion_kwargs)

    assert completion_kwargs == {}


def test_reasoning_toggle_uses_thinking_object(openai_model_instance):
    openai_model_instance.reasoning_effort = "none"
    openai_model_instance.reasoning_capability = {
        "wire_format": "thinking_toggle",
    }
    completion_kwargs = {"extra_body": {"custom": True}}

    openai_model_instance._apply_reasoning_control(completion_kwargs)

    assert completion_kwargs == {
        "extra_body": {"custom": True, "thinking": {"type": "disabled"}},
    }


def test_reasoning_budget_uses_anthropic_compatible_extra_body(openai_model_instance):
    openai_model_instance.reasoning_effort = "medium"
    openai_model_instance.reasoning_capability = {
        "wire_format": "thinking_budget",
        "effort_budgets": {"medium": 8192},
    }
    completion_kwargs = {}

    openai_model_instance._apply_reasoning_control(completion_kwargs)

    assert completion_kwargs == {
        "extra_body": {
            "thinking": {"type": "enabled", "budget_tokens": 8192},
        },
    }


def test_missing_reasoning_budget_is_a_configuration_error(openai_model_instance):
    openai_model_instance.reasoning_effort = "high"
    openai_model_instance.reasoning_capability = {
        "wire_format": "thinking_budget",
        "effort_budgets": {},
    }

    with pytest.raises(openai_llm_module.ReasoningConfigurationError):
        openai_model_instance._apply_reasoning_control({})


def test_reasoning_toggle_enabled_does_not_add_budget(openai_model_instance):
    openai_model_instance.reasoning_effort = "high"
    openai_model_instance.reasoning_capability = {"wire_format": "thinking_toggle"}
    completion_kwargs = {}

    openai_model_instance._apply_reasoning_control(completion_kwargs)

    assert completion_kwargs == {
        "extra_body": {
            "thinking": {"type": "enabled"},
        },
    }


def test_reasoning_budget_uses_thinking_object_when_selected(openai_model_instance):
    openai_model_instance.reasoning_budget_tokens = 4096
    openai_model_instance.reasoning_capability = {
        "wire_format": "thinking_toggle",
    }
    completion_kwargs = {}

    openai_model_instance._apply_reasoning_control(completion_kwargs)

    assert completion_kwargs == {
        "extra_body": {
            "thinking": {"type": "enabled", "budget_tokens": 4096},
        },
    }


def test_reasoning_error_detection_requires_bad_request_and_reasoning_marker():
    detector = openai_llm_module._is_reasoning_parameter_error

    assert detector(_StatusErr(400, "invalid reasoning_effort"), {"reasoning_effort": "high"})
    assert detector(
        _StatusErr(400, "invalid thinking budget"),
        {"extra_body": {"thinking": {"type": "enabled"}}},
    )
    assert not detector(_StatusErr(500, "invalid reasoning_effort"), {"reasoning_effort": "high"})
    assert not detector(_StatusErr(400, "invalid parameter"), {"reasoning_effort": "high"})
    assert not detector(_StatusErr(400, "invalid reasoning_effort"), {})


def test_dispatch_raises_safe_reasoning_configuration_error(openai_model_instance):
    openai_model_instance.client.chat.completions.create.side_effect = _StatusErr(
        400, "unsupported reasoning_effort"
    )

    with pytest.raises(openai_llm_module.ReasoningConfigurationError):
        openai_model_instance._dispatch_chat_completion(reasoning_effort="high")


def test_unknown_reasoning_wire_format_falls_back_to_openai_effort(openai_model_instance):
    openai_model_instance.reasoning_effort = "medium"
    openai_model_instance.reasoning_capability = {"wire_format": "provider-specific"}
    completion_kwargs = {}

    openai_model_instance._apply_reasoning_control(completion_kwargs)

    assert completion_kwargs == {"reasoning_effort": "medium"}


def test_models_dev_unknown_provider_uses_openai_effort_for_enum_control(openai_model_instance):
    openai_model_instance.reasoning_effort = "high"
    openai_model_instance.reasoning_capability = {
        "source": "models_dev",
        "provider_id": "unknown-provider",
        "wire_format": "reasoning_effort",
        "controls": [{"type": "effort", "values": ["low", "medium", "high"]}],
    }
    completion_kwargs = {}

    openai_model_instance._apply_reasoning_control(completion_kwargs)

    assert completion_kwargs == {"reasoning_effort": "high"}


def test_check_connectivity_translates_extra_body_before_reasoning_control(openai_model_instance):
    openai_model_instance.model_id = "qwen3-max"
    openai_model_instance.extra_body = {"enable_thinking": False}
    openai_model_instance.reasoning_effort = "none"
    openai_model_instance.reasoning_capability = {"wire_format": "thinking_toggle"}

    captured = {}

    async def run_blocking(_name, callback, **kwargs):
        captured.update(kwargs)
        callback(**kwargs)

    with patch.object(openai_model_instance, "_prepare_completion_kwargs", return_value={}), \
            patch.object(openai_llm_module, "run_blocking", new=run_blocking):
        assert __import__("asyncio").run(openai_model_instance.check_connectivity()) is True

    assert captured["extra_body"] == {
        "chat_template_kwargs": {"enable_thinking": False},
        "thinking": {"type": "disabled"},
    }


def test_reasoning_wire_profile_infers_known_providers_from_api_url(openai_model_instance):
    openai_model_instance.api_base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    openai_model_instance.reasoning_capability = {
        "source": "models_dev",
        "provider_id": "openai",
    }
    dashscope_profile = openai_model_instance._reasoning_wire_profile()

    openai_model_instance.api_base_url = "https://api.deepseek.com/v1"
    deepseek_profile = openai_model_instance._reasoning_wire_profile()

    assert dashscope_profile == {
        "effort": "reasoning_effort",
        "budget": "thinking_budget",
        "toggle": "enable_thinking",
    }
    assert deepseek_profile == {
        "effort": "reasoning_effort",
        "budget": None,
        "toggle": "thinking_object",
    }


def test_reasoning_wire_profile_does_not_match_provider_names_in_untrusted_urls(
    openai_model_instance,
):
    openai_model_instance.reasoning_capability = {
        "source": "models_dev",
        "provider_id": "openai",
    }

    openai_model_instance.api_base_url = "https://dashscope.aliyuncs.com.evil.test/v1"
    assert openai_model_instance._reasoning_wire_profile() == {
        "effort": "reasoning_effort",
        "budget": None,
        "toggle": None,
    }

    openai_model_instance.api_base_url = "https://proxy.example.test/api.deepseek.com/v1"
    assert openai_model_instance._reasoning_wire_profile() == {
        "effort": "reasoning_effort",
        "budget": None,
        "toggle": None,
    }


def test_reasoning_wire_profile_supports_catalog_and_provider_fallbacks(openai_model_instance):
    openai_model_instance.reasoning_capability = {
        "source": "models_dev",
        "provider_id": "openai",
    }
    assert openai_model_instance._reasoning_wire_profile()["effort"] == "reasoning_effort"

    openai_model_instance.reasoning_capability = {
        "source": "models_dev",
        "provider_id": "other-provider",
    }
    assert openai_model_instance._reasoning_wire_profile() == {
        "effort": "reasoning_effort",
        "budget": None,
        "toggle": None,
    }

    openai_model_instance.reasoning_capability = {"wire_format": "thinking_budget"}
    assert openai_model_instance._reasoning_wire_profile()["budget"] == "thinking_object"

    openai_model_instance.reasoning_capability = {
        "provider_id": "deepseek",
        "wire_format": "reasoning_effort",
    }
    assert openai_model_instance._reasoning_wire_profile()["toggle"] == "thinking_object"

    openai_model_instance.reasoning_capability = {
        "provider_id": "dashscope",
        "wire_format": "reasoning_effort",
    }
    assert openai_model_instance._reasoning_wire_profile()["toggle"] == "enable_thinking"


def test_dashscope_reasoning_toggle_keeps_top_level_flag(openai_model_instance):
    openai_model_instance.reasoning_capability = {
        "source": "models_dev",
        "provider_id": "dashscope",
    }

    assert openai_model_instance._translate_thinking_flag({"enable_thinking": False}) == {
        "enable_thinking": False
    }


def test_reasoning_control_skips_unsupported_capability(openai_model_instance):
    openai_model_instance.reasoning_effort = "high"
    openai_model_instance.reasoning_capability = {"status": "unsupported"}
    completion_kwargs = {}

    openai_model_instance._apply_reasoning_control(completion_kwargs)

    assert completion_kwargs == {}


def test_reasoning_control_handles_missing_wire_adapters(openai_model_instance):
    openai_model_instance.reasoning_effort = "high"
    openai_model_instance.reasoning_capability = {"status": "supported"}
    with patch.object(openai_model_instance, "_reasoning_wire_profile", return_value=None):
        completion_kwargs = {}
        openai_model_instance._apply_reasoning_control(completion_kwargs)
    assert completion_kwargs == {}

    openai_model_instance.reasoning_budget_tokens = 4096
    openai_model_instance.reasoning_capability = {
        "status": "supported",
        "wire_format": "reasoning_effort",
        "controls": [{"type": "budget_tokens", "min": 128, "max": 32768}],
    }
    completion_kwargs = {}
    openai_model_instance._apply_reasoning_control(completion_kwargs)
    assert completion_kwargs == {}

    openai_model_instance.reasoning_budget_tokens = None
    openai_model_instance.reasoning_effort = "high"
    openai_model_instance.reasoning_capability = {
        "status": "supported",
        "controls": [{"type": "effort", "values": ["high"]}],
    }
    with patch.object(
        openai_model_instance,
        "_reasoning_wire_profile",
        return_value={"effort": None, "budget": None, "toggle": None},
    ):
        completion_kwargs = {}
        openai_model_instance._apply_reasoning_control(completion_kwargs)
    assert completion_kwargs == {}


@pytest.mark.parametrize("finish_reason,tool_calls,expected_calls", [("stop", None, 2), ("length", None, 1), ("content_filter", None, 1), (None, None, 1), ("stop", [{"secret": "DO_NOT_LOG"}], 1)])
def test_empty_recovery_has_one_retry_and_terminal_guards(openai_model_instance, finish_reason, tool_calls, expected_calls):
    seen = []
    def create(**kwargs):
        seen.append(deepcopy(kwargs))
        chunk = _make_content_chunk("")
        chunk.choices[0].delta.reasoning = None
        chunk.choices[0].delta.reasoning_content = "private reasoning"
        chunk.choices[0].delta.tool_calls = tool_calls
        chunk.choices[0].finish_reason = finish_reason
        return [chunk]
    openai_model_instance.retry_config = _retry_model_config(max_attempts=5)
    openai_model_instance.client.chat.completions.create.side_effect = create
    with pytest.raises(openai_llm_module.ModelInvocationTerminalError):
        openai_model_instance([{"role": "user", "content": "private input"}])
    assert len(seen) == expected_calls
    assert all(body == seen[0] for body in seen)
    assert openai_model_instance.observer.commit_model_attempt.call_count == 0
    assert openai_model_instance.observer.rollback_model_attempt.call_count == expected_calls
