# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Unit tests for Volcano STT model.

Tests the VolcSTTModel and VolcSTTConfig classes.
"""
import pytest
import asyncio
import gzip
import json
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, call as mock_call, patch

import sys as _sys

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
    from sdk.nexent.core.models.volc_stt_model import (
        VolcSTTModel,
        VolcSTTConfig,
        PROTOCOL_VERSION,
        DEFAULT_HEADER_SIZE,
        CLIENT_FULL_REQUEST,
        CLIENT_AUDIO_ONLY_REQUEST,
        SERVER_FULL_RESPONSE,
        SERVER_ACK,
        SERVER_ERROR_RESPONSE,
        NO_SEQUENCE,
        POS_SEQUENCE,
        NEG_SEQUENCE,
        NEG_WITH_SEQUENCE,
        NEG_SEQUENCE_1,
        JSON,
        GZIP,
        NO_COMPRESSION,
        wave,
        websockets,
        aiofiles,
    )



class TestVolcSTTModelProtocolConstants:
    """Tests for protocol constants."""

    def test_protocol_version(self):
        """Test protocol version constant."""
        assert PROTOCOL_VERSION == 0b0001

    def test_default_header_size(self):
        """Test default header size constant."""
        assert DEFAULT_HEADER_SIZE == 0b0001

    def test_client_message_types(self):
        """Test client message type constants."""
        assert CLIENT_FULL_REQUEST == 0b0001
        assert CLIENT_AUDIO_ONLY_REQUEST == 0b0010

    def test_server_message_types(self):
        """Test server message type constants."""
        assert SERVER_FULL_RESPONSE == 0b1001
        assert SERVER_ACK == 0b1011
        assert SERVER_ERROR_RESPONSE == 0b1111

    def test_message_type_specific_flags(self):
        """Test message type specific flag constants."""
        assert NO_SEQUENCE == 0b0000
        assert POS_SEQUENCE == 0b0001
        assert NEG_SEQUENCE == 0b0010
        assert NEG_WITH_SEQUENCE == 0b0011

    def test_message_serialization(self):
        """Test message serialization constants."""
        assert JSON == 0b0001

    def test_message_compression(self):
        """Test message compression constants."""
        assert GZIP == 0b0001
        assert NO_COMPRESSION == 0b0000

    def test_neg_sequence_1_constant(self):
        """Test NEG_SEQUENCE_1 is same as NEG_WITH_SEQUENCE."""
        assert NEG_SEQUENCE_1 == 0b0011
        assert NEG_SEQUENCE_1 == NEG_WITH_SEQUENCE


class TestVolcSTTModelHeaderGeneration:
    """Tests for header generation methods."""

    def test_generate_header_with_compression(self):
        """Test header generation with compression enabled."""
        config = VolcSTTConfig(appid="test", access_token="test", compression=True)
        model = VolcSTTModel(config)
        header = model.generate_header()
        compression_type = header[2] & 0x0f
        assert compression_type == GZIP


class TestVolcSTTModelResponseParsing:
    """Tests for response parsing."""

    def test_parse_response_server_ack(self):
        """Test parsing SERVER_ACK response."""
        config = VolcSTTConfig(appid="test", access_token="test")
        model = VolcSTTModel(config)
        header = bytearray([0x11, 0xB0, 0x00, 0x00])
        seq_bytes = (1).to_bytes(4, "big", signed=True)
        payload_size_bytes = (8).to_bytes(4, "big", signed=False)
        extra_data = b"\x00" * 8
        response = bytes(header) + seq_bytes + payload_size_bytes + extra_data
        result = model.parse_response(response)
        assert result["seq"] == 1

    def test_parse_response_server_full_response_with_sequence(self):
        """Test parsing SERVER_FULL_RESPONSE with sequence flag."""
        config = VolcSTTConfig(appid="test", access_token="test")
        model = VolcSTTModel(config)
        header = bytearray([0x11, 0x91, 0x11, 0x00])
        seq_bytes = (1).to_bytes(4, "big", signed=True)
        payload_size_bytes = (len(b'{"result":{"text":"hello"}}')).to_bytes(4, "big", signed=False)
        payload = gzip.compress(b'{"result":{"text":"hello"}}')
        response = bytes(header) + seq_bytes + payload_size_bytes + payload
        result = model.parse_response(response)
        assert result["payload_sequence"] == 1
        assert "is_last_package" in result

    def test_parse_response_server_error(self):
        """Test parsing SERVER_ERROR_RESPONSE."""
        config = VolcSTTConfig(appid="test", access_token="test")
        model = VolcSTTModel(config)
        header = bytearray([0x11, 0xF0, 0x00, 0x00])
        code_bytes = (1001).to_bytes(4, "big", signed=False)
        payload_size_bytes = (8).to_bytes(4, "big", signed=False)
        extra_data = b"\x00" * 8
        response = bytes(header) + code_bytes + payload_size_bytes + extra_data
        result = model.parse_response(response)
        assert result["code"] == 1001

    def test_parse_response_unknown_message_type(self):
        """Test parsing response with unknown message type."""
        config = VolcSTTConfig(appid="test", access_token="test")
        model = VolcSTTModel(config)
        header = bytearray([0x11, 0x00, 0x10, 0x00])
        response = bytes(header)
        result = model.parse_response(response)
        assert result["is_last_package"] is False

class TestVolcSTTModelWavProcessing:
    """Tests for WAV file processing."""

    def test_slice_data(self):
        """Test data slicing."""
        config = VolcSTTConfig(appid="test", access_token="test")
        model = VolcSTTModel(config)
        data = b"0123456789"
        chunks = list(model.slice_data(data, 3))
        assert len(chunks) == 4
        assert chunks[0] == (b"012", False)
        assert chunks[1] == (b"345", False)
        assert chunks[2] == (b"678", False)
        assert chunks[3] == (b"9", True)


class TestVolcSTTModelConstructRequest:
    """Tests for request construction."""

    def test_construct_request(self):
        """Test constructing request parameters."""
        config = VolcSTTConfig(appid="test_appid", access_token="test_token", uid="test_user")
        model = VolcSTTModel(config)
        req = model.construct_request("test_reqid")
        assert "user" in req
        assert req["user"]["uid"] == "test_user"
        assert "audio" in req
        assert req["audio"]["format"] == "pcm"
        assert "request" in req
        assert req["request"]["model_name"] == "bigmodel"

class TestVolcSTTModelAuthHeaders:
    """Tests for authentication headers."""

    def test_get_auth_headers_without_token(self):
        """Test getting auth headers without access token."""
        config = VolcSTTConfig(appid="test_appid", access_token="")
        model = VolcSTTModel(config)
        headers = model.get_auth_headers()
        assert "X-Api-Access-Key" not in headers

    def test_get_auth_headers_without_appid(self):
        """Test getting auth headers without appid."""
        config = VolcSTTConfig(appid="", access_token="test_token")
        model = VolcSTTModel(config)
        headers = model.get_auth_headers()
        assert "X-Api-App-Key" not in headers

    def test_get_websocket_url(self):
        """Test getting WebSocket URL."""
        config = VolcSTTConfig(appid="test", access_token="test", ws_url="wss://custom.url")
        model = VolcSTTModel(config)
        assert model.get_websocket_url() == "wss://custom.url"

class TestVolcSTTModelIntegration:
    """Integration tests for VolcSTTModel async methods."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("live", [False, True])
    @pytest.mark.parametrize("failure", [None, "initial", "midstream"])
    async def test_seed_hourly_stream_handles_provider_responses(self, live, failure):
        config = VolcSTTConfig(
            appid="test-app", access_token="test-token",
            resourceid="volc.seedasr.sauc.duration", seg_duration=1,
        )
        model = VolcSTTModel(config)
        final_sent = asyncio.Event()
        first_audio_sent = asyncio.Event()
        sender_cancelled = asyncio.Event()

        async def send(frame):
            if frame[1] >> 4 != CLIENT_AUDIO_ONLY_REQUEST:
                return
            if frame[1] & 0x0F == NEG_WITH_SEQUENCE:
                final_sent.set()
            first_audio_sent.set()
            if failure == "midstream":
                try:
                    await asyncio.Future()
                finally:
                    sender_cancelled.set()

        def response(payload, last=False, error_code=None):
            data = json.dumps(payload).encode()
            if error_code is not None:
                header = bytes([0x11, SERVER_ERROR_RESPONSE << 4, 0x10, 0])
                return header + error_code.to_bytes(4, "big") + len(data).to_bytes(4, "big") + data
            flags = NEG_SEQUENCE if last else NO_SEQUENCE
            header = bytes([0x11, SERVER_FULL_RESPONSE << 4 | flags, 0x10, 0])
            return header + len(data).to_bytes(4, "big") + data

        payload = {"result": {"text": "recognized"}}
        partial = {"result": {"text": "rec"}}
        provider_error = {"error": "Volcano STT error 45000000"}

        async def responses():
            if failure == "initial":
                yield response({"message": "invalid request"}, error_code=45000000)
                return
            yield response({})
            if failure == "midstream":
                await first_audio_sent.wait()
                yield response({"message": "invalid audio"}, error_code=45000000)
                return
            await final_sent.wait()
            yield bytes([0x11, SERVER_ACK << 4, 0, 0]) + (1).to_bytes(4, "big")
            yield response(partial)
            yield response(payload, last=True)

        frames = responses()

        async def receive():
            return await anext(frames)

        server = AsyncMock()
        server.send.side_effect = send
        server.recv.side_effect = receive
        connection = _MockAsyncContextManager(server)
        with patch.object(_mock_websockets, "connect", return_value=connection) as connect:
            if live:
                client = AsyncMock()
                client.receive_bytes.side_effect = [b"one", b"two", b""]
                await asyncio.wait_for(model.start_streaming_session(client), timeout=2)
                if failure == "initial":
                    client.send_json.assert_awaited_once_with(provider_error)
                    client.receive_bytes.assert_not_awaited()
                elif failure == "midstream":
                    assert client.send_json.await_args_list == [
                        mock_call({"status": "ready"}), mock_call(provider_error)
                    ]
                else:
                    assert client.send_json.await_args_list == [
                        mock_call({"status": "ready"}),
                        mock_call({**partial, "is_final": False}),
                        mock_call({**payload, "is_final": True}),
                    ]
            else:
                final = await asyncio.wait_for(model.process_audio_data(b"onetwo", 3), timeout=2)
                if failure:
                    assert final == provider_error
                else:
                    assert final["payload_msg"] == payload
        assert final_sent.is_set() is (failure is None)
        assert sender_cancelled.is_set() is (failure == "midstream")
        assert server.send.await_count == {"initial": 1, "midstream": 2, None: 3}[failure]
        assert connect.call_args.args[0].endswith("/bigmodel_async")
        assert connect.call_args.kwargs["additional_headers"]["X-Api-Resource-Id"] == config.resourceid

    @pytest.mark.asyncio
    async def test_process_audio_data_websocket_exception(self):
        """Test process_audio_data with WebSocket exception."""
        config = VolcSTTConfig(appid="test", access_token="test")
        model = VolcSTTModel(config)

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(side_effect=Exception("Connection failed"))
        mock_connect.__aexit__ = AsyncMock(return_value=None)
        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await model.process_audio_data(b"test_audio_data", 1000)
            assert "error" in result

    @pytest.mark.asyncio
    async def test_process_audio_file_unsupported_format(self):
        """Test processing audio file with unsupported format."""
        config = VolcSTTConfig(appid="test", access_token="test")
        model = VolcSTTModel(config)
        config.format = "flac"
        with pytest.raises(Exception, match="Unsupported format"):
            await model.process_audio_file("/test/file.flac")

    @pytest.mark.asyncio
    async def test_recognize_file(self):
        """Test recognize_file delegates to process_audio_file."""
        config = VolcSTTConfig(appid="test", access_token="test")
        model = VolcSTTModel(config)

        pcm_data = b"\x00\x01" * 1600
        mock_file = AsyncMock()
        mock_file.read = AsyncMock(return_value=pcm_data)
        mock_file.__aenter__ = AsyncMock(return_value=mock_file)
        mock_file.__aexit__ = AsyncMock(return_value=None)

        async def raise_error():
            raise _MockConnectionClosedError(1000, "Connection closed")

        mock_ws = AsyncMock()
        mock_ws.send = AsyncMock()
        mock_ws.recv = raise_error

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_aiofiles, "open", return_value=mock_file):
            with patch.object(_mock_websockets, "connect", return_value=mock_connect):
                result = await model.recognize_file("/test/file.pcm")
                assert "error" in result

    @pytest.mark.asyncio
    async def test_check_connectivity_no_file_path(self):
        """Test connectivity check without audio file path."""
        config = VolcSTTConfig(appid="test", access_token="test")
        model = VolcSTTModel(config)
        result = await model.check_connectivity()
        assert result is False

    @pytest.mark.asyncio
    async def test_check_connectivity_with_file(self):
        """Test connectivity check with audio file path."""
        config = VolcSTTConfig(appid="test", access_token="test")
        model = VolcSTTModel(config, audio_file_path="/test/file.pcm")

        pcm_data = b"\x00\x01" * 1600
        mock_file = AsyncMock()
        mock_file.read = AsyncMock(return_value=pcm_data)
        mock_file.__aenter__ = AsyncMock(return_value=mock_file)
        mock_file.__aexit__ = AsyncMock(return_value=None)

        async def raise_error():
            raise _MockConnectionClosedError(1000, "Connection closed")

        mock_ws = AsyncMock()
        mock_ws.send = AsyncMock()
        mock_ws.recv = raise_error

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_aiofiles, "open", return_value=mock_file):
            with patch.object(_mock_websockets, "connect", return_value=mock_connect):
                result = await model.check_connectivity()
                assert result is False


class TestVolcSTTModelAdditional:
    """Additional tests for edge cases and full coverage."""

    @pytest.mark.asyncio
    async def test_process_audio_data_no_streaming(self):
        """Test process_audio_data without streaming delay."""
        config = VolcSTTConfig(appid="test", access_token="test", streaming=False, compression=False)
        model = VolcSTTModel(config)

        header = bytearray([0x11, 0xB0, 0x00, 0x00])
        seq_bytes = (1).to_bytes(4, "big", signed=True)
        payload_size_bytes = (8).to_bytes(4, "big", signed=False)
        response_data = bytes(header) + seq_bytes + payload_size_bytes + b"\x00" * 8

        mock_ws = AsyncMock()
        mock_ws.send = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response_data, response_data, response_data])
        mock_ws.response_headers = {}

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await model.process_audio_data(b"short", 1000)
            assert result is not None

    def test_parse_response_thrift_serialization(self):
        """Test parsing response with non-JSON serialization."""
        config = VolcSTTConfig(appid="test", access_token="test")
        model = VolcSTTModel(config)

        header = bytearray([0x11, 0x90, 0x30, 0x00])
        payload_data = b"thrift_data"
        payload_size_bytes = len(payload_data).to_bytes(4, "big", signed=False)
        response = bytes(header) + payload_size_bytes + payload_data

        result = model.parse_response(response)
        assert "payload_msg" in result

    def test_slice_data_exact_division(self):
        """Test data slicing when data divides evenly into chunks."""
        config = VolcSTTConfig(appid="test", access_token="test")
        model = VolcSTTModel(config)

        data = b"123456"
        chunks = list(model.slice_data(data, 2))
        assert len(chunks) == 3
        assert chunks[0] == (b"12", False)
        assert chunks[1] == (b"34", False)
        assert chunks[2] == (b"56", True)

class TestVolcSTTModelStreamingSession:
    """Tests for streaming session methods."""

    @pytest.fixture
    def volc_config(self):
        config = VolcSTTConfig(appid="test_appid", access_token="test_token")
        return config

    @pytest.fixture
    def volc_model(self, volc_config):
        return VolcSTTModel(volc_config, "/path/to/test/audio.pcm")

    @pytest.mark.asyncio
    async def test_start_streaming_session_success(self, volc_model):
        mock_ws_client = AsyncMock()
        mock_ws_client.send_json = AsyncMock()
        header = bytearray([0x11, 0xB0, 0x00, 0x00])
        seq_bytes = (1).to_bytes(4, "big", signed=True)
        payload_size_bytes = (8).to_bytes(4, "big", signed=False)
        response_data = bytes(header) + seq_bytes + payload_size_bytes + b"\x00" * 8
        mock_ws_server = AsyncMock()
        mock_ws_server.send = AsyncMock()
        mock_ws_server.recv = AsyncMock(side_effect=[response_data, response_data, _MockConnectionClosedError(1000, "Closed")])
        mock_ws_server.response_headers = {}
        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws_server)
        mock_connect.__aexit__ = AsyncMock(return_value=None)
        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            await volc_model.start_streaming_session(mock_ws_client)

    @pytest.mark.asyncio
    async def test_process_streaming_audio_server_connection_closed(self, volc_model):
        mock_ws_client = AsyncMock()
        mock_ws_client.receive_bytes = AsyncMock(side_effect=[b"audio_data", _MockConnectionClosedError(1000, "Client closed")])
        mock_ws_client.send_json = AsyncMock()
        mock_ws_server = AsyncMock()
        mock_ws_server.send = AsyncMock()
        mock_ws_server.recv = AsyncMock(side_effect=[_MockConnectionClosedError(1000, "Server closed")])
        mock_ws_server.response_headers = {}
        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws_server)
        mock_connect.__aexit__ = AsyncMock(return_value=None)
        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            await volc_model.process_streaming_audio(mock_ws_client, 1000)

    @pytest.mark.asyncio
    async def test_process_streaming_audio_send_exception(self, volc_model):
        mock_ws_client = AsyncMock()
        mock_ws_client.receive_bytes = AsyncMock(side_effect=[b"audio_data", _MockConnectionClosedError(1000, "Client closed")])
        mock_ws_client.send_json = AsyncMock()
        header = bytearray([0x11, 0xB0, 0x00, 0x00])
        seq_bytes = (1).to_bytes(4, "big", signed=True)
        payload_size_bytes = (8).to_bytes(4, "big", signed=False)
        response_data = bytes(header) + seq_bytes + payload_size_bytes + b"\x00" * 8
        mock_ws_server = AsyncMock()
        mock_ws_server.send = AsyncMock(side_effect=Exception("Send failed"))
        mock_ws_server.recv = AsyncMock(side_effect=[response_data, _MockConnectionClosedError(1000, "Server closed")])
        mock_ws_server.response_headers = {}
        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws_server)
        mock_connect.__aexit__ = AsyncMock(return_value=None)
        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            await volc_model.process_streaming_audio(mock_ws_client, 1000)


class TestVolcSTTModelExceptionHandling:
    """Tests for exception handling in process_audio_data."""

    @pytest.fixture
    def volc_config(self):
        config = VolcSTTConfig(appid="test_appid", access_token="test_token")
        return config

    @pytest.fixture
    def volc_model(self, volc_config):
        return VolcSTTModel(volc_config, "/path/to/test/audio.pcm")

    @pytest.mark.asyncio
    async def test_process_audio_data_websocket_exception_with_attributes(self, volc_model):
        """Test WebSocket exception with attributes."""
        mock_ws = AsyncMock()
        mock_ws.send = AsyncMock()

        class MockWebSocketException(Exception):
            def __init__(self, msg):
                super().__init__(msg)
                self.status_code = 400
                self.headers = {"X-Header": "value"}
                self.response = MagicMock()
                self.response.text = "Error response"

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(side_effect=MockWebSocketException("Connection failed"))
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            result = await volc_model.process_audio_data(b"test_audio", 1000)
            assert "error" in result
            assert "WebSocket error" in result["error"]

    @pytest.mark.asyncio
    async def test_process_audio_file_with_wav_format(self, volc_model):
        """Test process_audio_file with WAV format."""
        volc_model.config.format = "wav"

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

        header = bytearray([0x11, 0xB0, 0x00, 0x00])
        seq_bytes = (1).to_bytes(4, "big", signed=True)
        payload_size_bytes = (8).to_bytes(4, "big", signed=False)
        response_data = bytes(header) + seq_bytes + payload_size_bytes + b"\x00" * 8

        mock_ws = AsyncMock()
        mock_ws.send = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response_data])
        mock_ws.response_headers = {}

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_aiofiles, "open", return_value=mock_file):
            with patch.object(_mock_websockets, "connect", return_value=mock_connect):
                result = await volc_model.process_audio_file("/test/file.wav")
                assert result is not None

    @pytest.mark.asyncio
    async def test_process_audio_file_with_mp3_format(self, volc_model):
        """Test process_audio_file with MP3 format."""
        volc_model.config.format = "mp3"

        mp3_data = b"fake_mp3_data" * 100
        mock_file = AsyncMock()
        mock_file.read = AsyncMock(return_value=mp3_data)
        mock_file.__aenter__ = AsyncMock(return_value=mock_file)
        mock_file.__aexit__ = AsyncMock(return_value=None)

        header = bytearray([0x11, 0xB0, 0x00, 0x00])
        seq_bytes = (1).to_bytes(4, "big", signed=True)
        payload_size_bytes = (8).to_bytes(4, "big", signed=False)
        response_data = bytes(header) + seq_bytes + payload_size_bytes + b"\x00" * 8

        mock_ws = AsyncMock()
        mock_ws.send = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response_data])
        mock_ws.response_headers = {}

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_aiofiles, "open", return_value=mock_file):
            with patch.object(_mock_websockets, "connect", return_value=mock_connect):
                result = await volc_model.process_audio_file("/test/file.mp3")
                assert result is not None

    @pytest.mark.asyncio
    async def test_process_audio_file_unsupported_format(self, volc_model):
        """Test process_audio_file with unsupported format raises Exception."""
        volc_model.config.format = "flac"

        with pytest.raises(Exception) as exc_info:
            await volc_model.process_audio_file("/test/file.flac")
        assert "Unsupported format" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_recognize_file(self, volc_model):
        """Test recognize_file is a wrapper for process_audio_file."""
        volc_model.config.format = "pcm"

        header = bytearray([0x11, 0xB0, 0x00, 0x00])
        seq_bytes = (1).to_bytes(4, "big", signed=True)
        payload_size_bytes = (8).to_bytes(4, "big", signed=False)
        response_data = bytes(header) + seq_bytes + payload_size_bytes + b"\x00" * 8

        mock_ws = AsyncMock()
        mock_ws.send = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response_data, response_data])
        mock_ws.response_headers = {}

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        mock_file = AsyncMock()
        mock_file.read = AsyncMock(return_value=b"test_pcm_data")
        mock_file.__aenter__ = AsyncMock(return_value=mock_file)
        mock_file.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_aiofiles, "open", return_value=mock_file):
            with patch.object(_mock_websockets, "connect", return_value=mock_connect):
                result = await volc_model.recognize_file("/test/file.pcm")
                assert result is not None

    @pytest.mark.asyncio
    async def test_slice_data_exact_division(self, volc_model):
        """Test slice_data with exact division."""
        data = b"12345678901234567890"
        chunks = list(volc_model.slice_data(data, 5))
        assert len(chunks) == 4
        assert chunks[0] == (b"12345", False)
        assert chunks[1] == (b"67890", False)
        assert chunks[2] == (b"12345", False)
        assert chunks[3] == (b"67890", True)

    @pytest.mark.asyncio
    async def test_check_connectivity_no_file_path(self, volc_model):
        """Test check_connectivity with no audio_file_path."""
        volc_model.audio_file_path = None

        result = await volc_model.check_connectivity()
        assert result is False

    @pytest.mark.asyncio
    async def test_construct_request(self, volc_model):
        """Test construct_request generates correct request structure."""
        req = volc_model.construct_request("test-req-id")
        assert req["user"]["uid"] == volc_model.config.uid
        assert req["audio"]["format"] == volc_model.config.format
        assert req["audio"]["sample_rate"] == volc_model.config.rate
        assert req["request"]["model_name"] == "bigmodel"

    @pytest.mark.asyncio
    async def test_generate_header_with_compression(self, volc_model):
        """Test generate_header with explicit compression."""
        header = volc_model.generate_header(compression_type=GZIP)
        assert header[0] == 0x11
        assert header[2] == 0x10 | 0x01

    @pytest.mark.asyncio
    async def test_generate_before_payload(self, volc_model):
        """Test generate_before_payload."""
        payload = volc_model.generate_before_payload(42)
        assert len(payload) == 4
        assert int.from_bytes(payload, "big", signed=True) == 42

    @pytest.mark.asyncio
    async def test_get_websocket_url(self, volc_model):
        """Test get_websocket_url returns correct URL."""
        url = volc_model.get_websocket_url()
        assert url == volc_model.config.ws_url

class TestVolcSTTModelBaseClassCoverage:
    """Tests for base class methods in VolcSTTModel."""

    @pytest.fixture
    def volc_config(self):
        config = VolcSTTConfig(appid="test_appid", access_token="test_token")
        return config

    @pytest.fixture
    def volc_model(self, volc_config):
        return VolcSTTModel(volc_config, "/path/to/test/audio.pcm")

    def test_is_stt_result_successful_with_error(self, volc_model):
        """Test _is_stt_result_successful with error key."""
        result = {"error": "Some error occurred"}
        assert volc_model._is_stt_result_successful(result) is False

    def test_is_stt_result_successful_with_error_code(self, volc_model):
        """Test _is_stt_result_successful with error code."""
        result = {"code": 2000, "text": "failed"}
        assert volc_model._is_stt_result_successful(result) is False

    def test_is_stt_result_successful_with_payload_error(self, volc_model):
        """Test _is_stt_result_successful with payload error."""
        result = {"code": 1000, "payload_msg": {"error": "Service error"}}
        assert volc_model._is_stt_result_successful(result) is False

    def test_is_stt_result_successful_non_dict(self, volc_model):
        """Test _is_stt_result_successful with non-dict."""
        assert volc_model._is_stt_result_successful("string") is False
        assert volc_model._is_stt_result_successful(None) is False
        assert volc_model._is_stt_result_successful(123) is False

    def test_extract_stt_error_message_with_code(self, volc_model):
        """Test _extract_stt_error_message with error code."""
        result = {"code": 2000}
        msg = volc_model._extract_stt_error_message(result)
        assert "STT service error code: 2000" in msg

    def test_extract_stt_error_message_with_code_and_payload(self, volc_model):
        """Test _extract_stt_error_message with code and payload error."""
        result = {"code": 2000, "payload_msg": {"error": "Payload error"}}
        msg = volc_model._extract_stt_error_message(result)
        assert "STT service error code: 2000" in msg
        assert "Payload error" in msg

    def test_extract_stt_error_message_with_payload_only(self, volc_model):
        """Test _extract_stt_error_message with payload error only."""
        result = {"payload_msg": {"error": "Payload only error"}}
        msg = volc_model._extract_stt_error_message(result)
        assert msg == "Payload only error"

    def test_extract_stt_error_message_invalid_type(self, volc_model):
        """Test _extract_stt_error_message with invalid type."""
        msg = volc_model._extract_stt_error_message("not a dict")
        assert "Invalid result type" in msg

    def test_extract_stt_error_message_unknown_error(self, volc_model):
        """Test _extract_stt_error_message with unknown error."""
        result = {"text": "some text", "code": 1000}
        msg = volc_model._extract_stt_error_message(result)
        assert "Unknown error" in msg


class TestVolcSTTModelStreamingCoverage:
    """Additional streaming session tests for branch coverage."""

    @pytest.fixture
    def volc_config(self):
        config = VolcSTTConfig(appid="test_appid", access_token="test_token")
        return config

    @pytest.fixture
    def volc_model(self, volc_config):
        return VolcSTTModel(volc_config, "/path/to/test/audio.pcm")

    @pytest.mark.asyncio
    async def test_process_streaming_audio_result_text_empty(self, volc_model):
        """Test process_streaming_audio with empty text in result."""
        mock_ws_client = AsyncMock()
        mock_ws_client.receive_bytes = AsyncMock(side_effect=[b"audio_data", _MockConnectionClosedError(1000, "Client closed")])
        mock_ws_client.send_json = AsyncMock()

        header = bytearray([0x11, 0x90, 0x10, 0x00])
        seq_bytes = (1).to_bytes(4, "big", signed=True)
        payload_size_bytes = (100).to_bytes(4, "big", signed=False)
        payload = json.dumps({"result": {"text": ""}}).encode()
        response_data = bytes(header) + seq_bytes + payload_size_bytes + payload

        mock_ws_server = AsyncMock()
        mock_ws_server.send = AsyncMock()
        mock_ws_server.recv = AsyncMock(side_effect=[response_data, _MockConnectionClosedError(1000, "Server closed")])
        mock_ws_server.response_headers = {}

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws_server)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_websockets, "connect", return_value=mock_connect):
            await volc_model.process_streaming_audio(mock_ws_client, 1000)

    @pytest.mark.asyncio
    async def test_check_connectivity_success(self, volc_model):
        """Test check_connectivity with successful result."""
        volc_model.audio_file_path = "/test/audio.pcm"
        volc_model.config.format = "pcm"

        header = bytearray([0x11, 0xB0, 0x00, 0x00])
        seq_bytes = (1).to_bytes(4, "big", signed=True)
        payload_size_bytes = (8).to_bytes(4, "big", signed=False)
        response_data = bytes(header) + seq_bytes + payload_size_bytes + b"\x00" * 8

        mock_ws = AsyncMock()
        mock_ws.send = AsyncMock()
        mock_ws.recv = AsyncMock(side_effect=[response_data, response_data])
        mock_ws.response_headers = {}

        mock_connect = AsyncMock()
        mock_connect.__aenter__ = AsyncMock(return_value=mock_ws)
        mock_connect.__aexit__ = AsyncMock(return_value=None)

        mock_file = AsyncMock()
        mock_file.read = AsyncMock(return_value=b"test_pcm_data")
        mock_file.__aenter__ = AsyncMock(return_value=mock_file)
        mock_file.__aexit__ = AsyncMock(return_value=None)

        with patch.object(_mock_aiofiles, "open", return_value=mock_file):
            with patch.object(_mock_websockets, "connect", return_value=mock_connect):
                result = await volc_model.check_connectivity()
                assert result is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
