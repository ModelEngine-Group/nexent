# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""MemoryBank wire formats, batch outcomes and retry decisions."""

from types import SimpleNamespace

import httpx
import pytest

from plugins.memory.aidp_mem_plugin.provider import (
    NonRetryableProviderError, RetryableProviderError, UnifiedMemoryProvider,
)


@pytest.fixture
def transport(mocker):
    return mocker.patch("plugins.memory.aidp_mem_plugin.provider.httpx.AsyncClient").return_value.__aenter__.return_value


@pytest.fixture
def provider():
    return UnifiedMemoryProvider({"base_url": "https://memory.invalid/", "tenant_id": "t", "api_key": "key"})


@pytest.mark.asyncio
@pytest.mark.parametrize("wrapper", [None, "value", "results"])
async def test_tenant_search(transport, provider, wrapper):
    items = [{"memory_id": 17, "content": "hello", "score": "0.8", "memory_type": "fact"}]
    transport.post.return_value = httpx.Response(200, json={wrapper: items} if wrapper else items)
    result, = await provider.search(SimpleNamespace(query="hi"), limit=3)
    assert (result.external_id, result.content, result.score) == ("17", "hello", 0.8)
    assert result.is_external and result.metadata["memory_type"] == "fact"
    call = transport.post.await_args
    assert call.args[0] == "https://memory.invalid/MemoryBank/Tenants/t/Instances/nexent_instance/Memories/Query"
    assert call.kwargs["headers"]["Authorization"] == "Bearer key"
    assert call.kwargs["json"]["top_k"] == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [302, 400, 401, 403, 429, 503])
async def test_retry_policy(transport, provider, status):
    transport.post.return_value = httpx.Response(status, text="denied", headers={"Retry-After": "7"})
    expected = RetryableProviderError if status in (429, 503) else NonRetryableProviderError
    with pytest.raises(expected) as caught:
        await provider.search(SimpleNamespace(query="hi"))
    if status == 429:
        assert caught.value.error.retry_after_seconds == 7


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [httpx.TimeoutException, httpx.ConnectError])
async def test_transport_errors_can_retry(transport, provider, error):
    transport.post.side_effect = error("offline")
    with pytest.raises(RetryableProviderError) as caught:
        await provider.search(SimpleNamespace(query="hi"))
    assert isinstance(caught.value.__cause__, error)


@pytest.mark.asyncio
@pytest.mark.parametrize("status,accepted", [(204, 2), (403, 0)])
async def test_ingest_tracks_each_event(transport, status, accepted):
    provider = UnifiedMemoryProvider({"base_url": "https://memory.invalid", "tenant_id": "t", "instance_name": "i"})
    units = [SimpleNamespace(event_id=x, unit_content=x) for x in ("first", "second")]
    transport.put.return_value = httpx.Response(status)
    result = await provider.ingest(SimpleNamespace(units=units))
    assert result.accepted_count == accepted and result.rejected_count == 2 - accepted
    assert [u.unit_id for u in result.unit_results] == ["first", "second"]
    assert "Authorization" not in transport.put.await_args.kwargs["headers"]
