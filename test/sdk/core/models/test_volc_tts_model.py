# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for Volcano TTS model.

Tests the VolcTTSModel and VolcTTSConfig classes.
"""
import gzip
import io
import os
import pytest
import types
from unittest.mock import AsyncMock, MagicMock, patch

import sys as _sys

_models_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../../sdk/nexent/core/models"))
_core_dir = os.path.dirname(_models_dir)
_nexent_dir = os.path.dirname(_core_dir)

_sdk_nexent_pkg = types.ModuleType("sdk.nexent")
_sdk_nexent_pkg.__path__ = [_nexent_dir]
_sdk_nexent_core_pkg = types.ModuleType("sdk.nexent.core")
_sdk_nexent_core_pkg.__path__ = [_core_dir]
_sdk_nexent_models_pkg = types.ModuleType("sdk.nexent.core.models")
_sdk_nexent_models_pkg.__path__ = [_models_dir]

_sys.modules["sdk.nexent"] = _sdk_nexent_pkg
_sys.modules["sdk.nexent.core"] = _sdk_nexent_core_pkg
_sys.modules["sdk.nexent.core.models"] = _sdk_nexent_models_pkg

_mock_websockets = MagicMock()
_mock_websockets.connect = MagicMock()
_mock_websockets.exceptions = MagicMock()


class _MockConnectionClosedError(Exception):
    def __init__(self, code, reason):
        self.code = code
        self.reason = reason
        super().__init__(reason)


_mock_websockets.exceptions.ConnectionClosedError = _MockConnectionClosedError
_mock_websockets.exceptions.WebSocketException = Exception
_mock_websockets.exceptions.ConnectionClosed = _MockConnectionClosedError

_mock_aiofiles = MagicMock()

_module_mocks = {
    "websockets": _mock_websockets,
    "aiofiles": _mock_aiofiles,
}

with patch.dict(_sys.modules, _module_mocks):
    from sdk.nexent.core.models.volc_tts_model import (
        VolcTTSModel,
        VolcTTSConfig,
        BaseTTSModel,
    )
    _volc_tts_module = _sys.modules[VolcTTSModel.__module__]

_volc_tts_module.websockets = _mock_websockets


class TestVolcTTSConfig:
    """Tests for VolcTTSConfig."""

    def test_config_init_default_values(self):
        """Test config initialization with default values."""
        config = VolcTTSConfig(appid="test_appid", token="test_token", speed_ratio=1.0)
        assert config.appid == "test_appid"
        assert config.token == "test_token"
        assert config.speed_ratio == 1.0
        assert config.ws_url == "wss://openspeech.bytedance.com/api/v1/tts/ws_binary"
        assert config.host == "openspeech.bytedance.com"
        assert config.encoding == "mp3"
        assert config.volume_ratio == 1.0
        assert config.pitch_ratio == 1.0
        assert config.cluster == "volcano_tts"
        assert config.resource_id == "seed-tts-2.0"
        assert config.voice_type == "zh_female_vv_uranus_bigtts"

    def test_config_init_custom_values(self):
        """Test config initialization with custom values."""
        config = VolcTTSConfig(
            appid="custom_appid",
            token="custom_token",
            speed_ratio=2.0,
            ws_url="wss://custom.url",
            host="custom.host.com",
            encoding="wav",
            volume_ratio=0.8,
            pitch_ratio=0.5,
            cluster="custom_cluster",
            resource_id="custom_resource",
            voice_type="custom_voice",
        )
        assert config.appid == "custom_appid"
        assert config.token == "custom_token"
        assert config.speed_ratio == 2.0
        assert config.ws_url == "wss://custom.url"
        assert config.host == "custom.host.com"
        assert config.encoding == "wav"
        assert config.volume_ratio == 0.8
        assert config.pitch_ratio == 0.5
        assert config.cluster == "custom_cluster"
        assert config.resource_id == "custom_resource"
        assert config.voice_type == "custom_voice"

class TestVolcTTSModelProtocolConstants:
    """Tests for protocol constants."""

    def test_message_types(self):
        """Test MESSAGE_TYPES constant mapping."""
        assert VolcTTSModel.MESSAGE_TYPES == {
            11: "audio-only server response",
            12: "frontend server response",
            15: "error message from server",
        }

    def test_message_type_specific_flags(self):
        """Test MESSAGE_TYPE_SPECIFIC_FLAGS constant mapping."""
        assert VolcTTSModel.MESSAGE_TYPE_SPECIFIC_FLAGS == {
            0: "no sequence number",
            1: "sequence number > 0",
            2: "last message from server (seq < 0)",
            3: "sequence number < 0",
        }

    def test_message_serialization_methods(self):
        """Test MESSAGE_SERIALIZATION_METHODS constant mapping."""
        assert VolcTTSModel.MESSAGE_SERIALIZATION_METHODS == {
            0: "no serialization",
            1: "JSON",
            15: "custom type",
        }

    def test_message_compressions(self):
        """Test MESSAGE_COMPRESSIONS constant mapping."""
        assert VolcTTSModel.MESSAGE_COMPRESSIONS == {
            0: "no compression",
            1: "gzip",
            15: "custom compression method",
        }

    def test_default_header(self):
        """Test DEFAULT_HEADER constant value."""
        assert VolcTTSModel.DEFAULT_HEADER == bytearray([0x11, 0x10, 0x11, 0x00])


class TestVolcTTSModelHeaderGeneration:
    """Tests for header generation methods."""

    def test_get_websocket_url(self):
        """Test get_websocket_url returns config api_url."""
        config = VolcTTSConfig(appid="test_appid", token="test_token", speed_ratio=1.0)
        model = VolcTTSModel(config)
        assert model.get_websocket_url() == config.api_url

class TestVolcTTSModelAuthHeaders:
    """Tests for authentication headers."""

    def test_get_auth_headers(self):
        """Test get_auth_headers returns correct headers."""
        config = VolcTTSConfig(
            appid="test_appid",
            token="test_token",
            speed_ratio=1.0,
            resource_id="test_resource",
        )
        model = VolcTTSModel(config)
        headers = model.get_auth_headers()
        assert "Authorization" in headers
        assert headers["Authorization"] == "Bearer; test_token"
        assert "X-Api-App-Id" in headers
        assert headers["X-Api-App-Id"] == "test_appid"
        assert "X-Api-Access-Key" in headers
        assert headers["X-Api-Access-Key"] == "test_token"
        assert "X-Api-Resource-Id" in headers
        assert headers["X-Api-Resource-Id"] == "test_resource"


class TestVolcTTSModelResponseParsing:
    """Tests for response parsing."""

    def _make_audio_response(self, message_type_specific_flags, sequence_number, audio_data=b"audio_chunk"):
        header = bytearray([
            0x10 | (message_type_specific_flags & 0x0f),
            0xb0 | 0x00,
            0x00,
            0x00,
        ])
        header[0] = (1 << 4) | 1
        header[1] = (0xb << 4) | message_type_specific_flags
        seq_bytes = sequence_number.to_bytes(4, "big", signed=True)
        header_size_bytes = len(seq_bytes) + len(audio_data) + 4
        header_size_prefix = header_size_bytes.to_bytes(4, "big")
        return bytes(header) + seq_bytes + header_size_prefix + audio_data

    def _make_response_bytes(self, byte0, byte1, payload_data):
        header = bytearray([byte0, byte1, 0x00, 0x00])
        return bytes(header) + payload_data

    def test_parse_response_frontend_type(self):
        """Test parsing frontend server response (message type 0xc)."""
        config = VolcTTSConfig(appid="test_appid", token="test_token", speed_ratio=1.0)
        model = VolcTTSModel(config)
        header = bytearray([0x11, 0xc0, 0x00, 0x00])
        response = bytes(header) + b"\x00" * 8
        done, chunk = model._parse_response(response)
        assert done is True
        assert chunk is None

    def test_parse_response_error_type(self):
        """Test parsing error message from server (message type 0xf)."""
        config = VolcTTSConfig(appid="test_appid", token="test_token", speed_ratio=1.0)
        model = VolcTTSModel(config)
        header = bytearray([0x11, 0xf0, 0x00, 0x00])
        code_bytes = (1001).to_bytes(4, "big", signed=False)
        error_msg = b"Test error message"
        payload = code_bytes + (len(error_msg)).to_bytes(4, "big") + error_msg
        response = bytes(header) + payload
        with pytest.raises(Exception, match="Volc TTS Error 1001"):
            model._parse_response(response)

    def test_parse_response_error_type_with_compression(self):
        """Test parsing error message with gzip compression."""
        config = VolcTTSConfig(appid="test_appid", token="test_token", speed_ratio=1.0)
        model = VolcTTSModel(config)
        header = bytearray([0x11, 0xf0, 0x01, 0x00])
        code_bytes = (2000).to_bytes(4, "big", signed=False)
        error_msg = b"Compressed error"
        compressed_msg = gzip.compress(error_msg)
        payload = code_bytes + (len(compressed_msg)).to_bytes(4, "big") + compressed_msg
        response = bytes(header) + payload
        with pytest.raises(Exception, match="Volc TTS Error 2000"):
            model._parse_response(response)

class TestVolcTTSModelGenerateSpeechNonStreaming:
    """Tests for non-streaming generate_speech."""

    @pytest.fixture
    def volc_config(self):
        return VolcTTSConfig(
            appid="test_appid",
            token="test_token",
            speed_ratio=1.0,
        )

    @pytest.fixture
    def volc_model(self, volc_config):
        return VolcTTSModel(volc_config)

    def _make_audio_response_bytes(self, sequences, audio_chunks):
        responses = []
        for i, (seq, audio) in enumerate(zip(sequences, audio_chunks)):
            header = bytearray([0x11, 0xb0, 0x00, 0x00])
            header[1] = (0xb << 4) | 0x2
            seq_bytes = seq.to_bytes(4, "big", signed=True)
            payload = seq_bytes + (len(audio)).to_bytes(4, "big") + audio
            responses.append(bytes(header) + payload)
        return responses

class TestVolcTTSModelGenerateSpeechStreaming:
    """Tests for streaming generate_speech."""

    @pytest.fixture
    def volc_config(self):
        return VolcTTSConfig(
            appid="test_appid",
            token="test_token",
            speed_ratio=1.0,
        )

    @pytest.fixture
    def volc_model(self, volc_config):
        return VolcTTSModel(volc_config)

    @pytest.mark.asyncio
    async def test_generate_speech_streaming_success(self, volc_model):
        """Test streaming generate_speech yields audio chunks."""
        header1 = bytearray([0x11, 0xb1, 0x00, 0x00])
        seq_bytes1 = (1).to_bytes(4, "big", signed=True)
        audio1 = b"stream_chunk_1"
        payload1 = seq_bytes1 + (len(audio1)).to_bytes(4, "big") + audio1
        resp1 = bytes(header1) + payload1

        header2 = bytearray([0x11, 0xb2, 0x00, 0x00])
        seq_bytes2 = (-1).to_bytes(4, "big", signed=True)
        audio2 = b"stream_chunk_2"
        payload2 = seq_bytes2 + (len(audio2)).to_bytes(4, "big") + audio2
        resp2 = bytes(header2) + payload2

        mock_ws = AsyncMock()
        mock_ws.send = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[resp1, resp2])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            generator = await volc_model.generate_speech("Hello world", stream=True)
            chunks = []
            async for chunk in generator:
                chunks.append(chunk)
            assert len(chunks) == 2
            assert chunks[0] == audio1
            assert chunks[1] == audio2

    @pytest.mark.asyncio
    async def test_generate_speech_streaming_error_response(self, volc_model):
        """Test streaming generate_speech handles error response."""
        header = bytearray([0x11, 0xf0, 0x00, 0x00])
        code_bytes = (3000).to_bytes(4, "big", signed=False)
        error_msg = b"Server error"
        payload = code_bytes + (len(error_msg)).to_bytes(4, "big") + error_msg
        response = bytes(header) + payload

        mock_ws = AsyncMock()
        mock_ws.send = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            generator = await volc_model.generate_speech("Hello", stream=True)
            with pytest.raises(Exception, match="Volc TTS Error 3000"):
                async for chunk in generator:
                    pass


class TestVolcTTSModelCheckConnectivity:
    """Tests for check_connectivity method."""

    @pytest.fixture
    def volc_config(self):
        return VolcTTSConfig(
            appid="test_appid",
            token="test_token",
            speed_ratio=1.0,
        )

    @pytest.fixture
    def volc_model(self, volc_config):
        return VolcTTSModel(volc_config, audio_file_path="/test/audio.mp3")

    @pytest.mark.asyncio
    async def test_check_connectivity_success(self, volc_model):
        """Test check_connectivity returns True on successful audio generation."""
        header = bytearray([0x11, 0xb2, 0x00, 0x00])
        seq_bytes = (-1).to_bytes(4, "big", signed=True)
        audio_data = b"valid_audio_data"
        payload = seq_bytes + (len(audio_data)).to_bytes(4, "big") + audio_data
        response = bytes(header) + payload

        mock_ws = AsyncMock()
        mock_ws.send = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await volc_model.check_connectivity()
            assert result is True

    @pytest.mark.asyncio
    async def test_check_connectivity_no_audio_file_path(self):
        """Test check_connectivity with no audio_file_path (uses generate_speech)."""
        config = VolcTTSConfig(appid="test_appid", token="test_token", speed_ratio=1.0)
        model = VolcTTSModel(config)
        header = bytearray([0x11, 0xb0, 0x00, 0x00])
        response = bytes(header) + b"\x00" * 8

        mock_ws = AsyncMock()
        mock_ws.send = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await model.check_connectivity()
            assert result is False


class TestVolcTTSModelBaseClassInheritance:
    """Tests for base class method inheritance."""

    def test_is_tts_result_successful_dict(self):
        """Test _is_tts_result_successful with dict input."""
        config = VolcTTSConfig(appid="test_appid", token="test_token", speed_ratio=1.0)
        model = VolcTTSModel(config)
        assert model._is_tts_result_successful({"audio": "data"}) is True
        assert model._is_tts_result_successful({"text": "result"}) is True
        assert model._is_tts_result_successful({"error": "fail"}) is False
        assert model._is_tts_result_successful({}) is False

    def test_is_tts_result_successful_invalid_types(self):
        """Test _is_tts_result_successful with invalid types."""
        config = VolcTTSConfig(appid="test_appid", token="test_token", speed_ratio=1.0)
        model = VolcTTSModel(config)
        assert model._is_tts_result_successful("string") is False
        assert model._is_tts_result_successful(None) is False
        assert model._is_tts_result_successful(123) is False
        assert model._is_tts_result_successful([]) is False

    def test_extract_tts_error_message(self):
        """Test _extract_tts_error_message method."""
        config = VolcTTSConfig(appid="test_appid", token="test_token", speed_ratio=1.0)
        model = VolcTTSModel(config)
        assert model._extract_tts_error_message({"error": "test_error"}) == "test_error"
        assert model._extract_tts_error_message({"message": "msg_error"}) == "msg_error"
        result = model._extract_tts_error_message({"code": 500})
        assert "Unknown error" in result


class TestVolcTTSModelEdgeCases:
    """Tests for edge cases and error conditions."""

    @pytest.fixture
    def volc_config(self):
        return VolcTTSConfig(
            appid="test_appid",
            token="test_token",
            speed_ratio=1.0,
        )

    @pytest.fixture
    def volc_model(self, volc_config):
        return VolcTTSModel(volc_config)

    @pytest.mark.asyncio
    async def test_generate_speech_non_streaming_with_error_response(self, volc_model):
        """Test non-streaming generate_speech handles error response."""
        header = bytearray([0x11, 0xf0, 0x00, 0x00])
        code_bytes = (4000).to_bytes(4, "big", signed=False)
        error_msg = b"Server error occurred"
        payload = code_bytes + (len(error_msg)).to_bytes(4, "big") + error_msg
        response = bytes(header) + payload

        mock_ws = AsyncMock()
        mock_ws.send = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            with pytest.raises(Exception, match="Volc TTS Error 4000"):
                await volc_model.generate_speech("Hello", stream=False)

    @pytest.mark.asyncio
    async def test_generate_speech_streaming_frontend_response_stops(self, volc_model):
        """Test streaming stops when frontend response (type 0xc) is received."""
        header = bytearray([0x11, 0xc0, 0x00, 0x00])
        response = bytes(header) + b"\x00" * 8

        mock_ws = AsyncMock()
        mock_ws.send = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            generator = await volc_model.generate_speech("Hello", stream=True)
            chunks = []
            async for chunk in generator:
                chunks.append(chunk)
            assert len(chunks) == 0

if __name__ == "__main__":
    pytest.main([__file__, "-v"])
