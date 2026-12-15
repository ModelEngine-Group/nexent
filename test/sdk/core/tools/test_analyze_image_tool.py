# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from sdk.nexent.core.tools import analyze_image_tool
from sdk.nexent.core.tools.analyze_image_tool import AnalyzeImageTool
from sdk.nexent.core.utils.observer import MessageObserver


@pytest.fixture
def mock_storage_client():
    class DummyStorage:
        pass

    return DummyStorage()


@pytest.fixture
def mock_vlm_model():
    return MagicMock()


@pytest.fixture
def mock_prompt_loader(monkeypatch):
    calls = []

    def _fake_get_prompt(language, path):
        calls.append((language, path))
        return {"system_prompt": "Describe {{ query }}"}

    monkeypatch.setattr(
        analyze_image_tool,
        "load_prompt",
        _fake_get_prompt,
    )
    return calls


@pytest.fixture
def observer_en():
    observer = MagicMock(spec=MessageObserver)
    observer.lang = "en"
    return observer


@pytest.fixture
def observer_zh():
    observer = MagicMock(spec=MessageObserver)
    observer.lang = "zh"
    return observer


@pytest.fixture
def tool(observer_en, mock_vlm_model, mock_storage_client):
    return AnalyzeImageTool(
        observer=observer_en,
        vlm_model=mock_vlm_model,
        storage_client=mock_storage_client,
    )


class TestAnalyzeImageTool:
    @pytest.mark.parametrize(
        "image_list,error_message",
        [
            (None, "image_urls cannot be None"),
            ("not-a-list", "image_urls must be a list of bytes"),
            ([], "image_urls must contain at least one image"),
        ],
    )
    def test_forward_impl_validates_inputs(
        self, tool, image_list, error_message
    ):
        with pytest.raises(ValueError, match=error_message):
            tool._forward_impl(image_list, "question")

    def test_forward_impl_wraps_model_errors(
        self, tool, mock_vlm_model, mock_prompt_loader
    ):
        mock_vlm_model.invoke_sync.side_effect = Exception("model failed")

        with pytest.raises(
            Exception,
            match="Error analyzing image: Failed to analyze image 1: model failed",
        ):
            tool._forward_impl([b"img"], "question")

        mock_vlm_model.invoke_sync.assert_called_once()


class TestAnalyzeImageToolEdgeCases:
    """Test edge cases and additional scenarios for AnalyzeImageTool."""

    def test_forward_impl_vlm_model_none(self, observer_en, mock_storage_client):
        """UT-BE-WMA-021: missing VLM returns a clear English Tool error."""
        tool = AnalyzeImageTool(
            observer=observer_en,
            vlm_model=None,
            storage_client=mock_storage_client,
        )

        with pytest.raises(Exception) as exc_info:
            tool._forward_impl([b"img"], "question")

        assert "Image understanding model is not configured" in str(
            exc_info.value)

    def test_load_save_object_manager_with_validate_url_access_callable(
        self, mock_vlm_model, mock_storage_client
    ):
        """Test that callable validate_url_access is passed to LoadSaveObjectManager."""
        with patch('sdk.nexent.core.tools.analyze_image_tool.LoadSaveObjectManager') as mock_manager_class:
            mock_manager_instance = MagicMock()
            mock_manager_class.return_value = mock_manager_instance
            mock_manager_instance.load_object.return_value = lambda x: x

            validate_callback = MagicMock()

            tool = AnalyzeImageTool(
                observer=MagicMock(),
                vlm_model=mock_vlm_model,
                storage_client=mock_storage_client,
                validate_url_access=validate_callback,
            )

            mock_manager_class.assert_called_once_with(
                storage_client=mock_storage_client,
                validate_url_access=validate_callback
            )

    def test_observer_add_message_not_called_when_none(self, mock_vlm_model, mock_storage_client):
        """Test that observer.add_message is not called when observer is None."""
        tool = AnalyzeImageTool(
            observer=None,
            vlm_model=mock_vlm_model,
            storage_client=mock_storage_client,
        )
        mock_vlm_model.invoke_sync.return_value = SimpleNamespace(
            content="Result")

        # Should not raise any exception
        result = tool._forward_impl([b"img"], "question")

        assert result == ["Result"]
        mock_vlm_model.invoke_sync.assert_called_once()
