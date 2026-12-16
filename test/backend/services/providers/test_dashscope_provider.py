# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for DashScopeModelProvider module.

Tests cover model fetching, type classification, error handling, and
the multi-bucket classification feature where one model can appear in
multiple categories (e.g., qwen3.7-plus in vlm, vlm3, and llm).
"""

import pytest
from unittest.mock import MagicMock, AsyncMock
from pytest_mock import MockFixture

import httpx

from runtime.model.providers.dashscope_provider import (
    DashScopeModelProvider,
    _modality_set,
    _has_keyword,
    _is_dashscope_explicit_image_understanding_model,
    _is_dashscope_image_generation_model,
    _is_dashscope_video_understanding_model,
    _is_dashscope_image_understanding_model,
)


# =============================================================================
# Helper / unit function tests
# =============================================================================


class TestModalitySet:
    """Tests for _modality_set helper."""

    def test_none_returns_empty_set(self):
        assert _modality_set(None) == set()

    def test_single_string_lowercased(self):
        assert _modality_set("Text") == {"text"}

class TestHasKeyword:
    """Tests for _has_keyword helper."""

    def test_substring_matching(self):
        """Keywords are matched as substrings (case-sensitive)."""
        assert _has_keyword("qwen-vl-plus", ("qwen-vl",)) is True
        assert _has_keyword("qwen-vl-plus", ("vl-plus",)) is True



class TestVideoUnderstandingDetection:
    """Tests for _is_dashscope_video_understanding_model."""

    def test_video_input_with_text_output(self):
        assert _is_dashscope_video_understanding_model(
            "model-x", "", {"video", "text"}, {"text"}
        ) is True


# =============================================================================
# DashScopeModelProvider integration tests
# =============================================================================


class TestDashScopeModelProvider:
    """Tests for DashScopeModelProvider.get_models."""

    def _setup_mock_client(self, mocker, mock_response):
        """Set up mock for httpx.AsyncClient with proper context manager."""
        mock_client = AsyncMock()
        mock_client.get.return_value = mock_response

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)

        mocker.patch(
            "runtime.model.providers.dashscope_provider.httpx.AsyncClient",
            return_value=mock_cm,
        )
        return mock_cm

    # -------------------------------------------------------------------------
    # LLM (chat) tests
    # -------------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_get_models_llm_surfaces_capacity_hints(self, mocker: MockFixture):
        """Provider token metadata is returned as advisory capacity hints."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "output": {
                "models": [
                    {
                        "model": "qwen-plus",
                        "description": "Advanced text generation",
                        "inference_metadata": {
                            "request_modality": ["Text"],
                            "response_modality": ["Text"],
                            "context_length": 131072,
                            "max_output_tokens": "8192",
                            "tokenizer_family": "qwen",
                        },
                    }
                ]
            }
        }
        mock_response.raise_for_status = MagicMock()
        self._setup_mock_client(mocker, mock_response)

        provider = DashScopeModelProvider()
        result = await provider.get_models({
            "model_type": "llm",
            "api_key": "test-api-key",
        })

        assert result[0]["context_window_tokens"] == 131072
        assert result[0]["max_output_tokens"] == 8192
        assert result[0]["tokenizer_family"] == "qwen"
        assert result[0]["capacity_source"] == "provider_candidate"

    # -------------------------------------------------------------------------
    # VLM - image understanding tests
    # -------------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_get_models_vlm_with_image_input(self, mocker: MockFixture):
        """Image+Text input models are classified as vlm."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "output": {
                "models": [
                    {
                        "model": "qwen-vl-plus",
                        "description": "Vision language model",
                        "inference_metadata": {
                            "request_modality": ["Image", "Text"],
                            "response_modality": ["Text"],
                        },
                    },
                ]
            }
        }
        mock_response.raise_for_status = MagicMock()
        self._setup_mock_client(mocker, mock_response)

        provider = DashScopeModelProvider()
        result = await provider.get_models({
            "model_type": "vlm",
            "api_key": "test-api-key",
        })

        assert len(result) == 1
        assert result[0]["id"] == "qwen-vl-plus"
        assert result[0]["model_type"] == "vlm"
        assert result[0]["model_tag"] == "chat"

    # -------------------------------------------------------------------------
    # VLM2 - image generation tests
    # -------------------------------------------------------------------------

    # -------------------------------------------------------------------------
    # VLM3 - video understanding tests
    # -------------------------------------------------------------------------

    # -------------------------------------------------------------------------
    # Multi-bucket classification (key new feature)
    # -------------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_multibucket_different_models_in_different_buckets(self, mocker: MockFixture):
        """Verify bucket isolation and correct cross-bucket membership.

        - qwen3.7-plus: video input → vlm3, also image input → vlm, also text → llm
        - qwen-turbo: text only → llm
        - wanx-turbo: image output (keyword) → vlm2; text input + text output → also llm
        """
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "output": {
                "models": [
                    {
                        "model": "qwen3.7-plus",
                        "description": "Video + image model",
                        "inference_metadata": {
                            "request_modality": ["Video", "Text"],
                            "response_modality": ["Text"],
                        },
                    },
                    {
                        "model": "qwen-turbo",
                        "description": "Text only",
                        "inference_metadata": {
                            "request_modality": ["Text"],
                            "response_modality": ["Text"],
                        },
                    },
                    {
                        "model": "wanx-turbo",
                        "description": "Image gen",
                        "inference_metadata": {
                            "request_modality": ["Text"],
                            "response_modality": ["Image"],
                        },
                    },
                ]
            }
        }
        mock_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_response
        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)
        mocker.patch(
            "runtime.model.providers.dashscope_provider.httpx.AsyncClient",
            return_value=mock_cm,
        )

        provider = DashScopeModelProvider()

        vlm3_ids = {m["id"] for m in await provider.get_models({"model_type": "vlm3", "api_key": "k"})}
        vlm2_ids = {m["id"] for m in await provider.get_models({"model_type": "vlm2", "api_key": "k"})}
        llm_ids = {m["id"] for m in await provider.get_models({"model_type": "llm", "api_key": "k"})}

        assert vlm3_ids == {"qwen3.7-plus"}
        assert vlm2_ids == {"wanx-turbo"}
        assert llm_ids == {"qwen-turbo", "qwen3.7-plus", "wanx-turbo"}

    # -------------------------------------------------------------------------
    # Specialized types (exclusive - embedding / rerank / stt / tts)
    # -------------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_get_models_multi_embedding_returns_embedding_bucket(self, mocker: MockFixture):
        """multi_embedding request returns the same embedding bucket as embedding."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "output": {
                "models": [
                    {
                        "model": "text-embedding-multimodal-v3",
                        "description": "Multimodal embedding",
                        "inference_metadata": {
                            "request_modality": ["Text", "Image"],
                            "response_modality": ["Text"],
                        },
                    }
                ]
            }
        }
        mock_response.raise_for_status = MagicMock()
        self._setup_mock_client(mocker, mock_response)

        provider = DashScopeModelProvider()
        result = await provider.get_models({
            "model_type": "multi_embedding",
            "api_key": "test-api-key",
        })

        assert len(result) == 1
        assert result[0]["id"] == "text-embedding-multimodal-v3"
        assert result[0]["model_type"] == "embedding"

    @pytest.mark.asyncio
    async def test_get_models_rerank_by_id_keyword(self, mocker: MockFixture):
        """Rerank models identified by 'rerank' in model ID."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "output": {
                "models": [
                    {
                        "model": "gte-rerank",
                        "description": "Reranking model",
                        "inference_metadata": {
                            "request_modality": ["Text"],
                            "response_modality": ["Text"],
                        },
                    }
                ]
            }
        }
        mock_response.raise_for_status = MagicMock()
        self._setup_mock_client(mocker, mock_response)

        provider = DashScopeModelProvider()
        result = await provider.get_models({
            "model_type": "rerank",
            "api_key": "test-api-key",
        })

        assert len(result) == 1
        assert result[0]["id"] == "gte-rerank"
        assert result[0]["model_type"] == "rerank"
        assert result[0]["model_tag"] == "rerank"

    @pytest.mark.asyncio
    async def test_get_models_stt_success(self, mocker: MockFixture):
        """Audio input with Text output is classified as stt."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "output": {
                "models": [
                    {
                        "model": "paraformer-realtime-v2",
                        "description": "Speech recognition",
                        "inference_metadata": {
                            "request_modality": ["Audio"],
                            "response_modality": ["Text"],
                        },
                    }
                ]
            }
        }
        mock_response.raise_for_status = MagicMock()
        self._setup_mock_client(mocker, mock_response)

        provider = DashScopeModelProvider()
        result = await provider.get_models({
            "model_type": "stt",
            "api_key": "test-api-key",
        })

        assert len(result) == 1
        assert result[0]["id"] == "paraformer-realtime-v2"
        assert result[0]["model_type"] == "stt"
        assert result[0]["model_tag"] == "stt"

    @pytest.mark.asyncio
    async def test_get_models_tts_excludes_video_audio_output(self, mocker: MockFixture):
        """Audio+Video response modality is excluded from tts (goes to stt)."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "output": {
                "models": [
                    {
                        "model": "omni-audio-video-model",
                        "description": "Audio and video output",
                        "inference_metadata": {
                            "request_modality": ["Text"],
                            "response_modality": ["Audio", "Video"],
                        },
                    },
                    {
                        "model": "pure-audio-tts",
                        "description": "Audio only output",
                        "inference_metadata": {
                            "request_modality": ["Text"],
                            "response_modality": ["Audio"],
                        },
                    },
                ]
            }
        }
        mock_response.raise_for_status = MagicMock()
        self._setup_mock_client(mocker, mock_response)

        provider = DashScopeModelProvider()
        result = await provider.get_models({
            "model_type": "tts",
            "api_key": "test-api-key",
        })

        assert len(result) == 1
        assert result[0]["id"] == "pure-audio-tts"

    # -------------------------------------------------------------------------
    # Pagination
    # -------------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_get_models_pagination(self, mocker: MockFixture):
        """Pagination correctly merges pages until models < page_size."""
        mock_response_page1 = MagicMock()
        mock_response_page1.status_code = 200
        mock_response_page1.json.return_value = {
            "output": {
                "models": [
                    {
                        "model": f"model-{i}",
                        "description": "test",
                        "inference_metadata": {
                            "request_modality": ["Text"],
                            "response_modality": ["Text"],
                        },
                    }
                    for i in range(100)
                ]
            }
        }
        mock_response_page1.raise_for_status = MagicMock()

        mock_response_page2 = MagicMock()
        mock_response_page2.status_code = 200
        mock_response_page2.json.return_value = {
            "output": {
                "models": [
                    {
                        "model": f"model-{i}",
                        "description": "test",
                        "inference_metadata": {
                            "request_modality": ["Text"],
                            "response_modality": ["Text"],
                        },
                    }
                    for i in range(100, 150)
                ]
            }
        }
        mock_response_page2.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get.side_effect = [mock_response_page1, mock_response_page2]

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)
        mocker.patch(
            "runtime.model.providers.dashscope_provider.httpx.AsyncClient",
            return_value=mock_cm,
        )

        provider = DashScopeModelProvider()
        result = await provider.get_models({
            "model_type": "llm",
            "api_key": "test-api-key",
        })

        assert len(result) == 150

    # -------------------------------------------------------------------------
    # Error handling
    # -------------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_get_models_empty_response(self, mocker: MockFixture):
        """Empty model list from API returns empty list."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"output": {"models": []}}
        mock_response.raise_for_status = MagicMock()
        self._setup_mock_client(mocker, mock_response)

        provider = DashScopeModelProvider()
        result = await provider.get_models({
            "model_type": "llm",
            "api_key": "test-api-key",
        })

        assert result == []

    @pytest.mark.asyncio
    async def test_get_models_http_error(self, mocker: MockFixture):
        """HTTP error returns error dict with connection_failed code."""
        mock_client = AsyncMock()
        mock_client.get.side_effect = httpx.HTTPStatusError(
            "Error",
            request=MagicMock(),
            response=MagicMock(status_code=500),
        )

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)
        mocker.patch(
            "runtime.model.providers.dashscope_provider.httpx.AsyncClient",
            return_value=mock_cm,
        )

        provider = DashScopeModelProvider()
        result = await provider.get_models({
            "model_type": "llm",
            "api_key": "test-api-key",
        })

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
            "runtime.model.providers.dashscope_provider.httpx.AsyncClient",
            return_value=mock_cm,
        )

        provider = DashScopeModelProvider()
        result = await provider.get_models({
            "model_type": "llm",
            "api_key": "test-api-key",
        })

        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0]["_error"] == "authentication_failed"

    @pytest.mark.asyncio
    async def test_get_models_timeout(self, mocker: MockFixture):
        """ConnectTimeout returns error dict."""
        mock_client = AsyncMock()
        mock_client.get.side_effect = httpx.ConnectTimeout("Timeout")

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)
        mocker.patch(
            "runtime.model.providers.dashscope_provider.httpx.AsyncClient",
            return_value=mock_cm,
        )

        provider = DashScopeModelProvider()
        result = await provider.get_models({
            "model_type": "llm",
            "api_key": "test-api-key",
        })

        assert isinstance(result, list)
        assert len(result) == 1
        assert result[0]["_error"] == "connection_failed"

    @pytest.mark.asyncio
    async def test_get_models_rate_limit_retry(self, mocker: MockFixture):
        """429 response triggers retry after sleeping."""
        rate_limit_response = MagicMock()
        rate_limit_response.status_code = 429

        ok_response = MagicMock()
        ok_response.status_code = 200
        ok_response.json.return_value = {
            "output": {
                "models": [
                    {
                        "model": "qwen-turbo",
                        "description": "Text generation",
                        "inference_metadata": {
                            "request_modality": ["Text"],
                            "response_modality": ["Text"],
                        },
                    }
                ]
            }
        }
        ok_response.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get.side_effect = [rate_limit_response, ok_response]

        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_client)
        mock_cm.__aexit__ = AsyncMock(return_value=None)
        mocker.patch(
            "runtime.model.providers.dashscope_provider.httpx.AsyncClient",
            return_value=mock_cm,
        )
        mocker.patch(
            "runtime.model.providers.dashscope_provider.asyncio.sleep",
            new=AsyncMock(),
        )

        provider = DashScopeModelProvider()
        result = await provider.get_models({
            "model_type": "llm",
            "api_key": "test-api-key",
        })

        assert mock_client.get.call_count == 2
        assert len(result) == 1
        assert result[0]["id"] == "qwen-turbo"

    @pytest.mark.asyncio
    async def test_get_models_unknown_type_returns_empty(self, mocker: MockFixture):
        """Unknown model type returns empty list."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "output": {
                "models": [
                    {
                        "model": "qwen-turbo",
                        "description": "Text generation",
                        "inference_metadata": {
                            "request_modality": ["Text"],
                            "response_modality": ["Text"],
                        },
                    }
                ]
            }
        }
        mock_response.raise_for_status = MagicMock()
        self._setup_mock_client(mocker, mock_response)

        provider = DashScopeModelProvider()
        result = await provider.get_models({
            "model_type": "unknown_type",
            "api_key": "test-api-key",
        })

        assert result == []
