# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Check discovery and refresh against A2A 1.0 and legacy Agent Cards."""

from unittest.mock import AsyncMock

import pytest


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "capabilities,legacy,expected",
    [
        ({"streaming": True}, {}, True),
        ({"streaming": False}, {"streaming": True}, False),
        ({}, {"streaming": True}, True),
    ],
)
async def test_discovery_and_refresh_respect_agent_card_streaming(mocker, capabilities, legacy, expected):
    from management.services.agent.a2a.catalog import A2AClientService

    endpoint = "https://example.com/v1"
    agent = {"source_url": "https://example.com/agent-card.json", "protocol_type": "JSONRPC"}
    card = {
        "name": "test-agent",
        "capabilities": capabilities,
        "supportedInterfaces": [
            {"protocolBinding": "JSONRPC", "url": endpoint, "capabilities": legacy},
        ],
    }
    client = mocker.patch("management.services.agent.a2a.catalog.A2AHttpClient")
    db = mocker.patch("management.services.agent.a2a.catalog.a2a_agent_db")
    client.return_value.__aenter__.return_value.get_json = AsyncMock(return_value=card)
    db.get_external_agent_by_id.return_value = agent
    service = A2AClientService()
    await service.discover_from_url(agent["source_url"], "tenant-1", "user-1")
    assert db.create_external_agent_from_url.call_args.kwargs["streaming"] is expected
    await service.refresh_agent_card(1, "tenant-1", "user-1")
    assert db.refresh_external_agent_cache.call_args.kwargs["new_streaming"] is expected
