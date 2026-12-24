# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise provider-specific Runtime checks without loading Management adapters."""

from unittest import mock

import httpx
import pytest

from runtime.model.health import _perform_connectivity_check
from runtime.model.probe import _embedding_dimension_check


@pytest.mark.asyncio
async def test_perform_connectivity_check_embedding():
    # Setup
    with mock.patch("runtime.model.health.build_adapter_fresh") as mock_build:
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
    with mock.patch("runtime.model.health.build_adapter_fresh") as mock_build:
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
    with mock.patch("runtime.model.health.build_adapter_fresh") as mock_build:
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
async def test_perform_connectivity_check_vlm():
    # Setup
    with mock.patch("runtime.model.health.MessageObserver") as mock_observer, \
            mock.patch("runtime.model.health.build_adapter_fresh") as mock_build:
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
    with mock.patch("runtime.model.health.MessageObserver") as mock_observer, \
            mock.patch("runtime.model.health.build_adapter_fresh") as mock_build:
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

    with mock.patch("runtime.model.health.build_adapter_fresh") as mock_build, \
            mock.patch("runtime.model.health.httpx.AsyncClient", client_cls):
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

    with mock.patch("runtime.model.health.build_adapter_fresh") as mock_build, \
            mock.patch("runtime.model.health.httpx.AsyncClient", client_cls):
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

    with mock.patch("runtime.model.health.build_adapter_fresh") as mock_build, \
            mock.patch("runtime.model.health.httpx.AsyncClient", client_cls):
        result = await _perform_connectivity_check(
            "baidu/ERNIE-Image-Turbo",
            "vlm2",
            "https://api.siliconflow.cn/v1/",
            "test-key",
        )

    assert result is False
    mock_build.assert_not_called()


@pytest.mark.asyncio
async def test_perform_connectivity_check_stt():
    # Setup
    with mock.patch("runtime.model.health.VoiceProvider") as mock_get_voice_service:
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
    with mock.patch("runtime.model.health.build_adapter_fresh") as mock_build:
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
    with mock.patch("runtime.model.health.MessageObserver") as mock_observer, \
            mock.patch("runtime.model.health.build_adapter_fresh") as mock_build:
        mock_observer_instance = mock.MagicMock()
        mock_observer.return_value = mock_observer_instance

        mock_adapter = mock.MagicMock()
        mock_adapter.health_check = mock.AsyncMock(return_value=True)
        mock_build.return_value = mock_adapter

        # Execute with localhost which should be normalized
        result = await _perform_connectivity_check(
            "gpt-4",
            "vlm",
            "http://localhost:8080",
            "test-key",
        )

        # Assert
        assert result is True
        # Ensure api_base has been normalized when calling the adapter builder
        mock_build.assert_called_once_with(
            {"base_url": "http://host.docker.internal:8080", "api_key": "test-key",
             "ssl_verify": True, "model_factory": None},
            "vlm", "vlm", None,
            observer=mock_observer_instance,
            model_name="gpt-4",
            display_name=None,
        )


@pytest.mark.asyncio
async def test_perform_connectivity_check_base_url_normalization_127001():
    # Setup
    with mock.patch("runtime.model.health.MessageObserver") as mock_observer, \
            mock.patch("runtime.model.health.build_adapter_fresh") as mock_build:
        mock_observer_instance = mock.MagicMock()
        mock_observer.return_value = mock_observer_instance

        mock_adapter = mock.MagicMock()
        mock_adapter.health_check = mock.AsyncMock(return_value=True)
        mock_build.return_value = mock_adapter

        # Execute with 127.0.0.1 which should be normalized
        result = await _perform_connectivity_check(
            "gpt-4",
            "vlm",
            "http://127.0.0.1:8000",
            "test-key",
        )

        # Assert
        assert result is True
        # Ensure api_base has been normalized when calling the adapter builder
        mock_build.assert_called_once_with(
            {"base_url": "http://host.docker.internal:8000", "api_key": "test-key",
             "ssl_verify": True, "model_factory": None},
            "vlm", "vlm", None,
            observer=mock_observer_instance,
            model_name="gpt-4",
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
async def test_embedding_dimension_check_embedding_success():
    with mock.patch("runtime.model.probe.build_adapter_fresh") as mock_build:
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
    with mock.patch("runtime.model.probe.build_adapter_fresh") as mock_build:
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
    with mock.patch("runtime.model.probe.build_adapter_fresh") as mock_build:
        mock_adapter = mock.MagicMock()
        mock_adapter.dimension_check = mock.AsyncMock(
            return_value=[])
        mock_build.return_value = mock_adapter

        dimension = await _embedding_dimension_check(
            "test-embedding", "embedding", "http://test.com", "test-key"
        )
        assert dimension == 0


@pytest.mark.asyncio
async def test_embedding_dimension_check_multi_embedding_empty_response():
    """Test multi_embedding dimension check with an empty response."""
    with mock.patch("runtime.model.probe.build_adapter_fresh") as mock_build, \
            mock.patch("runtime.model.probe.logging") as mock_logging:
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
async def test_perform_connectivity_check_vlm_sets_monitoring_operation():
    with mock.patch("runtime.model.health.MessageObserver") as mock_observer, \
            mock.patch("runtime.model.health.build_adapter_fresh") as mock_build, \
            mock.patch("runtime.model.health.set_monitoring_operation") as mock_set_op:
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
async def test_normalize_embedding_url_already_has_suffix():
    """_normalize_embedding_url returns early when URL already contains /embeddings, so the adapter receives the unmodified URL."""
    with mock.patch("runtime.model.health.build_adapter_fresh") as mock_build:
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
    with mock.patch("runtime.model.health.build_adapter_fresh") as mock_build:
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
    with mock.patch("runtime.model.health.VoiceProvider") as mock_get_voice_service:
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
    with mock.patch("runtime.model.health.VoiceProvider") as mock_get_voice_service:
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
    with mock.patch("runtime.model.health.VoiceProvider") as mock_get_voice_service:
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
async def test_embedding_dimension_check_multi_embedding_dashscope():
    """_embedding_dimension_check routes dashscope multi_embedding through build_adapter_fresh"""
    with mock.patch("runtime.model.probe.build_adapter_fresh") as mock_build:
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
    with mock.patch("runtime.model.health.build_adapter_fresh") as mock_build:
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
    with mock.patch("runtime.model.health.build_adapter_fresh") as mock_build:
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
    with mock.patch("runtime.model.health.build_adapter_fresh") as mock_build:
        result = await _perform_connectivity_check(
            "text-embedding-ada-002",
            "embedding",
            "",
            "test-key",
        )

        assert result is False
        mock_build.assert_not_called()
