# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Unit tests for Ali STT model.

Tests the AliSTTModel and AliSTTConfig classes.
"""
import pytest
import asyncio
import base64
import json
import sys as _sys
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch
import wave

# Create a mock ConnectionClosed exception that matches the websockets library interface
class _MockConnectionClosed(Exception):
    """Mock for websockets.exceptions.ConnectionClosed."""
    def __init__(self, code, reason):
        self.code = code
        self.reason = reason
        super().__init__(reason)

# Create a mock websockets module
_mock_websockets = MagicMock()
_mock_websockets.connect = MagicMock()
_mock_websockets.exceptions = MagicMock()
_mock_websockets.exceptions.ConnectionClosed = _MockConnectionClosed
_mock_websockets.exceptions.ConnectionClosedError = _MockConnectionClosed
_mock_websockets.exceptions.WebSocketException = Exception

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
    mock_file.read = AsyncMock(return_value=b"mock_data")
    return _MockAsyncContextManager(mock_file)


_mock_aiofiles.open = _mock_aiofiles_open

_module_mocks = {
    "websockets": _mock_websockets,
    "aiofiles": _mock_aiofiles,
}

with patch.dict(_sys.modules, _module_mocks):
    from sdk.nexent.core.models.ali_stt_model import (
        AliSTTModel,
        AliSTTConfig,
        TranscriptionResult,
    )




class TestAliSTTModel:
    """Test AliSTTModel class."""

    @pytest.fixture
    def ali_config(self):
        """Create a test Ali STT configuration."""
        config = AliSTTConfig(api_key="test_key", language="zh")
        config.workspace_id = None
        return config

    @pytest.fixture
    def ali_model(self, ali_config):
        """Create a test Ali STT model instance."""
        return AliSTTModel(ali_config, "/path/to/test/audio.pcm")

    def test_init(self, ali_config):
        """Test AliSTTModel initialization."""
        model = AliSTTModel(ali_config, "/path/to/test.pcm")
        assert model.config == ali_config
        assert model.audio_file_path == "/path/to/test.pcm"
        assert isinstance(model._current_result, TranscriptionResult)

    def test_generate_event_id(self, ali_model):
        """Test generate_event_id returns valid UUID."""
        event_id = ali_model.generate_event_id()
        assert event_id.startswith("event_")
        assert len(event_id) == len("event_") + 16

    def test_construct_audio_append_event(self, ali_model):
        """Test construct_audio_append_event."""
        audio_data = b"test_audio_data"
        event = ali_model.construct_audio_append_event(audio_data)

        assert event["type"] == "input_audio_buffer.append"
        assert "event_id" in event
        assert "audio" in event
        decoded = base64.b64decode(event["audio"])
        assert decoded == audio_data

    def test_parse_response_session_created(self, ali_model):
        """Test parse_response with session.created event."""
        response = {"type": "session.created", "session": {"id": "sess_123"}}
        result = ali_model.parse_response(response)
        assert result["event"] == "session.created"
        assert result["session_id"] == "sess_123"

    def test_parse_response_session_updated(self, ali_model):
        """Test parse_response with session.updated event."""
        response = {"type": "session.updated", "session": {"id": "sess_456"}}
        result = ali_model.parse_response(response)
        assert result["event"] == "session.updated"
        assert result["session_id"] == "sess_456"

    def test_parse_response_session_finished(self, ali_model):
        """Test parse_response with session finished."""
        response = {"type": "session.finished", "transcript": "Final text"}
        result = ali_model.parse_response(response)
        assert result["finished"] is True
        assert result["transcript"] == "Final text"

    def test_parse_response_error(self, ali_model):
        """Test parse_response with error."""
        response = {"type": "error", "message": "Service error"}
        result = ali_model.parse_response(response)
        assert result["error"] == "Service error"

    def test_parse_response_string_input(self, ali_model):
        """Test parse_response with string input."""
        response_str = '{"type": "session.created", "session": {"id": "sess_789"}}'
        result = ali_model.parse_response(response_str)
        assert result["event"] == "session.created"
        assert result["session_id"] == "sess_789"

    def test_parse_response_invalid_json(self, ali_model):
        """Test parse_response with invalid JSON."""
        result = ali_model.parse_response("not valid json")
        assert result["event"] == "unknown"
        assert "raw" in result

    def test_parse_response_non_dict(self, ali_model):
        """Test parse_response with non-dict input."""
        result = ali_model.parse_response([1, 2, 3])
        assert result["event"] == "unknown"

    def test_slice_data(self, ali_model):
        """Test slice_data static method."""
        data = b'0123456789'
        chunk_size = 3

        chunks = list(AliSTTModel.slice_data(data, chunk_size))

        assert len(chunks) == 4
        assert chunks[0] == (b'012', False)
        assert chunks[1] == (b'345', False)
        assert chunks[2] == (b'678', False)
        assert chunks[3] == (b'9', True)

    @pytest.mark.asyncio
    async def test_process_audio_file_wav(self, ali_model):
        """Test process_audio_file with WAV format."""
        wav_data = b"fake_wav_data" * 100

        mock_file = AsyncMock()
        mock_file.read = AsyncMock(return_value=wav_data)
        mock_file.__aenter__ = AsyncMock(return_value=mock_file)
        mock_file.__aexit__ = AsyncMock(return_value=None)

        mock_wav_info = (1, 2, 16000, 1600, b'\x00\x00' * 1600)

        with patch.object(_mock_aiofiles, "open", return_value=mock_file), \
             patch.object(ali_model, 'read_wav_info', return_value=mock_wav_info), \
             patch.object(ali_model, 'process_audio_data', return_value={"text": "test"}) as mock_process:
            ali_model.config.format = "wav"
            result = await ali_model.process_audio_file("/test/file.wav")
            assert result is not None
            mock_process.assert_called_once()

    @pytest.mark.asyncio
    async def test_process_audio_file_pcm_raw(self, ali_model):
        """Test process_audio_file with raw PCM format."""
        pcm_data = b'\x00\x01' * 1600

        mock_file = AsyncMock()
        mock_file.read = AsyncMock(return_value=pcm_data)
        mock_file.__aenter__ = AsyncMock(return_value=mock_file)
        mock_file.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_aiofiles, "open", return_value=mock_file), \
             patch.object(ali_model, 'process_audio_data', return_value={"text": "test"}) as mock_process:
            ali_model.config.format = "pcm"
            result = await ali_model.process_audio_file("/test/file.pcm")
            assert result is not None

    @pytest.mark.asyncio
    async def test_process_audio_data_intermediate_transcription(self, ali_model):
        """Test process_audio_data with intermediate transcription text (not final)."""
        response1 = json.dumps({"type": "session.created", "session": {"id": "sess_123"}})
        response2 = json.dumps({"type": "conversation.item.input_audio_transcription.text", "text": "Partial"})
        response3 = json.dumps({"type": "conversation.item.input_audio_transcription.completed", "transcript": "Final"})
        response4 = json.dumps({"type": "session.finished", "transcript": "Final"})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response1, response2, response3, response4])
        mock_ws.send = AsyncMock()

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await ali_model.process_audio_data(b"audio_data" * 100, 1000)

        assert "text" in result

    @pytest.mark.asyncio
    async def test_process_audio_data_with_callback(self, ali_model):
        """Test process_audio_data with on_result callback."""
        response1 = json.dumps({"type": "session.created", "session": {"id": "sess_123"}})
        response2 = json.dumps({"type": "conversation.item.input_audio_transcription.completed", "transcript": "Transcribed"})
        response3 = json.dumps({"type": "session.finished", "transcript": "Transcribed"})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response1, response2, response3])
        mock_ws.send = AsyncMock()

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        callback_results = []
        async def on_result(text):
            callback_results.append(text)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await ali_model.process_audio_data(b"audio_data" * 100, 1000, on_result=on_result)

        assert "text" in result
        assert len(callback_results) > 0

    @pytest.mark.asyncio
    async def test_process_audio_file_unsupported_format(self, ali_model):
        """Test process_audio_file with unsupported format."""
        mock_file = AsyncMock()
        mock_file.read = AsyncMock(return_value=b"data")
        mock_file.__aenter__ = AsyncMock(return_value=mock_file)
        mock_file.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_aiofiles, "open", return_value=mock_file):
            ali_model.config.format = "unsupported"
            with pytest.raises(Exception, match="Unsupported format"):
                await ali_model.process_audio_file("/test/file.unsupported")

    @pytest.mark.asyncio
    async def test_process_audio_data_error_from_result(self, ali_model):
        """Test process_audio_data with error in result."""
        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[
            json.dumps({"type": "session.created", "session": {"id": "sess_123"}}),
            json.dumps({"type": "error", "message": "Service error"}),
        ])
        mock_ws.send = AsyncMock()

        mock_connect = MagicMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch("websockets.connect", return_value=mock_connect):
            result = await ali_model.process_audio_data(b"audio_data" * 100, 1000)

        assert "error" in result

    @pytest.mark.asyncio
    async def test_recognize_file(self, ali_model):
        """Test recognize_file method."""
        expected_result = {"text": "test transcription"}

        with patch.object(ali_model, 'process_audio_file', return_value=expected_result) as mock_process:
            result = await ali_model.recognize_file("/test/audio.pcm")
            assert result == expected_result
            mock_process.assert_called_once_with("/test/audio.pcm")

    @pytest.mark.asyncio
    async def test_check_connectivity_success(self, ali_model):
        """Test check_connectivity with successful connection."""
        success_result = {"text": "test"}

        with patch.object(ali_model, 'process_audio_file', return_value=success_result):
            result = await ali_model.check_connectivity()
            assert result is True

    @pytest.mark.asyncio
    async def test_check_connectivity_failure(self, ali_model):
        """Test check_connectivity with connection failure."""
        error_result = {"error": "Connection failed"}

        with patch.object(ali_model, 'process_audio_file', return_value=error_result):
            result = await ali_model.check_connectivity()
            assert result is False

    @pytest.mark.asyncio
    async def test_check_connectivity_exception(self, ali_model):
        """Test check_connectivity with exception."""
        with patch.object(ali_model, 'process_audio_file', side_effect=Exception("Network error")):
            result = await ali_model.check_connectivity()
            assert result is False

    def test_extract_stt_error_message_empty(self, ali_model):
        """Test _extract_stt_error_message with empty error."""
        msg = ali_model._extract_stt_error_message({})
        assert "Unknown error" in msg


class TestAliSTTModelAsync:
    """Test async methods in AliSTTModel."""

    @pytest.fixture
    def ali_config(self):
        """Create a test Ali STT configuration."""
        config = AliSTTConfig(api_key="test_key", language="zh")
        return config

    @pytest.fixture
    def ali_model(self, ali_config):
        """Create a test Ali STT model instance."""
        return AliSTTModel(ali_config, "/path/to/test/audio.pcm")

    @pytest.mark.asyncio
    async def test_handle_stt_event_error(self, ali_model):
        """Test _handle_stt_event with error event."""
        mock_ws = AsyncMock()
        transcription_texts = []
        result = await ali_model._handle_stt_event(
            {"event": "error", "error": "Test error"},
            mock_ws,
            transcription_texts
        )
        assert result is True
        mock_ws.send_json.assert_called_once_with({"error": "Test error"})

    @pytest.mark.asyncio
    async def test_handle_stt_event_speech_started(self, ali_model):
        """Test _handle_stt_event with speech_started event."""
        mock_ws = AsyncMock()
        transcription_texts = []
        result = await ali_model._handle_stt_event(
            {"event": "input_audio_buffer.speech_started"},
            mock_ws,
            transcription_texts
        )
        assert result is False
        mock_ws.send_json.assert_called_once_with({"vad": "started"})

    @pytest.mark.asyncio
    async def test_handle_stt_event_speech_stopped(self, ali_model):
        """Test _handle_stt_event with speech_stopped event."""
        mock_ws = AsyncMock()
        transcription_texts = []
        result = await ali_model._handle_stt_event(
            {"event": "input_audio_buffer.speech_stopped"},
            mock_ws,
            transcription_texts
        )
        assert result is False
        mock_ws.send_json.assert_called_once_with({"vad": "stopped"})

    @pytest.mark.asyncio
    async def test_handle_stt_event_transcription_text(self, ali_model):
        """Test _handle_stt_event with transcription text."""
        mock_ws = AsyncMock()
        transcription_texts = []
        result = await ali_model._handle_stt_event(
            {"event": "conversation.item.input_audio_transcription.text", "text": "Hello"},
            mock_ws,
            transcription_texts
        )
        assert result is False
        assert "Hello" in transcription_texts
        mock_ws.send_json.assert_called_once_with({"text": "Hello", "is_final": False})

    @pytest.mark.asyncio
    async def test_handle_stt_event_transcription_completed(self, ali_model):
        """Test _handle_stt_event with transcription completed."""
        mock_ws = AsyncMock()
        transcription_texts = []
        result = await ali_model._handle_stt_event(
            {"event": "conversation.item.input_audio_transcription.completed", "text": "World"},
            mock_ws,
            transcription_texts
        )
        assert result is False
        assert "World" in transcription_texts
        mock_ws.send_json.assert_called_once_with({"text": "World", "is_final": True})

    @pytest.mark.asyncio
    async def test_handle_stt_event_session_finished(self, ali_model):
        """Test _handle_stt_event with session finished."""
        mock_ws = AsyncMock()
        transcription_texts = ["First", "Second"]
        result = await ali_model._handle_stt_event(
            {"event": "session.finished", "transcript": "Combined text"},
            mock_ws,
            transcription_texts
        )
        assert result is True
        mock_ws.send_json.assert_called_once()

    @pytest.mark.asyncio
    async def test_handle_stt_event_unhandled(self, ali_model):
        """Test _handle_stt_event with unhandled event type."""
        mock_ws = AsyncMock()
        transcription_texts = []
        result = await ali_model._handle_stt_event(
            {"event": "unknown.event"},
            mock_ws,
            transcription_texts
        )
        assert result is False

    @pytest.mark.asyncio
    async def test_handle_stt_event_session_updated(self, ali_model):
        """Test _handle_stt_event with session.updated event."""
        mock_ws = AsyncMock()
        transcription_texts = []
        result = await ali_model._handle_stt_event(
            {"event": "session.updated"},
            mock_ws,
            transcription_texts
        )
        assert result is False

    @pytest.mark.asyncio
    async def test_handle_stt_event_speech_started_send_exception(self, ali_model):
        """Test _handle_stt_event with speech_started and send exception."""
        mock_ws = AsyncMock()
        mock_ws.send_json.side_effect = Exception("Connection error")
        transcription_texts = []
        result = await ali_model._handle_stt_event(
            {"event": "input_audio_buffer.speech_started"},
            mock_ws,
            transcription_texts
        )
        assert result is False

    @pytest.mark.asyncio
    async def test_handle_stt_event_speech_stopped_send_exception(self, ali_model):
        """Test _handle_stt_event with speech_stopped and send exception."""
        mock_ws = AsyncMock()
        mock_ws.send_json.side_effect = Exception("Connection error")
        transcription_texts = []
        result = await ali_model._handle_stt_event(
            {"event": "input_audio_buffer.speech_stopped"},
            mock_ws,
            transcription_texts
        )
        assert result is False

    @pytest.mark.asyncio
    async def test_handle_stt_event_transcription_completed_send_exception(self, ali_model):
        """Test _handle_stt_event with transcription completed and send exception."""
        mock_ws = AsyncMock()
        mock_ws.send_json.side_effect = Exception("Connection error")
        transcription_texts = []
        result = await ali_model._handle_stt_event(
            {"event": "conversation.item.input_audio_transcription.completed", "text": "Test"},
            mock_ws,
            transcription_texts
        )
        assert result is False

    @pytest.mark.asyncio
    async def test_handle_stt_event_session_finished_send_exception(self, ali_model):
        """Test _handle_stt_event with session finished and send exception."""
        mock_ws = AsyncMock()
        mock_ws.send_json.side_effect = Exception("Connection error")
        transcription_texts = []
        result = await ali_model._handle_stt_event(
            {"event": "session.finished", "transcript": "Final text"},
            mock_ws,
            transcription_texts
        )
        assert result is True


class TestAliSTTModelProcessAudioData:
    """Test process_audio_data method in AliSTTModel."""

    @pytest.fixture
    def ali_config(self):
        """Create a test Ali STT configuration."""
        config = AliSTTConfig(api_key="test_key", language="zh")
        return config

    @pytest.fixture
    def ali_model(self, ali_config):
        """Create a test Ali STT model instance."""
        return AliSTTModel(ali_config, "/path/to/test/audio.pcm")

    @pytest.mark.asyncio
    async def test_process_audio_data_error_response(self, ali_model):
        """Test process_audio_data with error response."""
        response1 = json.dumps({"type": "session.created", "session": {"id": "sess_123"}})
        response2 = json.dumps({"type": "error", "message": "Service error"})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response1, response2])
        mock_ws.send = AsyncMock()

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await ali_model.process_audio_data(b"audio_data" * 100, 1000)

        assert "error" in result

    @pytest.mark.asyncio
    async def test_process_audio_data_intermediate_transcription(self, ali_model):
        """Test process_audio_data with intermediate transcription results."""
        response1 = json.dumps({"type": "session.created", "session": {"id": "sess_123"}})
        response2 = json.dumps({"type": "conversation.item.input_audio_transcription.text", "text": "Partial"})
        response3 = json.dumps({"type": "conversation.item.input_audio_transcription.completed", "transcript": "Final"})
        response4 = json.dumps({"type": "session.finished", "transcript": "Final"})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response1, response2, response3, response4])
        mock_ws.send = AsyncMock()

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await ali_model.process_audio_data(b"audio_data" * 100, 1000)

        assert "text" in result

    @pytest.mark.asyncio
    async def test_process_audio_data_timeout(self, ali_model):
        """Test process_audio_data with timeout."""
        response1 = json.dumps({"type": "session.created", "session": {"id": "sess_123"}})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response1, asyncio.TimeoutError()])
        mock_ws.send = AsyncMock()

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await ali_model.process_audio_data(b"audio_data", 1000)

        assert "text" in result or "error" in result

    @pytest.mark.asyncio
    async def test_process_audio_data_empty_transcription(self, ali_model):
        """Test process_audio_data with empty transcription."""
        response1 = json.dumps({"type": "session.created", "session": {"id": "sess_123"}})
        response2 = json.dumps({"type": "session.finished", "transcript": ""})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response1, response2])
        mock_ws.send = AsyncMock()

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await ali_model.process_audio_data(b"audio_data", 1000)

        assert "text" in result

    @pytest.mark.asyncio
    async def test_process_audio_data_vad_disabled_commit(self, ali_model):
        """Test process_audio_data with VAD disabled triggers commit."""
        ali_model.config.enable_vad = False
        response1 = json.dumps({"type": "session.created", "session": {"id": "sess_123"}})
        response2 = json.dumps({"type": "session.finished", "transcript": "Test"})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response1, response2])
        mock_ws.send = AsyncMock()

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await ali_model.process_audio_data(b"audio_data" * 100, 1000)

        assert mock_ws.send.call_count >= 4


class TestAliSTTModelStreamingSession:
    """Test start_streaming_session method in AliSTTModel."""

    @pytest.fixture
    def ali_config(self):
        """Create a test Ali STT configuration."""
        config = AliSTTConfig(api_key="test_key", language="zh")
        return config

    @pytest.fixture
    def ali_model(self, ali_config):
        """Create a test Ali STT model instance."""
        return AliSTTModel(ali_config, "/path/to/test/audio.pcm")

    @pytest.mark.asyncio
    async def test_start_streaming_session_basic(self, ali_model):
        """Test start_streaming_session with basic communication."""
        mock_ws_client = AsyncMock()
        mock_ws_client.receive_bytes = AsyncMock(side_effect=[
            b"audio_data",
            asyncio.TimeoutError(),
        ])
        mock_ws_client.send_json = AsyncMock()

        mock_ws_server = AsyncMock()
        mock_ws_server.recv = AsyncMock(side_effect=[
            json.dumps({"type": "session.created", "session": {"id": "sess_123"}}),
            json.dumps({"type": "session.updated"}),
            json.dumps({"type": "input_audio_buffer.speech_started"}),
            json.dumps({"type": "input_audio_buffer.speech_stopped"}),
        ])
        mock_ws_server.send = AsyncMock()

        mock_connect = MagicMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws_server)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            await ali_model.start_streaming_session(mock_ws_client)

        session_update = json.loads(mock_ws_server.send.await_args_list[0].args[0])
        assert session_update["type"] == "session.update"
        assert session_update["session"]["turn_detection"]["silence_duration_ms"] == 4000

    @pytest.mark.asyncio
    async def test_start_streaming_session_with_transcription(self, ali_model):
        """Test start_streaming_session with transcription results."""
        mock_ws_client = AsyncMock()
        mock_ws_client.receive_bytes = AsyncMock(side_effect=[
            b"audio_data",
            asyncio.TimeoutError(),
        ])
        mock_ws_client.send_json = AsyncMock()

        mock_ws_server = AsyncMock()
        mock_ws_server.recv = AsyncMock(side_effect=[
            json.dumps({"type": "session.created", "session": {"id": "sess_123"}}),
            json.dumps({"type": "session.updated"}),
            json.dumps({"type": "input_audio_buffer.speech_started"}),
            json.dumps({"type": "conversation.item.input_audio_transcription.text", "text": "Hello"}),
            json.dumps({"type": "conversation.item.input_audio_transcription.completed", "text": "Hello world"}),
        ])
        mock_ws_server.send = AsyncMock()

        mock_connect = MagicMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws_server)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch("websockets.connect", return_value=mock_connect):
            await ali_model.start_streaming_session(mock_ws_client)

class TestAliSTTModelAdditionalCoverage:
    """Additional tests for full coverage."""

    @pytest.fixture
    def ali_config(self):
        """Create a test Ali STT configuration."""
        config = AliSTTConfig(api_key="test_key", language="zh")
        return config

    @pytest.fixture
    def ali_model(self, ali_config):
        """Create a test Ali STT model instance."""
        return AliSTTModel(ali_config, "/path/to/test/audio.pcm")

    def test_extract_stt_error_message_with_payload_error(self, ali_model):
        """Test _extract_stt_error_message with payload error."""
        result = {
            'code': 1001,
            'payload_msg': {'error': 'Payload error message'}
        }
        msg = ali_model._extract_stt_error_message(result)
        assert "STT service error code: 1001" in msg
        assert "Payload error message" in msg

    def test_extract_stt_error_message_invalid_type(self, ali_model):
        """Test _extract_stt_error_message with invalid type."""
        msg = ali_model._extract_stt_error_message("not a dict")
        assert "Invalid result type" in msg

    def test_is_stt_result_successful_with_payload_error(self, ali_model):
        """Test _is_stt_result_successful with payload error."""
        result = {
            'payload_msg': {'error': 'Test error'}
        }
        assert ali_model._is_stt_result_successful(result) is False

    def test_is_stt_result_successful_with_error_code(self, ali_model):
        """Test _is_stt_result_successful with error code."""
        result = {'code': 2000}
        assert ali_model._is_stt_result_successful(result) is False

    def test_is_stt_result_successful_non_dict(self, ali_model):
        """Test _is_stt_result_successful with non-dict."""
        assert ali_model._is_stt_result_successful("string") is False
        assert ali_model._is_stt_result_successful(None) is False

class TestAliSTTModelEdgeCases:
    """Edge case tests for complete coverage."""

    @pytest.fixture
    def ali_config(self):
        """Create a test Ali STT configuration."""
        return AliSTTConfig(api_key="test_key", language="zh")

    @pytest.fixture
    def ali_model(self, ali_config):
        """Create a test Ali STT model instance."""
        return AliSTTModel(ali_config, "/path/to/test/audio.pcm")

    def test_get_websocket_url_with_custom_ws_url_and_model(self, ali_model):
        """Test get_websocket_url with custom ws_url and model."""
        ali_model.config.ws_url = "wss://host/stt"
        ali_model.config.model = "custom-model"
        url = ali_model.get_websocket_url()
        assert url.startswith("wss://host")
        assert "custom-model" in url

    @pytest.mark.asyncio
    async def test_start_streaming_session_send_json_exception(self, ali_model):
        """Test start_streaming_session when send_json raises exception."""
        mock_ws_client = AsyncMock()
        mock_ws_client.send_json = AsyncMock(side_effect=Exception("Send failed"))
        mock_ws_client.receive_bytes = AsyncMock(side_effect=[
            b"audio_data",
            asyncio.TimeoutError(),
        ])

        mock_ws_server = AsyncMock()
        mock_ws_server.recv = AsyncMock(side_effect=[
            json.dumps({"type": "session.created", "session": {"id": "sess_123"}}),
            json.dumps({"type": "session.updated"}),
        ])
        mock_ws_server.send = AsyncMock()

        mock_connect = MagicMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws_server)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch("websockets.connect", return_value=mock_connect):
            await ali_model.start_streaming_session(mock_ws_client)

    @pytest.mark.asyncio
    async def test_handle_stt_event_session_finished_with_combined_text(self, ali_model):
        """Test _handle_stt_event session finished uses combined transcription."""
        mock_ws = AsyncMock()
        transcription_texts = ["First part", "Second part"]
        result = await ali_model._handle_stt_event(
            {"event": "session.finished", "transcript": ""},
            mock_ws,
            transcription_texts
        )
        assert result is True
        mock_ws.send_json.assert_called_once()
        call_args = mock_ws.send_json.call_args[0][0]
        assert "First part Second part" in call_args["text"]

    @pytest.mark.asyncio
    async def test_process_audio_file_pcm_with_wav_header(self, ali_model):
        """Test process_audio_file with PCM file that has WAV header."""
        buffer = BytesIO()
        with wave.open(buffer, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"\x00\x01" * 16000)
        wav_data = buffer.getvalue()

        mock_file = AsyncMock()
        mock_file.read = AsyncMock(return_value=wav_data)
        mock_file.__aenter__ = AsyncMock(return_value=mock_file)
        mock_file.__aexit__ = AsyncMock(return_value=None)

        response1 = json.dumps({"type": "session.created", "session": {"id": "sess_123"}})
        response2 = json.dumps({"type": "session.finished", "transcript": "Transcribed"})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response1, response2])
        mock_ws.send = AsyncMock()

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_aiofiles, "open", return_value=mock_file):
            with patch.object(_mock_websockets, "connect", return_value=mock_connect):
                ali_model.config.format = "pcm"
                result = await ali_model.process_audio_file("/test/file.pcm")
                assert "text" in result

    @pytest.mark.asyncio
    async def test_process_audio_file_pcm_raw(self, ali_model):
        """Test process_audio_file with raw PCM file (no WAV header)."""
        pcm_data = b"\x00\x01" * 16000

        mock_file = AsyncMock()
        mock_file.read = AsyncMock(return_value=pcm_data)
        mock_file.__aenter__ = AsyncMock(return_value=mock_file)
        mock_file.__aexit__ = AsyncMock(return_value=None)

        response1 = json.dumps({"type": "session.created", "session": {"id": "sess_123"}})
        response2 = json.dumps({"type": "session.finished", "transcript": "Transcribed"})

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response1, response2])
        mock_ws.send = AsyncMock()

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_aiofiles, "open", return_value=mock_file):
            with patch.object(_mock_websockets, "connect", return_value=mock_connect):
                ali_model.config.format = "pcm"
                result = await ali_model.process_audio_file("/test/file.pcm")
                assert "text" in result

    @pytest.mark.asyncio
    async def test_process_audio_data_with_intermediate_callback(self, ali_model):
        """Test process_audio_data with intermediate transcription callback."""
        response1 = json.dumps({"type": "session.created", "session": {"id": "sess_123"}})
        response2 = json.dumps({"type": "conversation.item.input_audio_transcription.text", "text": "Partial"})
        response3 = json.dumps({"type": "session.finished", "transcript": "Final"})

        callback_results = []
        async def on_result(text):
            callback_results.append(text)

        mock_ws = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response1, response2, response3])
        mock_ws.send = AsyncMock()

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await ali_model.process_audio_data(b"audio_data" * 100, 1000, on_result=on_result)
            assert "text" in result
            assert len(callback_results) > 0

    def test_parse_response_session_updated(self, ali_model):
        """Test parse_response with session.updated."""
        response = {
            "type": "session.updated",
            "session": {
                "id": "sess_xyz789",
                "status": "completed"
            }
        }
        result = ali_model.parse_response(response)
        assert result["event"] == "session.updated"
        assert result["session_id"] == "sess_xyz789"

    def test_parse_response_input_audio_buffer_speech_started(self, ali_model):
        """Test parse_response with input_audio_buffer.speech_started."""
        response = {"type": "input_audio_buffer.speech_started"}
        result = ali_model.parse_response(response)
        assert result["event"] == "input_audio_buffer.speech_started"
        assert result["vad"] == "started"

    def test_parse_response_input_audio_buffer_speech_stopped(self, ali_model):
        """Test parse_response with input_audio_buffer.speech_stopped."""
        response = {"type": "input_audio_buffer.speech_stopped"}
        result = ali_model.parse_response(response)
        assert result["event"] == "input_audio_buffer.speech_stopped"
        assert result["vad"] == "stopped"

    def test_parse_response_session_finished(self, ali_model):
        """Test parse_response with session.finished."""
        response = {
            "type": "session.finished",
            "transcript": "Final transcription text"
        }
        result = ali_model.parse_response(response)
        assert result["event"] == "session.finished"
        assert result["finished"] is True
        assert result["transcript"] == "Final transcription text"

    def test_parse_response_error(self, ali_model):
        """Test parse_response with error event."""
        response = {
            "type": "error",
            "message": "Invalid audio format"
        }
        result = ali_model.parse_response(response)
        assert result["event"] == "error"
        assert result["error"] == "Invalid audio format"

    def test_parse_response_unknown_event(self, ali_model):
        """Test parse_response with unknown event type."""
        response = {"type": "unknown.custom.event", "data": "test"}
        result = ali_model.parse_response(response)
        assert result["event"] == "unknown.custom.event"
        assert "raw" not in result

    @pytest.mark.asyncio
    async def test_handle_stt_event_error_send_exception(self, ali_model):
        """Test _handle_stt_event error event when send fails."""
        mock_ws = AsyncMock()
        mock_ws.send_json = AsyncMock(side_effect=Exception("Connection lost"))

        result = await ali_model._handle_stt_event(
            {"event": "error", "error": "Test error"},
            mock_ws,
            []
        )
        assert result is True

    @pytest.mark.asyncio
    async def test_handle_stt_event_speech_started_send_exception(self, ali_model):
        """Test _handle_stt_event speech_started when send fails."""
        mock_ws = AsyncMock()
        mock_ws.send_json = AsyncMock(side_effect=Exception("Connection lost"))

        result = await ali_model._handle_stt_event(
            {"event": "input_audio_buffer.speech_started"},
            mock_ws,
            []
        )
        assert result is False

    @pytest.mark.asyncio
    async def test_handle_stt_event_speech_stopped_send_exception(self, ali_model):
        """Test _handle_stt_event speech_stopped when send fails."""
        mock_ws = AsyncMock()
        mock_ws.send_json = AsyncMock(side_effect=Exception("Connection lost"))

        result = await ali_model._handle_stt_event(
            {"event": "input_audio_buffer.speech_stopped"},
            mock_ws,
            []
        )
        assert result is False

    @pytest.mark.asyncio
    async def test_handle_stt_event_transcription_text_empty(self, ali_model):
        """Test _handle_stt_event with empty transcription text - sends empty result."""
        mock_ws = AsyncMock()
        mock_ws.send_json = AsyncMock()

        result = await ali_model._handle_stt_event(
            {"event": "conversation.item.input_audio_transcription.text", "text": ""},
            mock_ws,
            []
        )
        assert result is False
        mock_ws.send_json.assert_called_once()
        call_args = mock_ws.send_json.call_args[0][0]
        assert call_args["text"] == ""
        assert call_args["is_final"] is False

if __name__ == "__main__":
    pytest.main([__file__, "-v"])
