# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tests for northbound-to-runtime HTTP forwarding."""

import json
from unittest.mock import AsyncMock

import httpx
import pytest

from agentos.protocol import AgentOperation, PreparedAgentCreatorRun, PreparedEphemeralRun, PreparedSkillCreatorRun
from contracts.constants import environment
from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from agentos.identity import ServicePrincipal
from permission.identity.agentos import verify_call
from management.services.agent.runtime import client as proxy
from nexent.monitor import AgentRunMetadata, agent_monitoring_context


@pytest.fixture(autouse=True)
def agentos_key(monkeypatch):
    monkeypatch.setattr(environment, "JWT_SECRET", "local-agentos-proxy-test-secret-value")


@pytest.fixture(autouse=True)
def no_prepared_northbound_turn(monkeypatch):
    from management.services.agent.prepared import turn as prepared_turn

    monkeypatch.setattr(prepared_turn, "find_pending_turn", AsyncMock(return_value=None))


def stream_payload(**fields):
    return PreparedEphemeralRun.model_validate({
        "run_id": "a" * 32, "mode": "nexent", "input": {
            "query": fields.get("query", "hello"),
            "attachment_refs": [{"name": "report.pdf", "url": "s3://attachments/user-a/report.pdf"}]
            if fields.get("minio_files") else [],
        },
        "runtime_metadata": fields.get("metadata") or {},
        "resource": {"agent_id": 7, "version_no": 1, "name": "fixture", "description": "test", "prompt_templates": {}},
        "models": {"llm": {"model_id": 11, "alias": "fixture", "revision": "1"}},
    })


class TrackingStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]):
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk

    async def aclose(self):
        self.closed = True


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["nl2agent", "nl2skill"])
@pytest.mark.parametrize("case", [
    "saved", "no_source", "unbound", "wrong_owner", "wrong_tenant", "wrong_creator", "no_system_agent",
])
async def test_creator_forward_signs_only_its_saved_trajectory_scope(monkeypatch, mode, case):
    creator_type = PreparedAgentCreatorRun if mode == "nl2agent" else PreparedSkillCreatorRun
    payload = creator_type.model_validate({
        "mode": mode, "run_id": "a" * 32, "input": {"query": "create"},
        "model": {"model_id": 11, "alias": "fixture", "revision": "1"},
        "input_budget": 512, "context_window_tokens": 1024,
        **({"system_agent": {"agent_id": 77, "version_no": 1}} if case != "no_system_agent" else {}),
        **({"agent_id": 201, "bound_resources": "Verified bindings"} if mode == "nl2agent" else {}),
    })
    received = []

    async def handler(request):
        token = request.headers["authorization"].removeprefix("Bearer ")
        assert verify_call(token, AgentOperation.RUN_EPHEMERAL, request.content) == ServicePrincipal("owner", "tenant")
        received.append(json.loads(request.content))
        return httpx.Response(200, stream=TrackingStream([b"data: output\n\n"]))

    monkeypatch.setattr(proxy, "create_httpx_client", lambda **kwargs: httpx.AsyncClient(
        transport=httpx.MockTransport(handler), **kwargs,
    ))
    metadata = AgentRunMetadata(
        user_id="other" if case == "wrong_owner" else "owner",
        tenant_id="other" if case == "wrong_tenant" else "tenant",
        agent_id=201 if case == "wrong_creator" else 77,
        conversation_id=123, is_debug=False,
        extra_metadata={
            **({"creator_mode": mode} if case != "unbound" else {}),
            **({"trajectory_source_message_id": "10"} if case != "no_source" else {}),
        },
    )
    with agent_monitoring_context(metadata):
        response = await proxy.forward_creator_run(payload, "owner", "tenant")
        assert [chunk async for chunk in response.body_iterator] == [b"data: output\n\n"]

    wire, = received
    if case in {"saved", "no_source"}:
        assert wire["trajectory"] == {
            "conversation_id": 123, "source_message_id": 10 if case == "saved" else None,
        }
    else:
        assert "trajectory" not in wire
    if mode == "nl2agent":
        assert wire["agent_id"] == 201


@pytest.mark.asyncio
@pytest.mark.parametrize("metadata", [None, {}, {"source": "a2a-regression"}])
async def test_forward_agent_run_streams_body_and_closes_resources(monkeypatch, metadata):
    stream = TrackingStream([b"data: one\n\n", b"data: two\n\n"])
    captured = {}

    async def handler(request: httpx.Request):
        captured["request"] = request
        return httpx.Response(
            200,
            headers={
                "content-type": "text/event-stream",
                "cache-control": "no-cache",
                "connection": "keep-alive",
                "x-runtime": "yes",
            },
            stream=stream,
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(proxy, "RUNTIME_SERVICE_URL", "http://runtime:5014")

    def create_client(**kwargs):
        client.headers.update(kwargs["headers"])
        return client

    monkeypatch.setattr(proxy, "create_httpx_client", create_client)

    response = await proxy.forward_creator_run(
        stream_payload(
            query="hello",
            conversation_id=123,
            agent_id=7,
            metadata=metadata,
            minio_files=[
                {
                    "object_name": "attachments/user-a/report.pdf",
                    "presigned_url": "http://minio/report.pdf",
                }
            ],
        ),
        user_id="user-a",
        tenant_id="tenant-a",
    )
    chunks = [chunk async for chunk in response.body_iterator]

    request = captured["request"]
    assert str(request.url) == (
        "http://runtime:5014/api/internal/agentos/v1/agent/run-ephemeral"
    )
    token = request.headers["authorization"].removeprefix("Bearer ")
    assert verify_call(token, AgentOperation.RUN_EPHEMERAL, request.content) == ServicePrincipal("user-a", "tenant-a")
    request_payload = json.loads(request.content)
    assert request_payload["resource"]["agent_id"] == 7
    assert request_payload["runtime_metadata"] == (metadata or {})
    assert PreparedEphemeralRun.model_validate(request_payload).runtime_metadata == (metadata or {})
    assert request_payload["input"]["attachment_refs"] == [
        {"name": "report.pdf", "url": "s3://attachments/user-a/report.pdf", "presign": False},
    ]
    assert chunks == [b"data: one\n\n", b"data: two\n\n"]
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-runtime"] == "yes"
    assert "connection" not in response.headers
    assert stream.closed is True
    assert client.is_closed is True


@pytest.mark.asyncio
async def test_forward_agent_run_maps_timeout(monkeypatch):
    async def handler(request: httpx.Request):
        raise httpx.ReadTimeout("timed out", request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(proxy, "create_httpx_client", lambda **_: client)

    with pytest.raises(RuntimeServiceTimeoutError):
        await proxy.forward_creator_run(
            stream_payload(query="hello"),
            user_id="user-a",
            tenant_id="tenant-a",
        )
    assert client.is_closed is True


@pytest.mark.asyncio
async def test_forward_agent_run_maps_request_error(monkeypatch):
    async def handler(request: httpx.Request):
        raise httpx.ConnectError("connection failed", request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(proxy, "create_httpx_client", lambda **_: client)

    with pytest.raises(RuntimeServiceUnavailableError, match="unavailable"):
        await proxy.forward_creator_run(
            stream_payload(query="hello"),
            user_id="user-a",
            tenant_id="tenant-a",
        )
    assert client.is_closed is True


@pytest.mark.asyncio
async def test_forward_agent_run_closes_client_on_unexpected_error(monkeypatch):
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: None))
    monkeypatch.setattr(proxy, "create_httpx_client", lambda **_: client)

    async def raise_unexpected(*args, **kwargs):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(client, "send", raise_unexpected)

    with pytest.raises(RuntimeError, match="unexpected"):
        await proxy.forward_creator_run(
            stream_payload(query="hello"),
            user_id="user-a",
            tenant_id="tenant-a",
        )
    assert client.is_closed is True


@pytest.mark.asyncio
async def test_forward_agent_run_preserves_upstream_error(monkeypatch):
    async def handler(request: httpx.Request):
        return httpx.Response(
            422,
            headers={"content-type": "application/json"},
            stream=TrackingStream([b'{"message":"invalid"}']),
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(proxy, "create_httpx_client", lambda **_: client)

    response = await proxy.forward_creator_run(
        stream_payload(query="hello"),
        user_id="user-a",
        tenant_id="tenant-a",
    )
    chunks = [chunk async for chunk in response.body_iterator]

    assert response.status_code == 422
    assert response.headers["content-type"] == "application/json"
    assert b"".join(chunks) == b'{"message":"invalid"}'
    assert client.is_closed is True


@pytest.mark.asyncio
async def test_forward_agent_run_closes_upstream_when_consumer_stops(monkeypatch):
    stream = TrackingStream([b"data: one\n\n", b"data: two\n\n"])

    async def handler(request: httpx.Request):
        return httpx.Response(200, stream=stream)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(proxy, "create_httpx_client", lambda **_: client)

    response = await proxy.forward_creator_run(
        stream_payload(query="hello"),
        user_id="user-a",
        tenant_id="tenant-a",
    )
    iterator = response.body_iterator
    assert await anext(iterator) == b"data: one\n\n"
    await iterator.aclose()

    assert stream.closed is True
    assert client.is_closed is True


@pytest.mark.asyncio
async def test_agentos_stream_can_be_closed_before_reading(monkeypatch):
    from agentos.protocol import AgentResume

    stream = TrackingStream([b"data: one\n\n"])

    async def handler(_request):
        return httpx.Response(410, stream=stream)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(proxy, "create_httpx_client", lambda **_: client)
    response = await proxy._agentos_client().resume(AgentResume(conversation_id=42, run_id="a" * 32), "user-a", "tenant-a")
    assert not stream.closed and not client.is_closed

    await response.background()

    assert stream.closed and client.is_closed


@pytest.mark.asyncio
async def test_forward_agent_stop_returns_json(monkeypatch):
    captured = []

    async def handler(request: httpx.Request):
        captured.append(request)
        if request.url.path == f"/api{AgentOperation.ACTIVE.value}":
            return httpx.Response(200, json={"run_id": None})
        return httpx.Response(200, json={"message": "stopped"})

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(proxy, "RUNTIME_SERVICE_URL", "http://runtime:5014")
    monkeypatch.setattr(
        proxy,
        "create_httpx_client",
        lambda **_: httpx.AsyncClient(transport=transport),
    )

    result = await proxy.forward_agent_stop(123, "user-a", "tenant-a")

    assert result["already_stopped"] is True
    active, = captured
    assert active.url.path == f"/api{AgentOperation.ACTIVE.value}"
    assert json.loads(active.content) == {"conversation_id": 123}


@pytest.fixture
def no_active_northbound_run(monkeypatch):
    monkeypatch.setattr(proxy.AgentOSClient, "find_active_run", AsyncMock(return_value="a" * 32))


@pytest.mark.asyncio
async def test_forward_agent_stop_preserves_upstream_error(monkeypatch, no_active_northbound_run):
    async def handler(request: httpx.Request):
        return httpx.Response(
            403,
            headers={"content-type": "application/json", "connection": "close"},
            content=b'{"message":"forbidden"}',
        )

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        proxy,
        "create_httpx_client",
        lambda **_: httpx.AsyncClient(transport=transport),
    )

    with pytest.raises(RuntimeUpstreamError) as exc_info:
        await proxy.forward_agent_stop(123, "user-a", "tenant-a")

    assert exc_info.value.status_code == 403
    assert exc_info.value.content == b'{"message":"forbidden"}'
    assert exc_info.value.headers["content-type"] == "application/json"
    assert "connection" not in exc_info.value.headers


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("transport_error", "expected_error"),
    [
        (httpx.ReadTimeout("timed out"), RuntimeServiceTimeoutError),
        (httpx.ConnectError("connection failed"), RuntimeServiceUnavailableError),
    ],
)
async def test_forward_agent_stop_maps_transport_errors(
    monkeypatch,
    transport_error,
    expected_error,
    no_active_northbound_run,
):
    async def handler(request: httpx.Request):
        transport_error.request = request
        raise transport_error

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        proxy,
        "create_httpx_client",
        lambda **_: httpx.AsyncClient(transport=transport),
    )

    with pytest.raises(expected_error):
        await proxy.forward_agent_stop(123, "user-a", "tenant-a")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response_kwargs", "expected_message"),
    [
        ({"content": b"not-json"}, "not valid JSON"),
        ({"json": ["not", "an", "object"]}, "not a JSON object"),
    ],
)
async def test_forward_agent_stop_rejects_invalid_success_payload(
    monkeypatch,
    response_kwargs,
    expected_message,
    no_active_northbound_run,
):
    async def handler(request: httpx.Request):
        return httpx.Response(200, **response_kwargs)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        proxy,
        "create_httpx_client",
        lambda **_: httpx.AsyncClient(transport=transport),
    )

    with pytest.raises(RuntimeServiceUnavailableError, match=expected_message):
        await proxy.forward_agent_stop(123, "user-a", "tenant-a")
