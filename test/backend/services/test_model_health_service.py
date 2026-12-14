# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import os
import sys
import types
from unittest import mock

from test.common.contract_stubs import install_shared_contract_stub, install_business_constant_stubs, install_business_contract_stubs
import httpx
import pytest

# Dynamically determine the backend path
current_dir = os.path.dirname(os.path.abspath(__file__))
backend_dir = os.path.abspath(os.path.join(current_dir, "../../../backend"))
sys.path.append(backend_dir)


class MockModule(mock.MagicMock):
    @classmethod
    def __getattr__(cls, key):
        return mock.MagicMock()  # Return a regular MagicMock instead of a new MockModule


_MOCKED_MODULE_NAMES = (
    "database",
    "infrastructure.rdb.client",
    "management.db.model.repository",
    "utils",
    "management.services.permission.identity.session",
    "management.services.configuration.tenant.settings",
    "utils.memory_utils",
    "management.services.model.names",
    "consts",
    "contracts.constants.environment",
    "contracts.agent",
    "contracts.constants.constants",
    "nexent",
    "nexent.core",
    "nexent.core.agents",
    "nexent.core.agents.contracts.config",
    "nexent.core.models",
    "nexent.core.models.embedding_model",
    "nexent.core.models.rerank_model",
    "nexent.monitor",
    "services",
    "infrastructure.model_voice",
    "management.services.model.adapter",
    "infrastructure.model_adapter",
)
_MISSING_MODULE = object()
_SAVED_MODULES = {
    name: sys.modules.get(name, _MISSING_MODULE)
    for name in _MOCKED_MODULE_NAMES
}


# Mock required modules before any imports occur
sys.modules['database'] = MockModule()
sys.modules['infrastructure.rdb.client'] = MockModule()
sys.modules["infrastructure.object_storage.client"] = sys.modules["infrastructure.rdb.client"]
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])
sys.modules['management.db.model.repository'] = MockModule()
sys.modules['utils'] = MockModule()
sys.modules['management.services.permission.identity.session'] = MockModule()
sys.modules['management.services.configuration.tenant.settings'] = MockModule()
sys.modules['utils.memory_utils'] = MockModule()
sys.modules['management.services.model.names'] = MockModule()
sys.modules['consts'] = MockModule()
consts_const_module = MockModule()
consts_const_module.LOCALHOST_IP = "127.0.0.1"
consts_const_module.LOCALHOST_NAME = "localhost"
consts_const_module.DOCKER_INTERNAL_HOST = "host.docker.internal"
sys.modules['contracts.constants.environment'] = consts_const_module
install_business_constant_stubs(consts_const_module)
install_business_contract_stubs(MockModule())
install_shared_contract_stub(MockModule(), 'provider')

# Mock nexent packages and modules with proper hierarchy
sys.modules['nexent'] = MockModule()
sys.modules['nexent.core'] = MockModule()
sys.modules['nexent.core.agents'] = MockModule()
sys.modules['nexent.core.agents.contracts.config'] = MockModule()
sys.modules['nexent.core.models'] = MockModule()
sys.modules['nexent.core.models.embedding_model'] = MockModule()

monitor_module = MockModule()
monitor_module.set_monitoring_context = mock.MagicMock()
monitor_module.set_monitoring_operation = mock.MagicMock()
sys.modules['nexent.monitor'] = monitor_module

# Mock rerank_model module with proper class exports


class MockBaseRerank:
    pass


class MockOpenAICompatibleRerank(MockBaseRerank):
    def __init__(self, *args, **kwargs):
        pass


rerank_module = MockModule()
rerank_module.BaseRerank = MockBaseRerank
rerank_module.OpenAICompatibleRerank = MockOpenAICompatibleRerank
sys.modules['nexent.core.models.rerank_model'] = rerank_module

# Mock services packages
sys.modules['services'] = MockModule()
sys.modules['infrastructure.model_voice'] = MockModule()
# model_health_service imports build_adapter_fresh
# from the real management.services.model.adapter since the gateway bridge landed;
# the blanket ``services`` mock above shadows it, so expose a mock submodule
# (tests that exercise the VLM/LLM paths patch the name on model_health_service
# directly, so the mock's attribute values are never used).
sys.modules['management.services.model.adapter'] = MockModule()
sys.modules['infrastructure.model_adapter'] = sys.modules['management.services.model.adapter']

# Define the ModelConnectStatusEnum for testing


class ModelConnectStatusEnum:
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    DETECTING = "detecting"

# Define a ModelResponse class for testing


class ModelResponse:
    def __init__(self, code, message="", data=None):
        self.code = code
        self.message = message
        self.data = data or {}


# Now import the module under test
from management.services.model.health import (
    _perform_connectivity_check,
    check_model_connectivity,
    verify_model_config_connectivity,
)
from management.services.model.probe import _embedding_dimension_check, embedding_dimension_check

# Keep the imported service bound to the doubles above, then restore the
# process-wide module registry so this file cannot alter sibling test modules.
for _module_name, _saved_module in _SAVED_MODULES.items():
    if _saved_module is _MISSING_MODULE:
        sys.modules.pop(_module_name, None)
    else:
        sys.modules[_module_name] = _saved_module


@pytest.mark.asyncio
async def test_perform_connectivity_check_embedding():
    # Setup
    with mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        mock_adapter = mock.MagicMock()
        mock_adapter.dimension_check = mock.AsyncMock(return_value=[[1]])
        mock_build.return_value = mock_adapter

        # Execute
        result = await _perform_connectivity_check(
            "text-embedding-ada-002",
            "embedding",
            "https://api.openai.com",
            "test-key",
        )

        # Assert
        assert result is True
        mock_build.assert_called_once_with(
            {"base_url": "https://api.openai.com/embeddings", "api_key": "test-key",
             "ssl_verify": True, "model_type": "embedding"},
            "embedding", "embedding", None, model_name="text-embedding-ada-002",
        )
        mock_adapter.dimension_check.assert_called_once_with(timeout=5.0)


@pytest.mark.asyncio
async def test_perform_connectivity_check_embedding_ignores_custom_json():
    custom = {
        "dimensions": 512,
        "metadata": {"tenant": "demo"},
        "flags": [True, False],
    }
    with mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        mock_adapter = mock.MagicMock()
        mock_adapter.dimension_check = mock.AsyncMock(return_value=[[1]])
        mock_build.return_value = mock_adapter

        result = await _perform_connectivity_check(
            "text-embedding-ada-002",
            "embedding",
            "https://api.openai.com",
            "test-key",
            extra_params={"__custom__": custom},
        )

    assert result is True
    assert "extra_params" not in mock_build.call_args.args[0]


@pytest.mark.asyncio
async def test_perform_connectivity_check_multi_embedding():
    # Setup
    with mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        mock_adapter = mock.MagicMock()
        mock_adapter.dimension_check = mock.AsyncMock(return_value=[[1]])
        mock_build.return_value = mock_adapter

        # Execute
        result = await _perform_connectivity_check(
            "jina-embeddings-v2",
            "multi_embedding",
            "https://api.jina.ai",
            "test-key",
        )

        # Assert
        assert result is True
        mock_build.assert_called_once_with(
            {"model_factory": None, "base_url": "https://api.jina.ai/embeddings",
             "api_key": "test-key", "ssl_verify": True, "model_type": "multi_embedding"},
            "multi_embedding", "multiEmbedding", None, model_name="jina-embeddings-v2",
        )
        mock_adapter.dimension_check.assert_called_once_with(timeout=5.0)


@pytest.mark.asyncio
async def test_perform_connectivity_check_llm():
    # Setup
    with mock.patch("management.services.model.health.MessageObserver") as mock_observer, \
            mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        mock_observer_instance = mock.MagicMock()
        mock_observer.return_value = mock_observer_instance

        mock_adapter = mock.MagicMock()
        mock_adapter.health_check = mock.AsyncMock(return_value=True)
        mock_build.return_value = mock_adapter

        # Execute
        result = await _perform_connectivity_check(
            "gpt-4",
            "llm",
            "https://api.openai.com",
            "test-key",
        )

        # Assert
        assert result is True
        mock_build.assert_called_once_with(
            {"base_url": "https://api.openai.com", "api_key": "test-key",
             "ssl_verify": True, "timeout_seconds": None, "display_name": None,
             "temperature": None, "top_p": None, "extra_params": None},
            "llm", "llm", None,
            observer=mock_observer_instance,
            model_name="gpt-4",
            timeout_seconds=None,
            display_name=None,
        )
        mock_adapter.health_check.assert_called_once()


@pytest.mark.asyncio
async def test_perform_connectivity_check_vlm():
    # Setup
    with mock.patch("management.services.model.health.MessageObserver") as mock_observer, \
            mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        mock_observer_instance = mock.MagicMock()
        mock_observer.return_value = mock_observer_instance

        mock_adapter = mock.MagicMock()
        mock_adapter.health_check = mock.AsyncMock(return_value=True)
        mock_build.return_value = mock_adapter

        # Execute
        result = await _perform_connectivity_check(
            "gpt-4-vision",
            "vlm",
            "https://api.openai.com",
            "test-key",
        )

        # Assert
        assert result is True
        mock_build.assert_called_once_with(
            {"base_url": "https://api.openai.com", "api_key": "test-key",
             "ssl_verify": True, "model_factory": None},
            "vlm", "vlm", None, model_name="gpt-4-vision",
            observer=mock_observer_instance, display_name=None,
        )
        mock_adapter.health_check.assert_called_once()


@pytest.mark.asyncio
async def test_perform_connectivity_check_vlm4_modelengine_passes_factory_and_slot():
    with mock.patch("management.services.model.health.MessageObserver") as mock_observer, \
            mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        mock_observer_instance = mock.MagicMock()
        mock_observer.return_value = mock_observer_instance

        mock_adapter = mock.MagicMock()
        mock_adapter.health_check = mock.AsyncMock(return_value=True)
        mock_build.return_value = mock_adapter

        result = await _perform_connectivity_check(
            "me-asr",
            "vlm4",
            "http://192.168.1.10:8080/open/router/v1",
            "test-key",
            model_factory="modelengine",
            display_name="ME-ASR",
        )

        assert result is True
        # model_factory must reach build_adapter_fresh so the ModelEngineVLMAdapter
        # is selected, and slot must be vlm4 so audio capabilities are derived.
        mock_build.assert_called_once_with(
            {"base_url": "http://192.168.1.10:8080/open/router/v1",
             "api_key": "test-key", "ssl_verify": True,
             "model_factory": "modelengine"},
            "vlm", "vlm4", None, model_name="me-asr",
            observer=mock_observer_instance, display_name="ME-ASR",
        )
        mock_adapter.health_check.assert_called_once()


@pytest.mark.asyncio
async def test_perform_connectivity_check_dashscope_multimodal_uses_provider_catalog():
    model_provider_service = types.ModuleType("management.services.model.provider")
    model_provider_service.get_provider_models = mock.AsyncMock(return_value=[
        {"id": "qwen-image-max", "model_type": "vlm2"},
    ])

    with mock.patch.dict(sys.modules, {"management.services.model.provider": model_provider_service}), \
            mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        result = await _perform_connectivity_check(
            "qwen-image-max",
            "vlm2",
            "https://dashscope.aliyuncs.com/compatible-mode/v1/",
            "test-key",
            model_factory="dashscope",
        )

    assert result is True
    model_provider_service.get_provider_models.assert_awaited_once_with({
        "provider": "dashscope",
        "model_type": "vlm2",
        "api_key": "test-key",
    })
    mock_build.assert_not_called()


def _mock_httpx_image_client(status_code: int):
    """Build an httpx.AsyncClient double whose POST returns the given status."""
    response = mock.MagicMock()
    response.status_code = status_code

    client_instance = mock.MagicMock()
    client_instance.post = mock.AsyncMock(return_value=response)

    client_cls = mock.MagicMock()
    client_cls.return_value.__aenter__ = mock.AsyncMock(return_value=client_instance)
    client_cls.return_value.__aexit__ = mock.AsyncMock(return_value=False)
    return client_cls, client_instance


@pytest.mark.asyncio
async def test_perform_connectivity_check_vlm2_probes_images_endpoint():
    """vlm2 (image generation) must probe /images/generations, not the chat VLM adapter."""
    client_cls, client_instance = _mock_httpx_image_client(200)

    with mock.patch("management.services.model.health.build_adapter_fresh") as mock_build, \
            mock.patch("management.services.model.health.httpx.AsyncClient", client_cls):
        result = await _perform_connectivity_check(
            "baidu/ERNIE-Image-Turbo",
            "vlm2",
            "https://api.siliconflow.cn/v1/",
            "test-key",
        )

    assert result is True
    mock_build.assert_not_called()
    client_instance.post.assert_awaited_once_with(
        "https://api.siliconflow.cn/v1/images/generations",
        json={"model": "baidu/ERNIE-Image-Turbo", "prompt": "connectivity check"},
        headers={"Authorization": "Bearer test-key"},
    )


@pytest.mark.asyncio
async def test_perform_connectivity_check_vlm2_images_endpoint_error():
    """A non-200 response from /images/generations means unavailable."""
    client_cls, client_instance = _mock_httpx_image_client(400)

    with mock.patch("management.services.model.health.build_adapter_fresh") as mock_build, \
            mock.patch("management.services.model.health.httpx.AsyncClient", client_cls):
        result = await _perform_connectivity_check(
            "baidu/ERNIE-Image-Turbo",
            "vlm2",
            "https://api.siliconflow.cn/v1/images/generations",
            "test-key",
        )

    assert result is False
    mock_build.assert_not_called()
    # The URL is already normalized, no second /images/generations is appended.
    client_instance.post.assert_awaited_once()


@pytest.mark.asyncio
async def test_perform_connectivity_check_vlm2_images_endpoint_network_error():
    """A transport error from /images/generations means unavailable, not a crash."""
    client_cls = mock.MagicMock()
    client_cls.return_value.__aenter__ = mock.AsyncMock(
        side_effect=httpx.ConnectError("connection refused")
    )
    client_cls.return_value.__aexit__ = mock.AsyncMock(return_value=False)

    with mock.patch("management.services.model.health.build_adapter_fresh") as mock_build, \
            mock.patch("management.services.model.health.httpx.AsyncClient", client_cls):
        result = await _perform_connectivity_check(
            "baidu/ERNIE-Image-Turbo",
            "vlm2",
            "https://api.siliconflow.cn/v1/",
            "test-key",
        )

    assert result is False
    mock_build.assert_not_called()


@pytest.mark.asyncio
async def test_perform_connectivity_check_tokenpony_multimodal_catalog_error_falls_back_to_probe():
    model_provider_service = types.ModuleType("management.services.model.provider")
    model_provider_service.get_provider_models = mock.AsyncMock(return_value=[
        {"_error": "authentication_failed", "_message": "Invalid API key"},
    ])

    with mock.patch.dict(sys.modules, {"management.services.model.provider": model_provider_service}), \
            mock.patch("management.services.model.health.MessageObserver") as mock_observer, \
            mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        mock_observer_instance = mock.MagicMock()
        mock_observer.return_value = mock_observer_instance

        mock_adapter = mock.MagicMock()
        mock_adapter.health_check = mock.AsyncMock(return_value=False)
        mock_build.return_value = mock_adapter

        result = await _perform_connectivity_check(
            "qwen-vl-plus",
            "vlm3",
            "https://api.tokenpony.cn/v1/",
            "bad-key",
            model_factory="tokenpony",
        )

    assert result is False
    # Catalog error must not fail the check outright: fall through to a real
    # adapter probe so valid-but-unlisted models are not marked unavailable.
    model_provider_service.get_provider_models.assert_awaited_once_with({
        "provider": "tokenpony",
        "model_type": "vlm3",
        "api_key": "bad-key",
    })
    mock_build.assert_called_once_with(
        {"base_url": "https://api.tokenpony.cn/v1/", "api_key": "bad-key",
         "ssl_verify": True, "model_factory": "tokenpony"},
        "vlm", "vlm3", None, model_name="qwen-vl-plus",
        observer=mock_observer_instance, display_name=None,
    )
    mock_adapter.health_check.assert_called_once()


@pytest.mark.asyncio
async def test_perform_connectivity_check_stt():
    # Setup
    with mock.patch("management.services.model.health.get_voice_service") as mock_get_voice_service:
        mock_service_instance = mock.MagicMock()
        # Fix: make check_voice_connectivity return an awaitable coroutine instead of a bool
        async_mock = mock.AsyncMock()
        async_mock.return_value = True
        mock_service_instance.check_voice_connectivity = async_mock
        mock_get_voice_service.return_value = mock_service_instance

        # Execute
        result = await _perform_connectivity_check(
            "whisper-1",
            "stt",
            "https://api.openai.com",
            "test-key",
        )

        # Assert
        assert result is True
        mock_service_instance.check_voice_connectivity.assert_called_once_with(
            model_type="stt",
            stt_config={
                "api_key": "test-key",
                "base_url": "https://api.openai.com",
                "model": "whisper-1"
            }
        )


@pytest.mark.asyncio
async def test_perform_connectivity_check_rerank():
    # Setup - mock the bridge adapter builder
    with mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        mock_adapter = mock.MagicMock()
        mock_adapter.health_check = mock.AsyncMock(return_value=True)
        mock_build.return_value = mock_adapter

        # Execute
        result = await _perform_connectivity_check(
            "rerank-model",
            "rerank",
            "https://api.example.com",
            "test-key",
        )

        # Assert
        assert result is True
        mock_build.assert_called_once_with(
            {"base_url": "https://api.example.com/rerank", "api_key": "test-key",
             "ssl_verify": True},
            "rerank", "rerank", None, model_name="rerank-model",
        )
        mock_adapter.health_check.assert_called_once()


@pytest.mark.asyncio
async def test_perform_connectivity_check_base_url_normalization_localhost():
    # Setup
    with mock.patch("management.services.model.health.MessageObserver") as mock_observer, \
            mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        mock_observer_instance = mock.MagicMock()
        mock_observer.return_value = mock_observer_instance

        mock_adapter = mock.MagicMock()
        mock_adapter.health_check = mock.AsyncMock(return_value=True)
        mock_build.return_value = mock_adapter

        # Execute with localhost which should be normalized
        result = await _perform_connectivity_check(
            "gpt-4",
            "llm",
            "http://localhost:8080",
            "test-key",
        )

        # Assert
        assert result is True
        # Ensure api_base has been normalized when calling the adapter builder
        mock_build.assert_called_once_with(
            {"base_url": "http://host.docker.internal:8080", "api_key": "test-key",
             "ssl_verify": True, "timeout_seconds": None, "display_name": None,
             "temperature": None, "top_p": None, "extra_params": None},
            "llm", "llm", None,
            observer=mock_observer_instance,
            model_name="gpt-4",
            timeout_seconds=None,
            display_name=None,
        )


@pytest.mark.asyncio
async def test_perform_connectivity_check_base_url_normalization_127001():
    # Setup
    with mock.patch("management.services.model.health.MessageObserver") as mock_observer, \
            mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        mock_observer_instance = mock.MagicMock()
        mock_observer.return_value = mock_observer_instance

        mock_adapter = mock.MagicMock()
        mock_adapter.health_check = mock.AsyncMock(return_value=True)
        mock_build.return_value = mock_adapter

        # Execute with 127.0.0.1 which should be normalized
        result = await _perform_connectivity_check(
            "gpt-4",
            "llm",
            "http://127.0.0.1:8000",
            "test-key",
        )

        # Assert
        assert result is True
        # Ensure api_base has been normalized when calling the adapter builder
        mock_build.assert_called_once_with(
            {"base_url": "http://host.docker.internal:8000", "api_key": "test-key",
             "ssl_verify": True, "timeout_seconds": None, "display_name": None,
             "temperature": None, "top_p": None, "extra_params": None},
            "llm", "llm", None,
            observer=mock_observer_instance,
            model_name="gpt-4",
            timeout_seconds=None,
            display_name=None,
        )


@pytest.mark.asyncio
async def test_perform_connectivity_check_unsupported_type():
    # Execute and Assert
    with pytest.raises(ValueError) as excinfo:
        await _perform_connectivity_check(
            "unsupported-model",
            "unsupported_type",
            "https://api.example.com",
            "test-key",
        )

    assert "Unsupported model type" in str(excinfo.value)


@pytest.mark.asyncio
async def test_check_model_connectivity_success():
    # Setup
    with mock.patch("management.services.model.health._perform_connectivity_check") as mock_connectivity_check, \
            mock.patch("management.services.model.health.get_model_by_display_name") as mock_get_model, \
            mock.patch("management.services.model.health.update_model_record") as mock_update_model, \
            mock.patch("management.services.model.health.ModelConnectStatusEnum") as mock_enum:

        mock_enum.AVAILABLE.value = "available"
        mock_enum.UNAVAILABLE.value = "unavailable"
        mock_enum.DETECTING.value = "detecting"

        mock_get_model.return_value = {
            "model_id": "model123",
            "model_repo": "openai",
            "model_name": "gpt-4",
            "model_type": "vlm",
            "base_url": "https://api.openai.com",
            "api_key": "test-key"
        }
        mock_connectivity_check.return_value = True

        # Execute
        response = await check_model_connectivity("GPT-4", "tenant456", "embedding")

        # Assert
        assert response["connectivity"] is True

        mock_get_model.assert_called_once_with("GPT-4", tenant_id="tenant456", model_type="embedding")
        # Detecting first, then available
        mock_update_model.assert_any_call(
            "model123", {"connect_status": "detecting"}, tenant_id="tenant456")
        mock_update_model.assert_any_call(
            "model123", {"connect_status": "available"}, tenant_id="tenant456")
        mock_connectivity_check.assert_called_once_with(
            "openai/gpt-4", "vlm", "https://api.openai.com", "test-key", True,
            None, None, None, "GPT-4", None,
        )


@pytest.mark.asyncio
async def test_check_model_connectivity_model_not_found():
    # Setup
    with mock.patch("management.services.model.health.get_model_by_display_name") as mock_get_model:

        mock_get_model.return_value = None

        # Execute & Assert
        with pytest.raises(LookupError):
            await check_model_connectivity("NonexistentModel", "tenant456", "embedding")


@pytest.mark.asyncio
async def test_check_model_connectivity_failure():
    # Setup
    with mock.patch("management.services.model.health._perform_connectivity_check") as mock_connectivity_check, \
            mock.patch("management.services.model.health.get_model_by_display_name") as mock_get_model, \
            mock.patch("management.services.model.health.update_model_record") as mock_update_model, \
            mock.patch("management.services.model.health.ModelConnectStatusEnum") as mock_enum:

        mock_enum.AVAILABLE.value = "available"
        mock_enum.UNAVAILABLE.value = "unavailable"
        mock_enum.DETECTING.value = "detecting"

        mock_get_model.return_value = {
            "model_id": "model123",
            "model_name": "gpt-4",
            "model_type": "vlm",
            "base_url": "https://api.openai.com",
            "api_key": "test-key",
            "ssl_verify": False,  # Explicitly set to False to avoid fallback
        }
        mock_connectivity_check.return_value = False

        # Execute
        response = await check_model_connectivity("GPT-4", "tenant456")

        # Assert
        assert response["connectivity"] is False

        # Check that we updated the model status to unavailable
        mock_update_model.assert_any_call(
            "model123", {"connect_status": "unavailable"}, tenant_id="tenant456")


@pytest.mark.asyncio
async def test_check_model_connectivity_exception():
    # Setup
    with mock.patch("management.services.model.health._perform_connectivity_check") as mock_connectivity_check, \
            mock.patch("management.services.model.health.get_model_by_display_name") as mock_get_model, \
            mock.patch("management.services.model.health.update_model_record") as mock_update_model, \
            mock.patch("management.services.model.health.ModelConnectStatusEnum") as mock_enum:

        mock_enum.AVAILABLE.value = "available"
        mock_enum.UNAVAILABLE.value = "unavailable"
        mock_enum.DETECTING.value = "detecting"

        mock_get_model.return_value = {
            "model_id": "model123",
            "model_name": "gpt-4",
            "model_type": "vlm",
            "base_url": "https://api.openai.com",
            "api_key": "test-key"
        }
        mock_connectivity_check.side_effect = ValueError(
            "Unsupported model type")

        # Execute & Assert
        with pytest.raises(ValueError):
            await check_model_connectivity("GPT-4", "tenant456")

        # Check that we updated the model status to unavailable
        mock_update_model.assert_any_call(
            "model123", {"connect_status": "unavailable"}, tenant_id="tenant456")


@pytest.mark.asyncio
async def test_check_model_connectivity_probe_exception_returns_unavailable():
    with mock.patch("management.services.model.health._perform_connectivity_check") as mock_connectivity_check, \
            mock.patch("management.services.model.health.get_model_by_display_name") as mock_get_model, \
            mock.patch("management.services.model.health.update_model_record") as mock_update_model, \
            mock.patch("management.services.model.health.ModelConnectStatusEnum") as mock_enum:

        mock_enum.AVAILABLE.value = "available"
        mock_enum.UNAVAILABLE.value = "unavailable"
        mock_enum.DETECTING.value = "detecting"

        mock_get_model.return_value = {
            "model_id": "model123",
            "model_name": "gpt-4",
            "model_type": "vlm",
            "base_url": "https://api.openai.com",
            "api_key": "test-key"
        }
        mock_connectivity_check.side_effect = RuntimeError("connection refused")

        response = await check_model_connectivity("GPT-4", "tenant456")

        assert response["connectivity"] is False
        assert response["model_name"] == "gpt-4"
        assert response["error"] == "connection refused"
        mock_update_model.assert_any_call(
            "model123", {"connect_status": "unavailable"}, tenant_id="tenant456")


@pytest.mark.asyncio
async def test_check_model_connectivity_general_exception():
    # Setup
    with mock.patch("management.services.model.health.get_model_by_display_name") as mock_get_model, \
            mock.patch("management.services.model.health.update_model_record") as mock_update_model, \
            mock.patch("management.services.model.health.ModelConnectStatusEnum") as mock_enum:

        mock_enum.AVAILABLE.value = "available"
        mock_enum.UNAVAILABLE.value = "unavailable"
        mock_enum.DETECTING.value = "detecting"

        mock_get_model.side_effect = Exception("Database error")

        # Execute & Assert
        with pytest.raises(Exception):
            await check_model_connectivity("GPT-4", "tenant456")

        # Should not update model record since we had an exception before getting to that point
        mock_update_model.assert_not_called()


@pytest.mark.asyncio
async def test_verify_model_config_connectivity_success():
    # Setup
    with mock.patch("management.services.model.health._perform_connectivity_check") as mock_connectivity_check:

        mock_connectivity_check.return_value = True

        model_config = {
            "model_name": "gpt-4",
            "model_type": "vlm",
            "base_url": "https://api.openai.com",
            "api_key": "test-key",
            "max_tokens": 2048
        }

        # Execute
        response = await verify_model_config_connectivity(model_config)

        # Assert
        assert response["connectivity"] is True
        assert response["model_name"] == "gpt-4"
        # Success case should not have error field
        assert "error" not in response

        mock_connectivity_check.assert_called_once_with(
            "gpt-4", "vlm", "https://api.openai.com", "test-key", True,
            "openai", None, None, None, None,
            temperature=None, top_p=None, extra_params=None,
        )


@pytest.mark.asyncio
async def test_verify_model_config_connectivity_failure():
    # Setup
    with mock.patch("management.services.model.health._perform_connectivity_check") as mock_connectivity_check:

        mock_connectivity_check.return_value = False

        model_config = {
            "model_name": "gpt-4",
            "model_type": "vlm",
            "base_url": "https://api.openai.com",
            "api_key": "test-key"
        }

        # Execute
        response = await verify_model_config_connectivity(model_config)

        # Assert
        assert response["connectivity"] is False
        assert response["model_name"] == "gpt-4"
        # Failure case should have error field with descriptive message
        assert "error" in response
        assert "Failed to connect to model" in response["error"]
        assert "gpt-4" in response["error"]


@pytest.mark.asyncio
async def test_verify_model_config_connectivity_validation_error():
    # Setup
    with mock.patch("management.services.model.health._perform_connectivity_check") as mock_connectivity_check:

        mock_connectivity_check.side_effect = ValueError("Invalid model type")

        model_config = {
            "model_name": "invalid-model",
            "model_type": "invalid_type",
            "base_url": "https://api.example.com",
            "api_key": "test-key"
        }

        # Execute
        response = await verify_model_config_connectivity(model_config)

        # Assert
        assert response["connectivity"] is False
        assert response["model_name"] == "invalid-model"
        # Validation error should be included in error field
        assert "error" in response
        assert "Invalid model type" in response["error"]


@pytest.mark.asyncio
async def test_verify_model_config_connectivity_exception():
    # Setup
    with mock.patch("management.services.model.health._perform_connectivity_check") as mock_connectivity_check:

        mock_connectivity_check.side_effect = Exception("Unexpected error")

        model_config = {
            "model_name": "gpt-4",
            "model_type": "vlm",
            "base_url": "https://api.openai.com",
            "api_key": "test-key"
        }

        # Execute
        response = await verify_model_config_connectivity(model_config)

        # Assert
        assert response["connectivity"] is False
        assert response["model_name"] == "gpt-4"
        # Exception should be included in error field
        assert "error" in response
        assert "Connection verification failed" in response["error"]
        assert "Unexpected error" in response["error"]


@pytest.mark.asyncio
async def test_save_config_with_error():
    # This is the placeholder test function provided by the user
    pass


@pytest.mark.asyncio
async def test_embedding_dimension_check_embedding_success():
    with mock.patch("management.services.model.probe.build_adapter_fresh") as mock_build:
        mock_adapter = mock.MagicMock()
        mock_adapter.dimension_check = mock.AsyncMock(
            return_value=[[0.1, 0.2, 0.3]])
        mock_build.return_value = mock_adapter

        dimension = await _embedding_dimension_check(
            "test-embedding", "embedding", "http://test.com", "test-key"
        )
        assert dimension == 3
        mock_build.assert_called_once_with(
            {"base_url": "http://test.com", "api_key": "test-key",
             "ssl_verify": True, "model_type": "embedding"},
            "embedding", "embedding", None, model_name="test-embedding",
        )
        mock_adapter.dimension_check.assert_called_once_with(timeout=5.0)


@pytest.mark.asyncio
async def test_embedding_dimension_check_multi_embedding_success():
    with mock.patch("management.services.model.probe.build_adapter_fresh") as mock_build:
        mock_adapter = mock.MagicMock()
        mock_adapter.dimension_check = mock.AsyncMock(
            return_value=[[0.1, 0.2, 0.3, 0.4]])
        mock_build.return_value = mock_adapter

        dimension = await _embedding_dimension_check(
            "test-multi-embedding", "multi_embedding", "http://test.com", "test-key"
        )
        assert dimension == 4
        mock_build.assert_called_once_with(
            {"model_factory": None, "base_url": "http://test.com",
             "api_key": "test-key", "ssl_verify": True, "model_type": "multi_embedding"},
            "multi_embedding", "multiEmbedding", None, model_name="test-multi-embedding",
        )
        mock_adapter.dimension_check.assert_called_once_with(timeout=5.0)


@pytest.mark.asyncio
async def test_embedding_dimension_check_unsupported_type():
    with pytest.raises(ValueError):
        await _embedding_dimension_check(
            "test-model", "unsupported", "http://test.com", "test-key"
        )


@pytest.mark.asyncio
async def test_embedding_dimension_check_empty_return():
    with mock.patch("management.services.model.probe.build_adapter_fresh") as mock_build:
        mock_adapter = mock.MagicMock()
        mock_adapter.dimension_check = mock.AsyncMock(
            return_value=[])
        mock_build.return_value = mock_adapter

        dimension = await _embedding_dimension_check(
            "test-embedding", "embedding", "http://test.com", "test-key"
        )
        assert dimension == 0


@pytest.mark.asyncio
async def test_embedding_dimension_check_wrapper_success():
    with mock.patch("management.services.model.probe._embedding_dimension_check") as mock_internal_check, \
            mock.patch("management.services.model.probe.get_model_name_from_config") as mock_get_name:
        mock_internal_check.return_value = 1536
        mock_get_name.return_value = "openai/text-embedding-ada-002"
        model_config = {
            "model_repo": "openai",
            "model_name": "text-embedding-ada-002",
            "model_type": "embedding",
            "base_url": "https://api.openai.com",
            "api_key": "test-key"
        }
        dimension = await embedding_dimension_check(model_config)
        assert dimension == 1536
        mock_get_name.assert_called_once_with(model_config)
        mock_internal_check.assert_called_once_with(
            "openai/text-embedding-ada-002", "embedding", "https://api.openai.com", "test-key", True,
            model_factory=None, timeout_seconds=None
        )


@pytest.mark.asyncio
async def test_embedding_dimension_check_wrapper_exception():
    with mock.patch("management.services.model.probe._embedding_dimension_check") as mock_internal_check, \
            mock.patch("management.services.model.probe.get_model_name_from_config") as mock_get_name, \
            mock.patch("management.services.model.probe.logger") as mock_logger:
        mock_internal_check.side_effect = Exception("test error")
        mock_get_name.return_value = "openai/text-embedding-ada-002"
        model_config = {
            "model_repo": "openai",
            "model_name": "text-embedding-ada-002",
            "model_type": "embedding",
            "base_url": "https://api.openai.com",
            "api_key": "test-key"
        }
        dimension = await embedding_dimension_check(model_config)
        assert dimension is None
        mock_get_name.assert_called_once_with(model_config)
        mock_logger.error.assert_called_once()


@pytest.mark.asyncio
async def test_embedding_dimension_check_multi_embedding_empty_response():
    """Test multi_embedding dimension check with an empty response."""
    with mock.patch("management.services.model.probe.build_adapter_fresh") as mock_build, \
            mock.patch("management.services.model.probe.logging") as mock_logging:
        mock_adapter = mock.MagicMock()
        mock_adapter.dimension_check = mock.AsyncMock(
            return_value=[])
        mock_build.return_value = mock_adapter

        dimension = await _embedding_dimension_check(
            "test-multi-embedding", "multi_embedding", "http://test.com", "test-key"
        )

        assert dimension == 0
        mock_logging.warning.assert_called_once()


@pytest.mark.asyncio
async def test_embedding_dimension_check_wrapper_value_error():
    """Test embedding_dimension_check wrapper with ValueError (covers line 249-250)"""
    with mock.patch("management.services.model.probe._embedding_dimension_check") as mock_internal_check, \
            mock.patch("management.services.model.probe.get_model_name_from_config") as mock_get_name, \
            mock.patch("management.services.model.probe.logger") as mock_logger:
        mock_internal_check.side_effect = ValueError("Unsupported model type")
        mock_get_name.return_value = "test-model"
        model_config = {
            "model_repo": "test",
            "model_name": "test-model",
            "model_type": "unsupported",
            "base_url": "https://api.test.com",
            "api_key": "test-key"
        }

        dimension = await embedding_dimension_check(model_config)

        assert dimension is None
        mock_get_name.assert_called_once_with(model_config)
        mock_internal_check.assert_called_once_with(
            "test-model", "unsupported", "https://api.test.com", "test-key", True,
            model_factory=None, timeout_seconds=None
        )
        # Verify error was logged with the specific ValueError message
        mock_logger.error.assert_called_once_with(
            "Error checking embedding dimension for test-model: Unsupported model type"
        )


@pytest.mark.asyncio
async def test_embedding_dimension_check_ssl_verify_fallback():
    """Test that embedding_dimension_check falls back to ssl_verify=False when first check returns 0"""
    with mock.patch("management.services.model.probe._embedding_dimension_check") as mock_internal_check, \
            mock.patch("management.services.model.probe.get_model_name_from_config") as mock_get_name:
        mock_internal_check.side_effect = [0, 1536]  # First call returns 0, second returns valid dimension
        mock_get_name.return_value = "openai/text-embedding-ada-002"
        model_config = {
            "model_repo": "openai",
            "model_name": "text-embedding-ada-002",
            "model_type": "embedding",
            "base_url": "https://api.openai.com",
            "api_key": "test-key",
            "ssl_verify": True,
        }
        dimension = await embedding_dimension_check(model_config)

        assert dimension == 1536
        mock_get_name.assert_called_once_with(model_config)
        # Should call twice: first with ssl_verify=True, then with ssl_verify=False
        assert mock_internal_check.call_count == 2
        mock_internal_check.assert_any_call(
            "openai/text-embedding-ada-002", "embedding", "https://api.openai.com", "test-key", True,
            model_factory=None, timeout_seconds=None
        )
        mock_internal_check.assert_any_call(
            "openai/text-embedding-ada-002", "embedding", "https://api.openai.com", "test-key", False,
            model_factory=None, timeout_seconds=None
        )


@pytest.mark.asyncio
async def test_embedding_dimension_check_ssl_verify_fallback_with_timeout():
    """Test that embedding_dimension_check passes timeout_seconds to fallback check"""
    with mock.patch("management.services.model.probe._embedding_dimension_check") as mock_internal_check, \
            mock.patch("management.services.model.probe.get_model_name_from_config") as mock_get_name:
        mock_internal_check.side_effect = [0, 768]  # First call fails, second returns valid dimension
        mock_get_name.return_value = "jina/jina-embeddings-v2-base-en"
        model_config = {
            "model_repo": "jina",
            "model_name": "jina-embeddings-v2-base-en",
            "model_type": "embedding",
            "base_url": "https://api.jina.ai",
            "api_key": "test-key",
            "ssl_verify": True,
            "timeout_seconds": 30.0,
        }
        dimension = await embedding_dimension_check(model_config)

        assert dimension == 768
        # Should call twice with timeout_seconds passed to both
        assert mock_internal_check.call_count == 2
        mock_internal_check.assert_any_call(
            "jina/jina-embeddings-v2-base-en", "embedding", "https://api.jina.ai", "test-key", True,
            model_factory=None, timeout_seconds=30.0
        )
        mock_internal_check.assert_any_call(
            "jina/jina-embeddings-v2-base-en", "embedding", "https://api.jina.ai", "test-key", False,
            model_factory=None, timeout_seconds=30.0
        )


@pytest.mark.asyncio
async def test_embedding_dimension_check_no_fallback_when_ssl_verify_false():
    """Test that no fallback occurs when ssl_verify is already False"""
    with mock.patch("management.services.model.probe._embedding_dimension_check") as mock_internal_check, \
            mock.patch("management.services.model.probe.get_model_name_from_config") as mock_get_name:
        mock_internal_check.return_value = 1024  # Returns valid dimension directly
        mock_get_name.return_value = "local/embedding-model"
        model_config = {
            "model_repo": "local",
            "model_name": "embedding-model",
            "model_type": "embedding",
            "base_url": "http://localhost:8080",
            "api_key": "",
            "ssl_verify": False,
        }
        dimension = await embedding_dimension_check(model_config)

        assert dimension == 1024
        # Should only call once since ssl_verify is already False
        assert mock_internal_check.call_count == 1
        mock_internal_check.assert_called_once_with(
            "local/embedding-model", "embedding", "http://localhost:8080", "", False,
            model_factory=None, timeout_seconds=None
        )


@pytest.mark.asyncio
async def test_embedding_dimension_check_fallback_still_fails():
    """Test that dimension returns 0 when both ssl_verify=True and ssl_verify=False fail"""
    with mock.patch("management.services.model.probe._embedding_dimension_check") as mock_internal_check, \
            mock.patch("management.services.model.probe.get_model_name_from_config") as mock_get_name:
        mock_internal_check.return_value = 0  # Both calls return 0
        mock_get_name.return_value = "unreachable/embedding-model"
        model_config = {
            "model_repo": "unreachable",
            "model_name": "embedding-model",
            "model_type": "embedding",
            "base_url": "https://unreachable.example.com",
            "api_key": "test-key",
            "ssl_verify": True,
        }
        dimension = await embedding_dimension_check(model_config)

        assert dimension is None
        # Should call twice (fallback) but still return 0
        assert mock_internal_check.call_count == 2


@pytest.mark.asyncio
async def test_perform_connectivity_check_llm_sets_monitoring_operation():
    with mock.patch("management.services.model.health.MessageObserver") as mock_observer, \
            mock.patch("management.services.model.health.build_adapter_fresh") as mock_build, \
            mock.patch("management.services.model.health.set_monitoring_operation") as mock_set_op:
        mock_observer_instance = mock.MagicMock()
        mock_observer.return_value = mock_observer_instance

        mock_adapter = mock.MagicMock()
        mock_adapter.health_check = mock.AsyncMock(return_value=True)
        mock_build.return_value = mock_adapter

        await _perform_connectivity_check(
            "gpt-4", "llm", "https://api.openai.com", "test-key",
            display_name="GPT-4",
        )

        mock_set_op.assert_called_once_with(
            "connectivity_check", display_name="GPT-4"
        )


@pytest.mark.asyncio
async def test_perform_connectivity_check_vlm_sets_monitoring_operation():
    with mock.patch("management.services.model.health.MessageObserver") as mock_observer, \
            mock.patch("management.services.model.health.build_adapter_fresh") as mock_build, \
            mock.patch("management.services.model.health.set_monitoring_operation") as mock_set_op:
        mock_observer_instance = mock.MagicMock()
        mock_observer.return_value = mock_observer_instance

        mock_adapter = mock.MagicMock()
        mock_adapter.health_check = mock.AsyncMock(return_value=True)
        mock_build.return_value = mock_adapter

        await _perform_connectivity_check(
            "gpt-4-vision", "vlm", "https://api.openai.com", "test-key",
            display_name="Vision",
        )

        mock_set_op.assert_called_once_with(
            "connectivity_check", display_name="Vision"
        )


@pytest.mark.asyncio
async def test_check_model_connectivity_sets_monitoring_context():
    with mock.patch("management.services.model.health.get_model_by_display_name") as mock_get_model, \
            mock.patch("management.services.model.health.update_model_record"), \
            mock.patch("management.services.model.health._perform_connectivity_check",
                       new=mock.AsyncMock(return_value=True)), \
            mock.patch("management.services.model.health.set_monitoring_context") as mock_set_ctx:
        mock_get_model.return_value = {
            "model_id": 1, "model_repo": "openai", "model_name": "gpt-4",
            "model_type": "vlm", "base_url": "https://api.openai.com",
            "api_key": "test-key", "ssl_verify": True,
        }

        await check_model_connectivity("GPT-4", tenant_id="t-42")

        mock_set_ctx.assert_called_once_with(tenant_id="t-42")


@pytest.mark.asyncio
async def test_normalize_embedding_url_already_has_suffix():
    """_normalize_embedding_url returns early when URL already contains /embeddings, so the adapter receives the unmodified URL."""
    with mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        mock_adapter = mock.MagicMock()
        mock_adapter.dimension_check = mock.AsyncMock(return_value=[[0.1, 0.2]])
        mock_build.return_value = mock_adapter

        result = await _perform_connectivity_check(
            "text-embedding-ada-002",
            "embedding",
            "https://api.openai.com/v1/embeddings",
            "test-key",
        )
        assert result is True
        mock_build.assert_called_once_with(
            {"base_url": "https://api.openai.com/v1/embeddings", "api_key": "test-key",
             "ssl_verify": True, "model_type": "embedding"},
            "embedding", "embedding", None, model_name="text-embedding-ada-002",
        )


@pytest.mark.asyncio
async def test_infer_model_factory_dashscope():
    """L47: _infer_model_factory returns DASHSCOPE_MODEL_FACTORY for dashscope URLs"""
    from management.services.model.probe import _infer_model_factory
    result = _infer_model_factory("embedding", "https://dashscope.aliyuncs.com/v1/", None)
    assert result == "dashscope"


@pytest.mark.asyncio
async def test_infer_model_factory_siliconflow():
    """L47: _infer_model_factory returns SILICONFLOW_MODEL_FACTORY for siliconflow URLs"""
    from management.services.model.probe import _infer_model_factory
    result = _infer_model_factory("multi_embedding", "https://api.siliconflow.cn/v1/", None)
    assert result == "silicon"


@pytest.mark.asyncio
async def test_perform_connectivity_check_multi_embedding_dashscope():
    """multi_embedding with model_factory=dashscope routes through build_adapter_fresh"""
    with mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        mock_adapter = mock.MagicMock()
        mock_adapter.dimension_check = mock.AsyncMock(return_value=[[0.1, 0.2, 0.3]])
        mock_build.return_value = mock_adapter

        result = await _perform_connectivity_check(
            "text-embedding-3-large",
            "multi_embedding",
            "https://dashscope.aliyuncs.com/v1/",
            "test-key",
            model_factory="dashscope",
        )
        assert result is True
        mock_build.assert_called_once_with(
            {"model_factory": "dashscope",
             "base_url": "https://dashscope.aliyuncs.com/v1/embeddings",
             "api_key": "test-key", "ssl_verify": True,
             "model_type": "multi_embedding"},
            "multi_embedding", "multiEmbedding", None,
            model_name="text-embedding-3-large",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("model_name", ["speech_istreaming", "volc.seedasr.sauc.duration"])
async def test_perform_connectivity_check_stt_volc(model_name):
    """Forward the selected Volcano STT model and its application credentials."""
    with mock.patch("management.services.model.health.get_voice_service") as mock_get_voice_service:
        mock_service_instance = mock.MagicMock()
        async_mock = mock.AsyncMock(return_value=True)
        mock_service_instance.check_voice_connectivity = async_mock
        mock_get_voice_service.return_value = mock_service_instance

        result = await _perform_connectivity_check(
            model_name, "stt", "https://volc.example.com", "test-key",
            model_factory="volcengine", model_appid="app-123", access_token="tok-456",
        )

        assert result is True
        mock_service_instance.check_voice_connectivity.assert_awaited_once_with(
            model_type="stt",
            stt_config={
                "model_factory": "volcengine",
                "model": model_name,
                "model_appid": "app-123",
                "access_token": "tok-456",
                "base_url": "https://volc.example.com",
            }
        )


@pytest.mark.asyncio
async def test_perform_connectivity_check_tts_success():
    """L268-294: TTS connectivity check with Ali TTS (default)"""
    with mock.patch("management.services.model.health.get_voice_service") as mock_get_voice_service:
        mock_service_instance = mock.MagicMock()
        async_mock = mock.AsyncMock(return_value=True)
        mock_service_instance.check_voice_connectivity = async_mock
        mock_get_voice_service.return_value = mock_service_instance

        result = await _perform_connectivity_check(
            "some-tts-model", "tts", "https://api.openai.com", "test-key",
        )

        assert result is True
        mock_service_instance.check_voice_connectivity.assert_called_once_with(
            model_type="tts",
            stt_config={
                "api_key": "test-key",
                "base_url": "https://api.openai.com",
                "model": "some-tts-model",
            }
        )


@pytest.mark.asyncio
async def test_perform_connectivity_check_tts_volc():
    """L274-284: TTS with volcengine factory uses appid/access_token path"""
    with mock.patch("management.services.model.health.get_voice_service") as mock_get_voice_service:
        mock_service_instance = mock.MagicMock()
        async_mock = mock.AsyncMock(return_value=True)
        mock_service_instance.check_voice_connectivity = async_mock
        mock_get_voice_service.return_value = mock_service_instance

        result = await _perform_connectivity_check(
            "some-tts-model", "tts", "https://volc.example.com", "test-key",
            model_factory="volcengine", model_appid="app-123", access_token="tok-456",
        )

        assert result is True
        mock_service_instance.check_voice_connectivity.assert_called_once_with(
            model_type="tts",
            stt_config={
                "model_factory": "volcengine",
                "model_appid": "app-123",
                "access_token": "tok-456",
                "base_url": "https://volc.example.com",
            }
        )


@pytest.mark.asyncio
async def test_provider_catalog_connectivity_check_unknown_factory():
    """L117: _provider_catalog_connectivity_check returns False for unknown factory"""
    from management.services.model.health import _provider_catalog_connectivity_check
    result = await _provider_catalog_connectivity_check(
        "some-model", "vlm", "test-key", model_factory="unknown_provider",
    )
    assert result is False


@pytest.mark.asyncio
async def test_check_model_connectivity_ssl_verify_fallback():
    """L334-335, L355: ssl_verify_fallback triggers second connectivity check with ssl_verify=False"""
    with mock.patch("management.services.model.health.get_model_by_display_name") as mock_get_model, \
            mock.patch("management.services.model.health.update_model_record") as mock_update, \
            mock.patch("management.services.model.health.ModelConnectStatusEnum") as mock_enum, \
            mock.patch("management.services.model.health._perform_connectivity_check") as mock_connectivity:

        mock_enum.AVAILABLE.value = "available"
        mock_enum.UNAVAILABLE.value = "unavailable"
        mock_enum.DETECTING.value = "detecting"

        mock_get_model.return_value = {
            "model_id": "model123",
            "model_repo": "openai",
            "model_name": "gpt-4",
            "model_type": "vlm",
            "base_url": "https://api.openai.com",
            "api_key": "test-key",
            "ssl_verify": True,
        }
        # First call fails, second succeeds
        mock_connectivity.side_effect = [False, True]

        result = await check_model_connectivity("GPT-4", "tenant456")

        assert result["connectivity"] is True
        assert mock_connectivity.call_count == 2
        # First call with ssl_verify=True
        mock_connectivity.assert_any_call(
            "openai/gpt-4", "vlm", "https://api.openai.com", "test-key", True,
            None, None, None, "GPT-4", None,
        )
        # Second call with ssl_verify=False (fallback)
        mock_connectivity.assert_any_call(
            "openai/gpt-4", "vlm", "https://api.openai.com", "test-key", False,
            None, None, None, "GPT-4", None,
        )
        # Verify ssl_verify=False was saved to the record
        mock_update.assert_any_call("model123", {"connect_status": "available", "ssl_verify": False}, tenant_id="tenant456")


@pytest.mark.asyncio
async def test_embedding_dimension_check_multi_embedding_dashscope():
    """_embedding_dimension_check routes dashscope multi_embedding through build_adapter_fresh"""
    with mock.patch("management.services.model.probe.build_adapter_fresh") as mock_build:
        mock_adapter = mock.MagicMock()
        mock_adapter.dimension_check = mock.AsyncMock(return_value=[[0.1, 0.2, 0.3, 0.4]])
        mock_build.return_value = mock_adapter

        dimension = await _embedding_dimension_check(
            "text-embedding-v2", "multi_embedding",
            "https://dashscope.aliyuncs.com/v1/", "test-key",
            model_factory="dashscope",
        )

        assert dimension == 4
        mock_build.assert_called_once()
        mock_adapter.dimension_check.assert_called_once()


@pytest.mark.asyncio
async def test_verify_model_config_connectivity_ssl_verify_fallback():
    """verify_model_config_connectivity falls back to ssl_verify=False on failure"""
    with mock.patch("management.services.model.health._perform_connectivity_check") as mock_connectivity:
        # First call fails, second succeeds
        mock_connectivity.side_effect = [False, True]

        model_config = {
            "model_name": "gpt-4",
            "model_type": "vlm",
            "base_url": "https://api.openai.com",
            "api_key": "test-key",
            "ssl_verify": True,
        }

        result = await verify_model_config_connectivity(model_config)

        assert result["connectivity"] is True
        assert mock_connectivity.call_count == 2
        mock_connectivity.assert_any_call(
            "gpt-4", "vlm", "https://api.openai.com", "test-key", True,
            "openai", None, None, None, None,
            temperature=None, top_p=None, extra_params=None,
        )
        mock_connectivity.assert_any_call(
            "gpt-4", "vlm", "https://api.openai.com", "test-key", False,
            "openai", None, None, None, None,
            temperature=None, top_p=None, extra_params=None,
        )


def test_embedding_url_candidates_empty_base_url():
    """_embedding_url_candidates has no probe target when base_url is empty."""
    from management.services.model.probe import _embedding_url_candidates

    assert _embedding_url_candidates("") == []


def test_embedding_url_candidates_orders_endpoint_first():
    """_embedding_url_candidates probes the /embeddings endpoint before the URL as given."""
    from management.services.model.probe import _embedding_url_candidates

    assert _embedding_url_candidates("https://api.openai.com/v1") == [
        "https://api.openai.com/v1/embeddings",
        "https://api.openai.com/v1",
    ]
    assert _embedding_url_candidates("https://api.openai.com/v1/embeddings") == [
        "https://api.openai.com/v1/embeddings",
    ]


@pytest.mark.asyncio
async def test_perform_connectivity_check_embedding_falls_back_to_given_url():
    """Connectivity succeeds on the given URL when the /embeddings endpoint does not answer."""
    with mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        mock_adapter = mock.MagicMock()
        mock_adapter.dimension_check = mock.AsyncMock(side_effect=[[], [[0.1, 0.2]]])
        mock_build.return_value = mock_adapter

        result = await _perform_connectivity_check(
            "text-embedding-ada-002",
            "embedding",
            "https://api.openai.com/v1",
            "test-key",
        )

        assert result is True
        assert mock_build.call_count == 2
        assert mock_build.call_args_list[0][0][0]["base_url"] == "https://api.openai.com/v1/embeddings"
        assert mock_build.call_args_list[1][0][0]["base_url"] == "https://api.openai.com/v1"


@pytest.mark.asyncio
async def test_perform_connectivity_check_embedding_all_candidates_fail():
    """Connectivity is False when no candidate URL serves embeddings."""
    with mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        mock_adapter = mock.MagicMock()
        mock_adapter.dimension_check = mock.AsyncMock(return_value=[])
        mock_build.return_value = mock_adapter

        result = await _perform_connectivity_check(
            "text-embedding-ada-002",
            "embedding",
            "https://api.openai.com/v1",
            "test-key",
        )

        assert result is False
        assert mock_build.call_count == 2


@pytest.mark.asyncio
async def test_perform_connectivity_check_embedding_empty_base_url():
    """Connectivity is False without probing when base_url is empty."""
    with mock.patch("management.services.model.health.build_adapter_fresh") as mock_build:
        result = await _perform_connectivity_check(
            "text-embedding-ada-002",
            "embedding",
            "",
            "test-key",
        )

        assert result is False
        mock_build.assert_not_called()
