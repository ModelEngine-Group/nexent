# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for the HTTP / WebSocket transport mixins."""

from unittest.mock import AsyncMock

import pytest
from nexent.core.gateway.transport import HttpTransportMixin, WebSocketTransportMixin


@pytest.mark.asyncio
async def test_http_transport_connect_close_health_check():
    transport = HttpTransportMixin(base_url="https://api.example.com", api_key="sk-key")

    assert await transport.connect() is None
    assert await transport.close() is None
    assert await transport.health_check() is True


@pytest.mark.asyncio
async def test_ws_transport_connect_and_close_connection():
    transport = WebSocketTransportMixin(ws_url="wss://example.com/ws")
    assert await transport.connect() is None

    connection = AsyncMock()
    transport._ws_connection = connection
    await transport.close()

    connection.close.assert_awaited_once()
    assert transport._ws_connection is None


@pytest.mark.asyncio
async def test_ws_transport_close_without_connection_is_idempotent():
    transport = WebSocketTransportMixin(ws_url="wss://example.com/ws")

    await transport.close()

    assert transport._ws_connection is None


@pytest.mark.asyncio
async def test_ws_transport_health_check():
    transport_with_url = WebSocketTransportMixin(ws_url="wss://example.com/ws")
    transport_without_url = WebSocketTransportMixin()

    assert await transport_with_url.health_check() is True
    assert await transport_without_url.health_check() is False
