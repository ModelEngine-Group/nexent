# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Nacos discovery, token lifetime and failure semantics with no network access."""

from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from management.services.a2a.nacos import NacosClient, NacosConnectionError


def reply(status, payload, text="OK"):
    context = MagicMock()
    response = context.__aenter__.return_value
    response.status = status
    response.json = AsyncMock(return_value=payload)
    response.text = AsyncMock(return_value=text)
    return context


@pytest.fixture
def session(mocker):
    transport = mocker.patch("management.services.a2a.nacos.aiohttp.ClientSession").return_value
    transport.closed = False
    transport.close = AsyncMock()
    transport.post.return_value = reply(200, {"accessToken": "issued"})
    return transport


@pytest.fixture
def client():
    return NacosClient("https://registry.invalid/", "user", "password")


@pytest.mark.asyncio
async def test_authenticated_paging_and_token_invalidation(client, session):
    session.get.side_effect = [
        reply(200, {"code": 0, "data": {"count": 1, "doms": ["svc"]}}),
        reply(200, {"code": 0, "data": {"name": "svc"}}),
        reply(200, {"code": 403}),
        reply(200, {"code": 0, "data": {}}),
    ]
    async with client:
        assert await client.list_services() == {"count": 1, "services": ["svc"]}
        assert await client.get_service_detail("svc") == {"name": "svc"}
        session.post.assert_called_once()
        with pytest.raises(NacosConnectionError):
            await client.list_services()
        assert await client.list_services() == {"count": 0, "services": []}
        assert session.post.call_count == 2
        assert all(c.kwargs["headers"]["AccessToken"] == "issued" for c in session.get.call_args_list)
    session.close.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("status,payload", [(401, {}), (200, {}), (None, {})])
async def test_auth_failure_stops_queries(client, session, status, payload):
    if status is None:
        session.post.side_effect = aiohttp.ClientError("private")
    else:
        session.post.return_value = reply(status, payload)
    for operation in (client.list_services, lambda: client.get_service_detail("svc")):
        with pytest.raises(NacosConnectionError):
            await operation()
    assert not (await client.test_connectivity())["success"]
    session.get.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("status,code", [(403, 0), (500, 0), (200, 403), (200, 500), (None, None)])
async def test_admin_errors_do_not_report_connectivity(client, session, status, code):
    if status is None:
        session.get.side_effect = aiohttp.ClientError("private")
    else:
        session.get.return_value = reply(status, {"code": code, "message": "private"})
    with pytest.raises(NacosConnectionError):
        await client.get_service_detail("svc")
    with pytest.raises(NacosConnectionError):
        await client.list_services()
    result = await client.test_connectivity()
    assert not result["success"] and "private" not in result["message"]


@pytest.mark.asyncio
async def test_anonymous_discovery_and_absent_service(session):
    client = NacosClient("http://registry.invalid")
    session.get.side_effect = [
        reply(200, {"code": 0}), reply(404, {}), reply(200, {"code": 1, "message": "not found"}),
        reply(200, {"code": 0, "data": {}}),
    ]
    assert (await client.test_connectivity())["success"]
    assert await client.get_service_detail("svc") is None
    assert await client.get_service_detail("svc") is None
    assert (await client.list_services())["services"] == []
    session.post.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("status,payload", [(404, {}), (200, {"code": 1}), (200, {"code": 0, "data": []}),
                                            (200, {"code": 0, "data": None})])
async def test_missing_discovery_returns_none(client, session, status, payload):
    session.get.return_value = reply(status, payload)
    assert await client.query_a2a_agent("svc") is None
    assert await client.query_service_instance("svc") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("network_failure", [True, False])
async def test_discovery_transport_failure(client, session, network_failure):
    if network_failure:
        session.get.side_effect = aiohttp.ClientError("offline")
    else:
        session.get.return_value = reply(500, {})
    with pytest.raises(NacosConnectionError):
        await client.query_a2a_agent("svc")
    with pytest.raises(NacosConnectionError):
        await client.query_service_instance("svc")
    assert not await client.check_health("localhost", 1234)


@pytest.mark.asyncio
async def test_discovery_scope_and_health(client, session):
    session.get.return_value = reply(200, {"code": 0, "data": {"name": "svc"}})
    assert await client.query_a2a_agent(" svc ", " space ") == {"name": "svc"}
    assert session.get.call_args.kwargs["params"]["namespaceId"] == "space"
    hosts = [{"ip": "first", "healthy": False}, {"ip": "second", "healthy": True}]
    session.get.return_value = reply(200, {"code": 0, "data": hosts})
    result = await client.query_service_instance(" svc ", clusters="east", healthy_only=True)
    assert result["ip"] == "second"
    params = session.get.call_args.kwargs["params"]
    assert (params["serviceName"], params["clusterName"], params["healthyOnly"]) == ("svc", "east", "true")
    assert await client.check_health("localhost", 1234)
    session.get.return_value = reply(200, {"code": 0, "data": hosts[:1]}, text="down")
    assert not await client.check_health("localhost", 1234)
    assert (await client.query_service_instance("svc"))["ip"] == "first"
