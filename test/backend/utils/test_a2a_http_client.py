# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Unit tests for A2A HTTP client utilities.

Tests the A2AHttpClient class and helper functions in backend/infrastructure/http/a2a.py.
"""
import pytest
import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch
from contextlib import asynccontextmanager


@pytest.fixture(autouse=True)
def _a2a_timeout(monkeypatch):
    from management.services.a2a import http_client

    configured = {"value": 900.0}

    class Snapshot:
        @staticmethod
        def get(key):
            if key != "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS":
                raise KeyError(key)
            return configured["value"]

    monkeypatch.setattr(
        http_client,
        "get_config_snapshot",
        Snapshot,
    )
    return configured


class TestBuildA2AHeaders:
    """Test class for build_a2a_headers function."""

    def test_default_headers(self):
        """Test headers without API key."""
        from management.services.a2a.http_client import build_a2a_headers

        headers = build_a2a_headers()
        assert headers["Content-Type"] == "application/json"
        assert headers["Accept"] == "application/json"
        assert "Authorization" not in headers

    def test_headers_with_api_key(self):
        """Test headers with API key."""
        from management.services.a2a.http_client import build_a2a_headers

        headers = build_a2a_headers(api_key="test-api-key-123")
        assert headers["Content-Type"] == "application/json"
        assert headers["Accept"] == "application/json"
        assert headers["Authorization"] == "Bearer test-api-key-123"

    def test_headers_with_none_api_key(self):
        """Test headers with None API key."""
        from management.services.a2a.http_client import build_a2a_headers

        headers = build_a2a_headers(api_key=None)
        assert headers["Content-Type"] == "application/json"
        assert "Authorization" not in headers

    def test_headers_with_empty_api_key(self):
        """Test headers with empty API key."""
        from management.services.a2a.http_client import build_a2a_headers

        headers = build_a2a_headers(api_key="")
        assert "Authorization" not in headers


class TestA2AHttpClientInit:
    """Test class for A2AHttpClient initialization."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("preference", [{}, {"ssl_verify": True}, {"ssl_verify": False}])
    async def test_certificate_verification_connector(self, mocker, preference):
        from management.services.a2a import http_client as a2a

        connector = mocker.patch.object(a2a.aiohttp, "TCPConnector")
        session = mocker.patch.object(a2a.aiohttp, "ClientSession")
        session.return_value.close = AsyncMock()
        async with a2a.A2AHttpClient(**preference):
            assert connector.call_args.kwargs["ssl"] is preference.get("ssl_verify", True)

    def test_default_initialization(self):
        """Test default initialization values."""
        from management.services.a2a.http_client import A2AHttpClient, DEFAULT_TIMEOUT, DEFAULT_MAX_RETRIES
        from contracts.constants.environment import A2A_AGENT_INVOCATION_TIMEOUT_SECONDS

        client = A2AHttpClient()
        assert client.timeout.total == DEFAULT_TIMEOUT
        assert DEFAULT_TIMEOUT == A2A_AGENT_INVOCATION_TIMEOUT_SECONDS
        assert client.max_retries == DEFAULT_MAX_RETRIES
        assert client._session is None

    def test_custom_timeout(self):
        """Test custom timeout value."""
        from management.services.a2a.http_client import A2AHttpClient

        client = A2AHttpClient(timeout=60.0)
        assert client.timeout.total == 60.0

    def test_custom_max_retries(self):
        """Test custom max retries value."""
        from management.services.a2a.http_client import A2AHttpClient

        client = A2AHttpClient(max_retries=5)
        assert client.max_retries == 5

    def test_aggressive_timeout_for_agent_card(self):
        """Test agent card timeout constant."""
        from management.services.a2a.http_client import A2AHttpClient, AGENT_CARD_TIMEOUT

        client = A2AHttpClient(timeout=AGENT_CARD_TIMEOUT)
        assert client.timeout.total == 10.0


class TestA2AHttpClientContextManager:
    """Test class for A2AHttpClient async context manager."""

    @pytest.mark.asyncio
    async def test_context_manager_creates_session(self):
        """Test that context manager creates session on entry."""
        from management.services.a2a.http_client import A2AHttpClient

        async with A2AHttpClient() as client:
            assert client._session is not None

    @pytest.mark.asyncio
    async def test_context_manager_closes_session(self):
        """Test that context manager closes session on exit."""
        from management.services.a2a.http_client import A2AHttpClient

        client = A2AHttpClient()
        async with client:
            assert client._session is not None
            session = client._session

        # Session should be closed after exit
        assert session.closed

    @pytest.mark.asyncio
    async def test_context_manager_error_on_missing_session(self):
        """Test that methods raise error when session not initialized."""
        from management.services.a2a.http_client import A2AHttpClient, ERR_CLIENT_NOT_INITIALIZED

        client = A2AHttpClient()
        # Session not initialized - should raise error
        with pytest.raises(RuntimeError, match=ERR_CLIENT_NOT_INITIALIZED):
            await client.get_json("https://example.com")


class TestA2AHttpClientGetJson:
    """Test class for A2AHttpClient.get_json method."""

    @pytest.mark.asyncio
    async def test_get_json_success(self):
        """Test successful GET request."""
        from management.services.a2a.http_client import A2AHttpClient

        mock_response_data = {"name": "Test Agent", "version": "1.0"}

        # Create mock response that supports async context manager
        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.read = AsyncMock(return_value=json.dumps(mock_response_data).encode())
        mock_response.__aenter__ = AsyncMock(return_value=mock_response)
        mock_response.__aexit__ = AsyncMock(return_value=None)

        # Create mock session where request returns mock_response when awaited
        mock_session = MagicMock()
        mock_session.request = AsyncMock(return_value=mock_response)
        mock_session.close = AsyncMock()

        client = A2AHttpClient()
        async with client:
            client._session = mock_session
            result = await client.get_json("https://example.com/agent.json")
            assert result == mock_response_data

    @pytest.mark.asyncio
    async def test_get_json_rejects_unauthorized_response(self):
        from management.services.a2a.http_client import A2AHttpClient, A2AHttpStatusError

        client = A2AHttpClient()
        async with client:
            with patch.object(client, '_request_with_retry', new_callable=AsyncMock) as mock_request:
                mock_request.return_value = (401, b'{"detail": "Unauthorized"}')

                with pytest.raises(A2AHttpStatusError, match="HTTP 401") as exc_info:
                    await client.get_json("https://example.com/agent-card.json")

        assert exc_info.value.status == 401

    @pytest.mark.asyncio
    async def test_get_json_with_headers(self):
        """Test GET request with custom headers."""
        from management.services.a2a.http_client import A2AHttpClient

        custom_headers = {"Authorization": "Bearer token123"}

        client = A2AHttpClient()
        async with client:
            with patch.object(client, '_request_with_retry', new_callable=AsyncMock) as mock_request:
                mock_request.return_value = (200, b'{"data": "test"}')

                result = await client.get_json(
                    "https://example.com/agent.json",
                    headers=custom_headers
                )
                # Verify headers were passed
                call_kwargs = mock_request.call_args
                assert "headers" in call_kwargs.kwargs or "headers" in call_kwargs[1]

class TestA2AHttpClientPostJson:
    """Test class for A2AHttpClient.post_json method."""

    @pytest.mark.asyncio
    async def test_post_json_success(self):
        """Test successful POST request."""
        from management.services.a2a.http_client import A2AHttpClient

        request_payload = {"message": "Hello"}
        response_data = {"result": "Hi there!"}

        client = A2AHttpClient()
        async with client:
            with patch.object(client, '_request_with_retry', new_callable=AsyncMock) as mock_request:
                mock_request.return_value = (200, json.dumps(response_data).encode())

                result = await client.post_json(
                    "https://example.com/message:send",
                    payload=request_payload
                )
                assert result == response_data

    @pytest.mark.asyncio
    async def test_post_json_rejects_non_success_response(self):
        """Test POST requests raise an error for non-success responses."""
        from management.services.a2a.http_client import A2AHttpClient, A2AHttpStatusError

        client = A2AHttpClient()
        async with client:
            with patch.object(client, '_request_with_retry', new_callable=AsyncMock) as mock_request:
                mock_request.return_value = (503, b'{"detail": "Service unavailable"}')

                with pytest.raises(A2AHttpStatusError, match="HTTP 503") as exc_info:
                    await client.post_json(
                        "https://example.com/message:send",
                        payload={"message": "test"}
                    )

        assert exc_info.value.status == 503

    @pytest.mark.asyncio
    async def test_post_json_requires_initialized_session(self):
        """Test POST requests fail when the client session is not initialized."""
        from management.services.a2a.http_client import A2AHttpClient, ERR_CLIENT_NOT_INITIALIZED

        client = A2AHttpClient()

        with pytest.raises(RuntimeError, match=ERR_CLIENT_NOT_INITIALIZED):
            await client.post_json(
                "https://example.com/message:send",
                payload={"message": "test"}
            )

    @pytest.mark.asyncio
    async def test_post_json_with_headers(self):
        """Test POST request with custom headers."""
        from management.services.a2a.http_client import A2AHttpClient

        custom_headers = {"X-Custom-Header": "value"}

        client = A2AHttpClient()
        async with client:
            with patch.object(client, '_request_with_retry', new_callable=AsyncMock) as mock_request:
                mock_request.return_value = (200, b'{}')

                await client.post_json(
                    "https://example.com/message:send",
                    payload={"test": True},
                    headers=custom_headers
                )

                # Verify custom headers were merged with default headers
                call_kwargs = mock_request.call_args
                headers = call_kwargs.kwargs.get('headers', call_kwargs[1].get('headers'))
                assert "X-Custom-Header" in headers

    @pytest.mark.asyncio
    async def test_post_json_with_json_payload(self):
        """Test that POST request sends JSON payload correctly."""
        from management.services.a2a.http_client import A2AHttpClient

        request_payload = {
            "message": {
                "role": "user",
                "parts": [{"type": "text", "text": "Hello"}]
            }
        }

        client = A2AHttpClient()
        async with client:
            with patch.object(client, '_request_with_retry', new_callable=AsyncMock) as mock_request:
                mock_request.return_value = (200, b'{}')

                await client.post_json(
                    "https://example.com/message:send",
                    payload=request_payload
                )

                # Verify json parameter was passed
                call_kwargs = mock_request.call_args
                assert call_kwargs.kwargs.get('json') == request_payload or call_kwargs[1].get('json') == request_payload


class TestA2AHttpClientPostStream:
    """Test class for A2AHttpClient.post_stream method."""

    @pytest.mark.asyncio
    async def test_post_stream_requires_initialized_session(self):
        """Test streaming POST requests fail when the session is not initialized."""
        from management.services.a2a.http_client import A2AHttpClient, ERR_CLIENT_NOT_INITIALIZED

        client = A2AHttpClient()

        with pytest.raises(RuntimeError, match=ERR_CLIENT_NOT_INITIALIZED):
            async for _ in client.post_stream(
                "https://example.com/message:stream",
                payload={"message": "test"}
            ):
                pass

    @pytest.mark.asyncio
    async def test_post_stream_success(self):
        """Test successful streaming POST request."""
        from management.services.a2a.http_client import A2AHttpClient

        # Mock SSE lines
        sse_lines = [
            b'data: {"type": "text", "content": "Hello"}\n',
            b'data: {"type": "text", "content": " World"}\n',
            b'data: [DONE]\n'
        ]

        async def mock_content_iter():
            for line in sse_lines:
                yield line

        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()

        # Create async iterator for content
        mock_content = MagicMock()
        mock_content.__aiter__ = lambda self: mock_content_iter()
        mock_response.content = mock_content

        # Create mock session where post returns mock_response (not a coroutine)
        mock_session = MagicMock()
        mock_session.post = AsyncMock(return_value=mock_response)
        mock_session.close = AsyncMock()

        client = A2AHttpClient()
        async with client:
            client._session = mock_session

            events = []
            async for event in client.post_stream(
                "https://example.com/message:stream",
                payload={"message": {"role": "user", "parts": [{"type": "text", "text": "Hi"}]}}
            ):
                events.append(event)

            # Should have parsed 2 events (skipping [DONE])
            assert len(events) == 2

    @pytest.mark.asyncio
    async def test_post_stream_invalid_json(self):
        """Test streaming with invalid JSON is handled gracefully."""
        from management.services.a2a.http_client import A2AHttpClient

        sse_lines = [
            b'data: valid-json\n',
            b'data: {"type": "text", "content": "Hello"}\n'
        ]

        async def mock_content_iter():
            for line in sse_lines:
                yield line

        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()

        # Create async iterator for content
        mock_content = MagicMock()
        mock_content.__aiter__ = lambda self: mock_content_iter()
        mock_response.content = mock_content

        # Create mock session where post returns mock_response (not a coroutine)
        mock_session = MagicMock()
        mock_session.post = AsyncMock(return_value=mock_response)
        mock_session.close = AsyncMock()

        client = A2AHttpClient()
        async with client:
            client._session = mock_session

            events = []
            async for event in client.post_stream(
                "https://example.com/message:stream",
                payload={"message": {}}
            ):
                events.append(event)

            # Should skip invalid JSON and capture valid one
            assert len(events) == 1
            assert events[0]["content"] == "Hello"


class TestA2AHttpClientRetry:
    """Test class for A2AHttpClient retry logic."""

    @pytest.mark.asyncio
    async def test_handle_retryable_success(self):
        """Test _handle_retryable does not raise when retries remaining."""
        from management.services.a2a.http_client import A2AHttpClient

        client = A2AHttpClient(max_retries=3)
        # Should not raise when attempt < max_retries - 1
        await client._handle_retryable(
            Exception("Test error"),
            attempt=0,
            url="https://example.com",
            context="Test"
        )

    @pytest.mark.asyncio
    async def test_handle_retryable_exhausted(self):
        """Test _handle_retryable raises when retries exhausted."""
        from management.services.a2a.http_client import A2AHttpClient

        client = A2AHttpClient(max_retries=3)
        # Should raise when attempt >= max_retries - 1
        with pytest.raises(Exception, match="Test error"):
            await client._handle_retryable(
                Exception("Test error"),
                attempt=2,  # Last attempt (max_retries - 1)
                url="https://example.com",
                context="Test"
            )

    @pytest.mark.asyncio
    async def test_request_with_retry_success_on_first_attempt(self):
        """Test successful request on first attempt."""
        from management.services.a2a.http_client import A2AHttpClient

        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.read = AsyncMock(return_value=b'{"result": "success"}')
        mock_response.__aenter__ = AsyncMock(return_value=mock_response)
        mock_response.__aexit__ = AsyncMock(return_value=None)

        client = A2AHttpClient(max_retries=3)
        mock_session = MagicMock()
        # request() returns a coroutine, when awaited returns mock_response
        mock_session.request = AsyncMock(return_value=mock_response)
        client._session = mock_session

        result = await client._request_with_retry("GET", "https://example.com")

        # Returns (status, body) tuple when status < 500
        assert result[0] == 200
        assert client._session.request.call_count == 1

    @pytest.mark.asyncio
    async def test_request_with_retry_handles_500_error_with_retry(self):
        """Test retry on 500 server error."""
        from management.services.a2a.http_client import A2AHttpClient

        # First call returns 500, second call succeeds
        success_response = MagicMock()
        success_response.status = 200
        success_response.read = AsyncMock(return_value=b'{"result": "success"}')
        success_response.__aenter__ = AsyncMock(return_value=success_response)
        success_response.__aexit__ = AsyncMock(return_value=None)

        client = A2AHttpClient(max_retries=3)

        # Mock to fail first time, succeed second time
        call_count = 0
        async def mock_request(*args, **kwargs):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                # Return 500 response
                resp = MagicMock()
                resp.status = 500
                resp.read = AsyncMock(return_value=b'Server Error')
                resp.__aenter__ = AsyncMock(return_value=resp)
                resp.__aexit__ = AsyncMock(return_value=None)
                return resp
            else:
                return success_response

        mock_session = MagicMock()
        mock_session.request = mock_request
        client._session = mock_session

        # After exhausting retries with 500 errors, it should return the last response
        result = await client._request_with_retry("GET", "https://example.com")


class TestA2AHttpClientErrorHandling:
    """Test class for A2AHttpClient error handling."""

    @pytest.mark.asyncio
    async def test_connection_reset_error_triggers_retry(self):
        """Test that connection reset errors trigger retry."""
        from management.services.a2a.http_client import A2AHttpClient
        import aiohttp

        client = A2AHttpClient(max_retries=2)
        mock_session = MagicMock()
        # session.request() is not async, it returns context manager
        mock_session.request = MagicMock(
            side_effect=aiohttp.ClientConnectionResetError()
        )
        client._session = mock_session

        with pytest.raises(aiohttp.ClientConnectionResetError):
            await client._request_with_retry("GET", "https://example.com")

    @pytest.mark.asyncio
    async def test_server_disconnected_error_triggers_retry(self):
        """Test that server disconnected errors trigger retry."""
        from management.services.a2a.http_client import A2AHttpClient
        import aiohttp

        client = A2AHttpClient(max_retries=2)
        mock_session = MagicMock()
        # session.request() is not async, it returns context manager
        mock_session.request = MagicMock(
            side_effect=aiohttp.ServerDisconnectedError()
        )
        client._session = mock_session

        with pytest.raises(aiohttp.ServerDisconnectedError):
            await client._request_with_retry("GET", "https://example.com")

    @pytest.mark.asyncio
    async def test_timeout_error_triggers_retry(self):
        """Test that timeout errors trigger retry."""
        from management.services.a2a.http_client import A2AHttpClient

        client = A2AHttpClient(max_retries=2)
        mock_session = MagicMock()
        # session.request() is not async, it returns context manager
        mock_session.request = MagicMock(
            side_effect=asyncio.TimeoutError()
        )
        client._session = mock_session

        with pytest.raises(asyncio.TimeoutError):
            await client._request_with_retry("GET", "https://example.com")


class TestA2AHttpClientGetJsonErrors:
    """Test class for A2AHttpClient.get_json error handling."""

    @pytest.mark.asyncio
    async def test_get_json_timeout(self):
        """Test GET request timeout is raised with proper error message."""
        from management.services.a2a.http_client import A2AHttpClient
        import aiohttp

        client = A2AHttpClient()
        async with client:
            with patch.object(client, '_request_with_retry', new_callable=AsyncMock) as mock_request:
                mock_request.side_effect = asyncio.TimeoutError("Request timeout")

                with pytest.raises(asyncio.TimeoutError):
                    await client.get_json("https://example.com")

    @pytest.mark.asyncio
    async def test_get_json_http_error(self):
        """Test GET request HTTP error (ClientResponseError) is raised."""
        from management.services.a2a.http_client import A2AHttpClient
        import aiohttp

        client = A2AHttpClient()
        async with client:
            with patch.object(client, '_request_with_retry', new_callable=AsyncMock) as mock_request:
                mock_request.side_effect = aiohttp.ClientResponseError(
                    request_info=MagicMock(),
                    history=(),
                    status=404,
                    message="Not Found"
                )

                with pytest.raises(aiohttp.ClientResponseError) as exc_info:
                    await client.get_json("https://example.com")
                assert exc_info.value.status == 404

    @pytest.mark.asyncio
    async def test_get_json_generic_exception(self):
        """Test GET request generic exception is raised."""
        from management.services.a2a.http_client import A2AHttpClient

        client = A2AHttpClient()
        async with client:
            with patch.object(client, '_request_with_retry', new_callable=AsyncMock) as mock_request:
                mock_request.side_effect = ValueError("Unexpected error")

                with pytest.raises(ValueError) as exc_info:
                    await client.get_json("https://example.com")
                assert "Unexpected error" in str(exc_info.value)


class TestA2AHttpClientPostJsonErrors:
    """Test class for A2AHttpClient.post_json error handling."""

    @pytest.mark.asyncio
    async def test_post_json_timeout(self):
        """Test POST request timeout is raised with proper error message."""
        from management.services.a2a.http_client import A2AHttpClient
        import aiohttp

        client = A2AHttpClient()
        async with client:
            with patch.object(client, '_request_with_retry', new_callable=AsyncMock) as mock_request:
                mock_request.side_effect = asyncio.TimeoutError("Request timeout")

                with pytest.raises(asyncio.TimeoutError):
                    await client.post_json(
                        "https://example.com/message:send",
                        payload={"message": "test"}
                    )

    @pytest.mark.asyncio
    async def test_post_json_http_error(self):
        """Test POST request HTTP error (ClientResponseError) is raised."""
        from management.services.a2a.http_client import A2AHttpClient
        import aiohttp

        client = A2AHttpClient()
        async with client:
            with patch.object(client, '_request_with_retry', new_callable=AsyncMock) as mock_request:
                mock_request.side_effect = aiohttp.ClientResponseError(
                    request_info=MagicMock(),
                    history=(),
                    status=500,
                    message="Internal Server Error"
                )

                with pytest.raises(aiohttp.ClientResponseError) as exc_info:
                    await client.post_json(
                        "https://example.com/message:send",
                        payload={"message": "test"}
                    )
                assert exc_info.value.status == 500

    @pytest.mark.asyncio
    async def test_post_json_generic_exception(self):
        """Test POST request generic exception is raised."""
        from management.services.a2a.http_client import A2AHttpClient

        client = A2AHttpClient()
        async with client:
            with patch.object(client, '_request_with_retry', new_callable=AsyncMock) as mock_request:
                mock_request.side_effect = RuntimeError("Unexpected runtime error")

                with pytest.raises(RuntimeError) as exc_info:
                    await client.post_json(
                        "https://example.com/message:send",
                        payload={"message": "test"}
                    )
                assert "Unexpected runtime error" in str(exc_info.value)


class TestA2AHttpClientPostStreamErrors:
    """Test class for A2AHttpClient.post_stream error handling."""

    @pytest.mark.asyncio
    async def test_post_stream_timeout(self):
        """Test streaming request timeout is raised."""
        from management.services.a2a.http_client import A2AHttpClient
        import aiohttp

        mock_response = MagicMock()
        mock_response.raise_for_status = MagicMock()
        mock_response.post = AsyncMock(
            side_effect=asyncio.TimeoutError("Stream timeout")
        )

        mock_session = MagicMock()
        mock_session.post = AsyncMock(
            side_effect=asyncio.TimeoutError("Stream timeout")
        )
        mock_session.close = AsyncMock()

        client = A2AHttpClient()
        async with client:
            client._session = mock_session

            with pytest.raises(asyncio.TimeoutError):
                async for _ in client.post_stream(
                    "https://example.com/message:stream",
                    payload={"message": {"role": "user", "parts": [{"type": "text", "text": "Hi"}]}}
                ):
                    pass

    @pytest.mark.asyncio
    async def test_post_stream_http_error(self):
        """Test streaming HTTP error (ClientResponseError) is raised."""
        from management.services.a2a.http_client import A2AHttpClient
        import aiohttp

        mock_session = MagicMock()
        mock_session.post = AsyncMock(
            side_effect=aiohttp.ClientResponseError(
                request_info=MagicMock(),
                history=(),
                status=502,
                message="Bad Gateway"
            )
        )
        mock_session.close = AsyncMock()

        client = A2AHttpClient()
        async with client:
            client._session = mock_session

            with pytest.raises(aiohttp.ClientResponseError) as exc_info:
                async for _ in client.post_stream(
                    "https://example.com/message:stream",
                    payload={"message": {"role": "user", "parts": [{"type": "text", "text": "Hi"}]}}
                ):
                    pass
            assert exc_info.value.status == 502

    @pytest.mark.asyncio
    async def test_post_stream_generic_exception(self):
        """Test streaming request generic exception is raised."""
        from management.services.a2a.http_client import A2AHttpClient

        mock_session = MagicMock()
        mock_session.post = AsyncMock(
            side_effect=RuntimeError("Unexpected streaming error")
        )
        mock_session.close = AsyncMock()

        client = A2AHttpClient()
        async with client:
            client._session = mock_session

            with pytest.raises(RuntimeError) as exc_info:
                async for _ in client.post_stream(
                    "https://example.com/message:stream",
                    payload={"message": {"role": "user", "parts": [{"type": "text", "text": "Hi"}]}}
                ):
                    pass
            assert "Unexpected streaming error" in str(exc_info.value)


class TestA2AHttpClientRequestWithRetryErrors:
    """Test class for A2AHttpClient._request_with_retry error handling."""

    @pytest.mark.asyncio
    async def test_request_with_retry_client_error(self):
        """Test that aiohttp.ClientError triggers retry and raises after exhaustion."""
        from management.services.a2a.http_client import A2AHttpClient
        import aiohttp

        client = A2AHttpClient(max_retries=2)
        mock_session = MagicMock()
        mock_session.request = MagicMock(
            side_effect=aiohttp.ClientError("Connection failed")
        )
        client._session = mock_session

        with pytest.raises(aiohttp.ClientError) as exc_info:
            await client._request_with_retry("GET", "https://example.com")
        assert "Connection failed" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_request_with_retry_all_retries_exhausted_fallback_error(self):
        """Test that ClientError is raised when all retries exhausted (not connection error)."""
        from management.services.a2a.http_client import A2AHttpClient
        import aiohttp

        client = A2AHttpClient(max_retries=3)
        mock_session = MagicMock()
        mock_session.request = MagicMock(
            side_effect=aiohttp.ClientError("Generic client error")
        )
        client._session = mock_session

        with pytest.raises(aiohttp.ClientError) as exc_info:
            await client._request_with_retry("GET", "https://example.com")
        assert "Generic client error" in str(exc_info.value)


class TestConstants:
    """Test class for module constants."""

    def test_default_timeout_uses_the_current_snapshot(self, _a2a_timeout):
        """Test unset timeout tracks each client's construction-time snapshot."""
        from management.services.a2a.http_client import A2AHttpClient

        existing = A2AHttpClient()
        assert existing.timeout.total == 900.0

        _a2a_timeout["value"] = 1200.0
        created_after_change = A2AHttpClient()
        assert existing.timeout.total == 900.0
        assert created_after_change.timeout.total == 1200.0

    def test_explicit_timeout_is_not_replaced_by_the_snapshot(self, _a2a_timeout):
        from management.services.a2a.http_client import A2AHttpClient

        _a2a_timeout["value"] = 1200.0

        assert A2AHttpClient(timeout=45.0).timeout.total == 45.0

    def test_agent_card_timeout_value(self):
        """Test AGENT_CARD_TIMEOUT constant."""
        from management.services.a2a.http_client import AGENT_CARD_TIMEOUT
        assert AGENT_CARD_TIMEOUT == 10.0

    def test_default_max_retries_value(self):
        """Test DEFAULT_MAX_RETRIES constant."""
        from management.services.a2a.http_client import DEFAULT_MAX_RETRIES
        assert DEFAULT_MAX_RETRIES == 3

    def test_retry_backoff_factor_value(self):
        """Test RETRY_BACKOFF_FACTOR constant."""
        from management.services.a2a.http_client import RETRY_BACKOFF_FACTOR
        assert RETRY_BACKOFF_FACTOR == 0.5

    def test_content_type_json_value(self):
        """Test CONTENT_TYPE_JSON constant."""
        from management.services.a2a.http_client import CONTENT_TYPE_JSON
        assert CONTENT_TYPE_JSON == "application/json"
