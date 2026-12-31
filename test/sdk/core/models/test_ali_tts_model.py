# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Unit tests for Ali TTS model.

Tests the AliTTSModel and AliTTSConfig classes.
"""
import pytest
import asyncio
import base64
import json
import os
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


class _MockConnectionClosedError(Exception):
    def __init__(self, code, reason):
        self.code = code
        self.reason = reason
        super().__init__(reason)


_mock_websockets.exceptions.ConnectionClosedError = _MockConnectionClosedError
_mock_websockets.exceptions.WebSocketException = Exception
_mock_websockets.exceptions.ConnectionClosed = _MockConnectionClosedError

_mock_aiofiles = MagicMock()


class _MockAsyncContextManager:
    def __init__(self, mock_file):
        self.mock_file = mock_file

    async def __aenter__(self):
        return self.mock_file

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return None


def _mock_aiofiles_open(*args, **kwargs):
    mock_file = AsyncMock()
    mock_file.read = AsyncMock(return_value=b"mock_audio_data")
    return _MockAsyncContextManager(mock_file)


_mock_aiofiles.open = _mock_aiofiles_open

_module_mocks = {
    "websockets": _mock_websockets,
    "aiofiles": _mock_aiofiles,
}

with patch.dict(_sys.modules, _module_mocks):
    from sdk.nexent.core.models.ali_tts_model import (
        AliTTSModel,
        AliTTSConfig,
        AliTTSError,
        DEFAULT_WS_OPEN_TIMEOUT,
        DEFAULT_WS_CLOSE_TIMEOUT,
        COSYVOICE_API_URL,
        QWEN_REALTIME_API_URL,
    )
    _ali_tts_module = _sys.modules[AliTTSModel.__module__]

_ali_tts_module.websockets = _mock_websockets


# ============================================================================
# AliTTSConfig Tests
# ============================================================================


# ============================================================================
# AliTTSModel Constants Tests
# ============================================================================

class TestAliTTSModelConstants:
    """Tests for AliTTSModel module constants."""

    def test_default_ws_open_timeout(self):
        """Test DEFAULT_WS_OPEN_TIMEOUT constant."""
        assert DEFAULT_WS_OPEN_TIMEOUT == 60

    def test_default_ws_close_timeout(self):
        """Test DEFAULT_WS_CLOSE_TIMEOUT constant."""
        assert DEFAULT_WS_CLOSE_TIMEOUT == 10

    def test_cosyvoice_api_url(self):
        """Test COSYVOICE_API_URL constant."""
        assert COSYVOICE_API_URL == "wss://dashscope.aliyuncs.com/api-ws/v1/inference"

    def test_qwen_realtime_api_url(self):
        """Test QWEN_REALTIME_API_URL constant."""
        assert QWEN_REALTIME_API_URL == "wss://dashscope.aliyuncs.com/api-ws/v1/realtime"

# ============================================================================
# AliTTSModel Constructor Tests
# ============================================================================


# ============================================================================
# AliTTSModel URL and Auth Tests
# ============================================================================

class TestAliTTSModelUrlAndAuth:
    """Tests for get_websocket_url and get_auth_headers methods."""

    def test_get_websocket_url_with_explicit_ws_url_with_question_mark(self):
        """Test get_websocket_url uses & when query already in explicit URL."""
        config = AliTTSConfig(api_key="key", ws_url="wss://example.com/realtime?existing=param")
        model = AliTTSModel(config)
        url = model.get_websocket_url()
        assert "&model=" in url

# ============================================================================
# AliTTSModel CosyVoice Request Construction Tests
# ============================================================================

class TestAliTTSModelCosyVoiceRequestConstruction:
    """Tests for CosyVoice request construction methods."""

    def test_cosyvoice_generate_task_id(self):
        """Test _cosyvoice_generate_task_id generates valid UUID."""
        config = AliTTSConfig(api_key="key")
        model = AliTTSModel(config)
        task_id = model._cosyvoice_generate_task_id()
        assert isinstance(task_id, str)
        assert len(task_id) == 32

# ============================================================================
# AliTTSModel CosyVoice Event Parsing Tests
# ============================================================================

class TestAliTTSModelCosyVoiceEventParsing:
    """Tests for _cosyvoice_parse_event method."""

    def test_parse_invalid_json(self):
        """Test parsing invalid JSON returns unknown type."""
        config = AliTTSConfig(api_key="key")
        model = AliTTSModel(config)
        result = model._cosyvoice_parse_event("not valid json {{{")
        assert result["type"] == "unknown"

# ============================================================================
# AliTTSModel Qwen Request Construction Tests
# ============================================================================

class TestAliTTSModelQwenRequestConstruction:
    """Tests for Qwen Realtime API request construction methods."""

    def test_qwen_generate_event_id(self):
        """Test _qwen_generate_event_id generates valid event ID."""
        config = AliTTSConfig(api_key="key")
        model = AliTTSModel(config)
        event_id = model._qwen_generate_event_id()
        assert isinstance(event_id, str)
        assert event_id.startswith("event_")
        assert len(event_id) == 22  # "event_" + 16 hex chars

    def test_qwen_construct_session_update(self):
        """Test _qwen_construct_session_update structure."""
        config = AliTTSConfig(
            api_key="key",
            voice="Cherry",
            format="mp3",
            sample_rate=24000,
            speech_rate=1.5,
            volume=80.0,
        )
        model = AliTTSModel(config)
        request = model._qwen_construct_session_update()

        assert request["type"] == "session.update"
        assert "event_id" in request
        assert request["session"]["voice"] == "Cherry"
        assert request["session"]["mode"] == "server_commit"
        assert request["session"]["language_type"] == "Auto"
        assert request["session"]["response_format"] == "mp3"
        assert request["session"]["sample_rate"] == 24000
        assert request["session"]["speech_rate"] == 1.5
        assert request["session"]["volume"] == 80

# ============================================================================
# AliTTSModel Qwen Event Parsing Tests
# ============================================================================

class TestAliTTSModelQwenEventParsing:
    """Tests for Qwen event parsing methods."""

    def test_qwen_parse_event_invalid_json(self):
        """Test parsing invalid JSON returns unknown type."""
        config = AliTTSConfig(api_key="key")
        model = AliTTSModel(config)
        result = model._qwen_parse_event("not json {{{")
        assert result["type"] == "unknown"

    def test_qwen_handle_audio_delta(self):
        """Test _qwen_handle_audio_delta decodes base64 audio."""
        config = AliTTSConfig(api_key="key")
        model = AliTTSModel(config)
        audio_data = base64.b64encode(b"test_audio_chunk").decode()
        event = {"raw": {"delta": audio_data}}
        buffer = bytearray()
        result = model._qwen_handle_audio_delta(event, buffer, yield_chunks=True)
        assert result == b"test_audio_chunk"
        assert buffer == bytearray(b"test_audio_chunk")

    def test_qwen_handle_audio_delta_empty_delta(self):
        """Test _qwen_handle_audio_delta with empty delta."""
        config = AliTTSConfig(api_key="key")
        model = AliTTSModel(config)
        event = {"raw": {"delta": ""}}
        buffer = bytearray()
        result = model._qwen_handle_audio_delta(event, buffer, yield_chunks=True)
        assert result is None

# ============================================================================
# AliTTSModel Generate Speech Tests
# ============================================================================


# ============================================================================
# AliTTSModel CosyVoice Async Generation Tests
# ============================================================================

class TestAliTTSModelCosyVoiceAsyncGeneration:
    """Tests for CosyVoice async generation methods."""

    @pytest.mark.asyncio
    async def test_cosyvoice_non_streaming_timeout(self):
        """Test CosyVoice non-streaming with timeout after task starts.

        When a timeout occurs during audio receiving, the loop breaks and
        returns whatever audio has been accumulated (empty in this case).
        """
        config = AliTTSConfig(api_key="key", model="cosyvoice-v2")
        model = AliTTSModel(config)

        task_started_msg = json.dumps({"header": {"event": "task-started", "task_id": "task_1"}})

        call_count = [0]

        async def recv_with_timeout():
            call_count[0] += 1
            if call_count[0] == 1:
                return task_started_msg
            else:
                raise asyncio.TimeoutError

        mock_ws = AsyncMock()
        mock_ws.recv = recv_with_timeout

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await model._generate_cosyvoice_non_streaming("Hello", "wss://test", {"Authorization": "Bearer key"})
            assert result == b""

    @pytest.mark.asyncio
    async def test_cosyvoice_streaming_success(self):
        """Test CosyVoice streaming generation success.

        Bytes chunks are yielded as audio data. JSON messages don't get yielded.
        Audio chunks should come before task-finished for proper streaming.
        """
        config = AliTTSConfig(api_key="key", model="cosyvoice-v2")
        model = AliTTSModel(config)

        audio_chunks = [b"chunk1", b"chunk2", b"chunk3"]
        task_started_msg = json.dumps({"header": {"event": "task-started", "task_id": "task_1"}})
        task_finished_msg = json.dumps({"header": {"event": "task-finished", "task_id": "task_1"}})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[
            task_started_msg,
            audio_chunks[0],
            audio_chunks[1],
            audio_chunks[2],
            task_finished_msg,
        ])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            chunks = []
            async for chunk in model._generate_cosyvoice_streaming("Hello", "wss://test", {"Authorization": "Bearer key"}):
                chunks.append(chunk)
            assert chunks == audio_chunks


# ============================================================================
# AliTTSModel Qwen Realtime Async Generation Tests
# ============================================================================

class TestAliTTSModelQwenRealtimeAsyncGeneration:
    """Tests for Qwen Realtime API async generation methods."""

    @pytest.mark.asyncio
    async def test_qwen_non_streaming_session_error(self):
        """Test Qwen Realtime non-streaming with session error."""
        config = AliTTSConfig(api_key="key", model="qwen-tts")
        model = AliTTSModel(config)

        error_msg = json.dumps({"type": "error", "error": {"message": "Session error"}})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[error_msg])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            with pytest.raises(AliTTSError, match="Session error"):
                await model._generate_qwen_realtime_non_streaming("Hello", "wss://test", {"Authorization": "Bearer key"})

    @pytest.mark.asyncio
    async def test_qwen_non_streaming_connection_error(self):
        """Test Qwen Realtime non-streaming with connection error."""
        config = AliTTSConfig(api_key="key", model="qwen-tts")
        model = AliTTSModel(config)

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(side_effect=Exception("Connection failed"))
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            with pytest.raises(Exception, match="Connection failed"):
                await model._generate_qwen_realtime_non_streaming("Hello", "wss://test", {"Authorization": "Bearer key"})

    @pytest.mark.asyncio
    async def test_qwen_non_streaming_empty_audio(self):
        """Test Qwen Realtime non-streaming with no audio data."""
        config = AliTTSConfig(api_key="key", model="qwen-tts")
        model = AliTTSModel(config)

        session_created_msg = json.dumps({"type": "session.created"})
        response_created_msg = json.dumps({"type": "response.created"})
        audio_done_msg = json.dumps({"type": "response.audio.done"})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[
            session_created_msg,
            response_created_msg,
            audio_done_msg,
        ])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await model._generate_qwen_realtime_non_streaming("Hello", "wss://test", {"Authorization": "Bearer key"})
            assert result == b""

    @pytest.mark.asyncio
    async def test_qwen_streaming_success(self):
        """Test Qwen Realtime streaming generation success."""
        config = AliTTSConfig(api_key="key", model="qwen-tts")
        model = AliTTSModel(config)

        audio1 = base64.b64encode(b"stream1").decode()
        audio2 = base64.b64encode(b"stream2").decode()
        session_created_msg = json.dumps({"type": "session.created"})
        response_created_msg = json.dumps({"type": "response.created"})
        audio_delta1 = json.dumps({"type": "response.audio.delta", "delta": audio1})
        audio_delta2 = json.dumps({"type": "response.audio.delta", "delta": audio2})
        audio_done_msg = json.dumps({"type": "response.audio.done"})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[
            session_created_msg,
            response_created_msg,
            audio_delta1,
            audio_delta2,
            audio_done_msg,
        ])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            chunks = []
            async for chunk in model._generate_qwen_realtime_streaming("Hello", "wss://test", {"Authorization": "Bearer key"}):
                chunks.append(chunk)
            assert chunks == [b"stream1", b"stream2"]

    @pytest.mark.asyncio
    async def test_qwen_streaming_error_event(self):
        """Test Qwen Realtime streaming with error event."""
        config = AliTTSConfig(api_key="key", model="qwen-tts")
        model = AliTTSModel(config)

        session_created_msg = json.dumps({"type": "session.created"})
        error_msg = json.dumps({"type": "error", "error": {"message": "Streaming error"}})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[session_created_msg, error_msg])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            with pytest.raises(AliTTSError, match="Streaming error"):
                async for _ in model._generate_qwen_realtime_streaming("Hello", "wss://test", {"Authorization": "Bearer key"}):
                    pass

    @pytest.mark.asyncio
    async def test_qwen_streaming_session_finished_before_response(self):
        """Test Qwen Realtime streaming with session.finished before response.created.

        When session.finished comes before response.created, no audio chunks are yielded.
        The async generator will raise StopAsyncIteration when exhausted.
        """
        config = AliTTSConfig(api_key="key", model="qwen-tts")
        model = AliTTSModel(config)

        session_created_msg = json.dumps({"type": "session.created"})
        session_finished_msg = json.dumps({"type": "session.finished"})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[session_created_msg, session_finished_msg])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            chunks = []
            with pytest.raises(RuntimeError, match="async generator"):
                async for chunk in model._generate_qwen_realtime_streaming("Hello", "wss://test", {"Authorization": "Bearer key"}):
                    chunks.append(chunk)

    @pytest.mark.asyncio
    async def test_qwen_receive_audio_handles_binary_messages(self):
        """Test _qwen_receive_audio passes through binary messages."""
        config = AliTTSConfig(api_key="key", model="qwen-tts")
        model = AliTTSModel(config)

        audio_done_msg = json.dumps({"type": "response.audio.done"})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[
            b"binary_audio_data",
            audio_done_msg,
        ])

        chunks = []
        async for chunk in model._qwen_receive_audio(mock_ws, yield_chunks=True):
            chunks.append(chunk)
        assert chunks == [b"binary_audio_data"]


# ============================================================================
# AliTTSModel Base Class Tests
# ============================================================================

class TestAliTTSModelBaseClass:
    """Tests for base class methods in AliTTSModel."""

    def test_is_tts_result_successful_with_dict(self):
        """Test _is_tts_result_successful with dict."""
        config = AliTTSConfig(api_key="key")
        model = AliTTSModel(config)
        assert model._is_tts_result_successful({"audio": "data"}) is True
        assert model._is_tts_result_successful({"text": "result"}) is True
        assert model._is_tts_result_successful({"error": "error"}) is False

    def test_is_tts_result_successful_invalid_types(self):
        """Test _is_tts_result_successful with invalid types."""
        config = AliTTSConfig(api_key="key")
        model = AliTTSModel(config)
        assert model._is_tts_result_successful(None) is False
        assert model._is_tts_result_successful("string") is False
        assert model._is_tts_result_successful(123) is False

    def test_extract_tts_error_message(self):
        """Test _extract_tts_error_message."""
        config = AliTTSConfig(api_key="key")
        model = AliTTSModel(config)
        assert model._extract_tts_error_message({"error": "test error"}) == "test error"
        assert model._extract_tts_error_message({"message": "msg error"}) == "msg error"
        assert "Unknown error" in model._extract_tts_error_message({"data": "value"})


# ============================================================================
# AliTTSModel Connectivity Tests
# ============================================================================

class TestAliTTSModelConnectivity:
    """Tests for check_connectivity method."""

    @pytest.mark.asyncio
    async def test_check_connectivity_returns_false_when_no_audio_path(self):
        """Test check_connectivity returns False when no audio_file_path and no speech generated."""
        config = AliTTSConfig(api_key="key", model="cosyvoice-v2")
        model = AliTTSModel(config)
        model.audio_file_path = None

        task_started_msg = json.dumps({"header": {"event": "task-started", "task_id": "task_1"}})
        task_finished_msg = json.dumps({"header": {"event": "task-finished", "task_id": "task_1"}})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[task_started_msg, task_finished_msg, b""])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await model.check_connectivity()
            assert result is False

    @pytest.mark.asyncio
    async def test_check_connectivity_returns_true_with_audio(self):
        """Test check_connectivity returns True when audio is generated."""
        config = AliTTSConfig(api_key="key", model="cosyvoice-v2")
        model = AliTTSModel(config)

        task_started_msg = json.dumps({"header": {"event": "task-started", "task_id": "task_1"}})
        task_finished_msg = json.dumps({"header": {"event": "task-finished", "task_id": "task_1"}})
        audio_data = b"some_audio_data"

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[
            task_started_msg,
            audio_data,
            task_finished_msg,
        ])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await model.check_connectivity()
            assert result is True

    @pytest.mark.asyncio
    async def test_check_connectivity_returns_false_on_ali_tts_error(self):
        """Test check_connectivity returns False on AliTTSError."""
        config = AliTTSConfig(api_key="key", model="cosyvoice-v2")
        model = AliTTSModel(config)

        task_started_msg = json.dumps({"header": {"event": "task-started", "task_id": "task_1"}})
        task_failed_msg = json.dumps({
            "header": {"event": "task-failed", "task_id": "task_1", "error_message": "Task failed"}
        })

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[task_started_msg, task_failed_msg])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await model.check_connectivity()
            assert result is False

    @pytest.mark.asyncio
    async def test_check_connectivity_returns_false_on_generic_exception(self):
        """Test check_connectivity returns False on generic exception."""
        config = AliTTSConfig(api_key="key", model="cosyvoice-v2")
        model = AliTTSModel(config)

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(side_effect=RuntimeError("Unexpected error"))
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await model.check_connectivity()
            assert result is False

    @pytest.mark.asyncio
    async def test_check_connectivity_qwen_realtime(self):
        """Test check_connectivity with Qwen Realtime API."""
        config = AliTTSConfig(api_key="key", model="qwen-tts")
        model = AliTTSModel(config)

        audio_data = base64.b64encode(b"qwen_connectivity_audio").decode()
        session_created_msg = json.dumps({"type": "session.created"})
        response_created_msg = json.dumps({"type": "response.created"})
        audio_delta_msg = json.dumps({"type": "response.audio.delta", "delta": audio_data})
        audio_done_msg = json.dumps({"type": "response.audio.done"})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[
            session_created_msg,
            response_created_msg,
            audio_delta_msg,
            audio_done_msg,
        ])

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await model.check_connectivity()
            assert result is True


# ============================================================================
# AliTTSModel Async Helper Methods Tests
# ============================================================================

class TestAliTTSModelAsyncHelpers:
    """Tests for async helper methods."""

    @pytest.mark.asyncio
    async def test_cosyvoice_wait_for_task_started_raises_on_failure(self):
        """Test _cosyvoice_wait_for_task_started raises AliTTSError on task-failed."""
        config = AliTTSConfig(api_key="key")
        model = AliTTSModel(config)

        task_failed_msg = json.dumps({
            "header": {"event": "task-failed", "task_id": "task_1", "error_message": "Service unavailable"}
        })

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[task_failed_msg])

        with pytest.raises(AliTTSError, match="Service unavailable"):
            await model._cosyvoice_wait_for_task_started(mock_ws)

    @pytest.mark.asyncio
    async def test_cosyvoice_wait_for_task_started_skips_binary(self):
        """Test _cosyvoice_wait_for_task_started skips binary messages."""
        config = AliTTSConfig(api_key="key")
        model = AliTTSModel(config)

        task_started_msg = json.dumps({"header": {"event": "task-started", "task_id": "task_1"}})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[
            b"binary_data",
            task_started_msg,
        ])

        result = await model._cosyvoice_wait_for_task_started(mock_ws)
        assert result is True

    @pytest.mark.asyncio
    async def test_qwen_wait_for_session_created_skips_binary(self):
        """Test _qwen_wait_for_session_created skips binary messages."""
        config = AliTTSConfig(api_key="key")
        model = AliTTSModel(config)

        session_created_msg = json.dumps({"type": "session.created"})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[
            b"binary_data",
            b"more_binary",
            session_created_msg,
        ])

        result = await model._qwen_wait_for_session_created(mock_ws)
        assert result is True

if __name__ == "__main__":
    pytest.main([__file__, "-v"])
