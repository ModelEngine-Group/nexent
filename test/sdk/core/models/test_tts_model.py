# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Tests for BaseTTSModel abstract class.
"""
import pytest
from typing import Dict

from sdk.nexent.core.models.tts_model import BaseTTSModel


class ConcreteTTSModel(BaseTTSModel):
    """Concrete implementation of BaseTTSModel for testing."""

    def get_websocket_url(self) -> str:
        return "wss://test.com"

    def get_auth_headers(self) -> Dict[str, str]:
        return {}

    async def generate_speech(self, text: str, stream: bool = False):
        return b"test"

    async def check_connectivity(self) -> bool:
        return True



class TestIsTTSResultSuccessful:
    """Test _is_tts_result_successful method."""

    @pytest.fixture
    def model(self):
        return ConcreteTTSModel()

    @pytest.mark.parametrize("data", [b"audio data", b"\x00\x01\x02", b"hello world"])
    def test_bytes_with_data_returns_true(self, model, data):
        """Test that non-empty bytes return True."""
        assert model._is_tts_result_successful(data) is True

    def test_dict_with_text_key_returns_true(self, model):
        """Test that dict with 'text' key returns True."""
        result = {"text": "transcribed text"}
        assert model._is_tts_result_successful(result) is True

    def test_dict_with_error_key_returns_false(self, model):
        """Test that dict with 'error' key returns False regardless of other keys."""
        result = {"error": "something went wrong"}
        assert model._is_tts_result_successful(result) is False

    def test_string_returns_false(self, model):
        """Test that string returns False."""
        assert model._is_tts_result_successful("audio data") is False

class TestExtractTTSErrorMessage:
    """Test _extract_tts_error_message method."""

    @pytest.fixture
    def model(self):
        return ConcreteTTSModel()

    def test_dict_with_error_key(self, model):
        """Test extraction from dict with 'error' key."""
        result = {"error": "Something went wrong"}
        assert model._extract_tts_error_message(result) == "Something went wrong"

    def test_dict_with_message_key(self, model):
        """Test extraction from dict with 'message' key (when no 'error' key)."""
        result = {"message": "User requested cancellation"}
        assert model._extract_tts_error_message(result) == "User requested cancellation"

    def test_dict_with_only_other_keys(self, model):
        """Test extraction from dict with only other keys."""
        result = {"status": "failed", "code": 404}
        assert "Unknown error in result" in model._extract_tts_error_message(result)
        assert "404" in model._extract_tts_error_message(result)

    def test_dict_empty(self, model):
        """Test extraction from empty dict."""
        message = model._extract_tts_error_message({})
        assert "Unknown error in result" in message

    def test_none(self, model):
        """Test extraction from None."""
        message = model._extract_tts_error_message(None)
        assert "Unknown error in result" in message
        assert "None" in message

    def test_string(self, model):
        """Test extraction from string."""
        message = model._extract_tts_error_message("just a string")
        assert "Unknown error in result" in message
        assert "just a string" in message

    def test_bytes(self, model):
        """Test extraction from bytes."""
        message = model._extract_tts_error_message(b"audio data")
        assert "Unknown error in result" in message

    def test_int(self, model):
        """Test extraction from integer."""
        message = model._extract_tts_error_message(42)
        assert "Unknown error in result" in message
        assert "42" in message
