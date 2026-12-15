# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for TokenPonyModelProvider module.

Tests cover model fetching, type classification, and error handling.
"""

import pytest
from unittest.mock import MagicMock, AsyncMock, patch
from pytest_mock import MockFixture

import httpx

from runtime.model.providers.tokenpony_provider import TokenPonyModelProvider


class TestTokenPonyModelProvider:
    """Tests for TokenPonyModelProvider class."""

    @pytest.mark.asyncio
    async def test_get_models_llm_surfaces_capacity_hints(self, mocker: MockFixture):
        """Provider token metadata is returned as advisory capacity hints."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "data": [
                {
                    "id": "claude-3-opus",
                    "object": "model",
                    "owned_by": "openai",
                    "context_window": 128000,
                    "max_completion_tokens": "16384",
                    "tokenizer_family": "o200k_base",
                }
            ]
        }
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_response

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)

        mocker.patch(
            "runtime.model.providers.tokenpony_provider.httpx.AsyncClient",
            return_value=mock_cm
        )

        provider = TokenPonyModelProvider()
        result = await provider.get_models({
            "model_type": "llm",
            "api_key": "test-api-key",
        })

        assert result[0]["context_window_tokens"] == 128000
        assert result[0]["max_output_tokens"] == 16384
        assert result[0]["tokenizer_family"] == "o200k_base"
        assert result[0]["capacity_source"] == "provider_candidate"

    @pytest.mark.asyncio
    async def test_get_models_vlm2_only_returns_image_generation_models(self, mocker: MockFixture):
        """Image generation slot only returns image-generation multimodal models."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "data": [
                {
                    "id": "qwen-vl-plus",
                    "object": "model",
                    "owned_by": "qwen"
                },
                {
                    "id": "flux-image-pro",
                    "object": "model",
                    "owned_by": "flux"
                },
                {
                    "id": "qwen-vl-max",
                    "object": "model",
                    "owned_by": "qwen"
                },
                {
                    "id": "qwen-plus",
                    "object": "model",
                    "owned_by": "qwen"
                }
            ]
        }
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_response

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)

        mocker.patch(
            "runtime.model.providers.tokenpony_provider.httpx.AsyncClient",
            return_value=mock_cm
        )

        provider = TokenPonyModelProvider()
        provider_config = {
            "model_type": "vlm2",
            "api_key": "test-api-key"
        }

        result = await provider.get_models(provider_config)

        assert len(result) == 1
        assert result[0]["id"] == "flux-image-pro"
        assert result[0]["model_type"] == "vlm2"
        assert result[0]["model_tag"] == "chat"

    @pytest.mark.asyncio
    async def test_get_models_vlm3_only_returns_video_understanding_models(self, mocker: MockFixture):
        """Video understanding slot excludes image generation and text-only models."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "data": [
                {
                    "id": "flux-image-pro",
                    "object": "model",
                    "owned_by": "flux"
                },
                {
                    "id": "qwen-omni-video",
                    "object": "model",
                    "owned_by": "qwen"
                },
                {
                    "id": "qwen3-omni-30b-a3b-instruct",
                    "object": "model",
                    "owned_by": "qwen"
                },
                {
                    "id": "qwen-plus",
                    "object": "model",
                    "owned_by": "qwen"
                }
            ]
        }
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_response

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)

        mocker.patch(
            "runtime.model.providers.tokenpony_provider.httpx.AsyncClient",
            return_value=mock_cm
        )

        provider = TokenPonyModelProvider()
        provider_config = {
            "model_type": "vlm3",
            "api_key": "test-api-key"
        }

        result = await provider.get_models(provider_config)

        assert [model["id"] for model in result] == ["qwen-omni-video", "qwen3-omni-30b-a3b-instruct"]
        assert all(model["model_type"] == "vlm3" for model in result)
        assert all(model["model_tag"] == "chat" for model in result)

    @pytest.mark.asyncio
    async def test_get_models_rerank_success(self, mocker: MockFixture):
        """Test successful model retrieval for rerank models."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "data": [
                {
                    "id": "gte-rerank-base",
                    "object": "model",
                    "owned_by": "gte"
                }
            ]
        }
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_response

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)

        mocker.patch(
            "runtime.model.providers.tokenpony_provider.httpx.AsyncClient",
            return_value=mock_cm
        )
        mocker.patch(
            "runtime.model.providers.tokenpony_provider.TOKENPONY_GET_URL",
            "https://api.tokenpony.cn/v1/models"
        )

        provider = TokenPonyModelProvider()
        provider_config = {
            "model_type": "rerank",
            "api_key": "test-api-key"
        }

        result = await provider.get_models(provider_config)

        assert len(result) == 1
        assert result[0]["id"] == "gte-rerank-base"
        assert result[0]["model_type"] == "rerank"
        assert result[0]["model_tag"] == "rerank"

    @pytest.mark.asyncio
    async def test_get_models_tts_success(self, mocker: MockFixture):
        """Test successful model retrieval for TTS models."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "data": [
                {
                    "id": "tts-1-hd",
                    "object": "model",
                    "owned_by": "openai"
                }
            ]
        }
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_response

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)

        mocker.patch(
            "runtime.model.providers.tokenpony_provider.httpx.AsyncClient",
            return_value=mock_cm
        )
        mocker.patch(
            "runtime.model.providers.tokenpony_provider.TOKENPONY_GET_URL",
            "https://api.tokenpony.cn/v1/models"
        )

        provider = TokenPonyModelProvider()
        provider_config = {
            "model_type": "tts",
            "api_key": "test-api-key"
        }

        result = await provider.get_models(provider_config)

        assert len(result) == 1
        assert result[0]["id"] == "tts-1-hd"
        assert result[0]["model_type"] == "tts"
        assert result[0]["model_tag"] == "tts"

    @pytest.mark.asyncio
    async def test_get_models_stt_success(self, mocker: MockFixture):
        """Test successful model retrieval for STT models."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "data": [
                {
                    "id": "stt-whisper-1",
                    "object": "model",
                    "owned_by": "openai"
                }
            ]
        }
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_response

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)

        mocker.patch(
            "runtime.model.providers.tokenpony_provider.httpx.AsyncClient",
            return_value=mock_cm
        )
        mocker.patch(
            "runtime.model.providers.tokenpony_provider.TOKENPONY_GET_URL",
            "https://api.tokenpony.cn/v1/models"
        )

        provider = TokenPonyModelProvider()
        provider_config = {
            "model_type": "stt",
            "api_key": "test-api-key"
        }

        result = await provider.get_models(provider_config)

        assert len(result) == 1
        assert result[0]["id"] == "stt-whisper-1"
        assert result[0]["model_type"] == "stt"
        assert result[0]["model_tag"] == "stt"

    @pytest.mark.asyncio
    async def test_get_models_multi_embedding_success(self, mocker: MockFixture):
        """Test successful model retrieval for multi-embedding models."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "data": [
                {
                    "id": "bge-large",
                    "object": "model",
                    "owned_by": "bge"
                }
            ]
        }
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_response

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)

        mocker.patch(
            "runtime.model.providers.tokenpony_provider.httpx.AsyncClient",
            return_value=mock_cm
        )
        mocker.patch(
            "runtime.model.providers.tokenpony_provider.TOKENPONY_GET_URL",
            "https://api.tokenpony.cn/v1/models"
        )

        provider = TokenPonyModelProvider()
        provider_config = {
            "model_type": "multi_embedding",
            "api_key": "test-api-key"
        }

        result = await provider.get_models(provider_config)

        assert len(result) == 1
        assert result[0]["id"] == "bge-large"
        assert result[0]["model_type"] == "embedding"

    @pytest.mark.asyncio
    async def test_get_models_http_error(self, mocker: MockFixture):
        """Test handling of HTTP error."""
        mock_client = AsyncMock()
        mock_client.get.side_effect = httpx.HTTPStatusError(
            "Error",
            request=MagicMock(),
            response=MagicMock(status_code=500)
        )

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)

        mocker.patch(
            "runtime.model.providers.tokenpony_provider.httpx.AsyncClient",
            return_value=mock_cm
        )
        mocker.patch(
            "runtime.model.providers.tokenpony_provider.TOKENPONY_GET_URL",
            "https://api.tokenpony.cn/v1/models"
        )

        provider = TokenPonyModelProvider()
        provider_config = {
            "model_type": "llm",
            "api_key": "test-api-key"
        }

        result = await provider.get_models(provider_config)

        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0]["_error"] == "server_error"

    @pytest.mark.asyncio
    async def test_get_models_401_returns_authentication_failed(self, mocker: MockFixture):
        """401 from provider surfaces the authentication_failed error code."""
        mock_client = AsyncMock()
        mock_client.get.side_effect = httpx.HTTPStatusError(
            "Unauthorized",
            request=MagicMock(),
            response=MagicMock(status_code=401),
        )

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)

        mocker.patch(
            "runtime.model.providers.tokenpony_provider.httpx.AsyncClient",
            return_value=mock_cm
        )
        mocker.patch(
            "runtime.model.providers.tokenpony_provider.TOKENPONY_GET_URL",
            "https://api.tokenpony.cn/v1/models"
        )

        provider = TokenPonyModelProvider()
        provider_config = {
            "model_type": "llm",
            "api_key": "test-api-key"
        }

        result = await provider.get_models(provider_config)

        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0]["_error"] == "authentication_failed"

    @pytest.mark.asyncio
    async def test_get_models_timeout(self, mocker: MockFixture):
        """Test handling of connection timeout."""
        mock_client = AsyncMock()
        mock_client.get.side_effect = httpx.ConnectTimeout("Timeout")

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)

        mocker.patch(
            "runtime.model.providers.tokenpony_provider.httpx.AsyncClient",
            return_value=mock_cm
        )
        mocker.patch(
            "runtime.model.providers.tokenpony_provider.TOKENPONY_GET_URL",
            "https://api.tokenpony.cn/v1/models"
        )

        provider = TokenPonyModelProvider()
        provider_config = {
            "model_type": "llm",
            "api_key": "test-api-key"
        }

        result = await provider.get_models(provider_config)

        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0]["_error"] == "connection_failed"

    @pytest.mark.asyncio
    async def test_get_models_unknown_type_returns_empty(self, mocker: MockFixture):
        """Test that unknown model type returns empty list."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "data": [
                {
                    "id": "gpt-4",
                    "object": "model",
                    "owned_by": "openai"
                }
            ]
        }
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_response

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)

        mocker.patch(
            "runtime.model.providers.tokenpony_provider.httpx.AsyncClient",
            return_value=mock_cm
        )
        mocker.patch(
            "runtime.model.providers.tokenpony_provider.TOKENPONY_GET_URL",
            "https://api.tokenpony.cn/v1/models"
        )

        provider = TokenPonyModelProvider()
        provider_config = {
            "model_type": "unknown_type",
            "api_key": "test-api-key"
        }

        result = await provider.get_models(provider_config)

        assert result == []
