# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for management.api.a2a.client runtime metadata chat flow."""
import asyncio
import sys
import types
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from fastapi.responses import JSONResponse

# =============================================================================
# Stub heavy service / auth modules BEFORE importing the app module, following
# the repository's established sys.modules pattern (see test_agent_db.py).
# The exception classes must be REAL so that `except AgentCallError` clauses
# in the app behave correctly.
# =============================================================================


class _AgentCallError(Exception):
    pass


class _AgentDiscoveryError(Exception):
    pass


client_service_mock = MagicMock()
client_service_mock.a2a_client_service = MagicMock()
client_service_mock.AgentCallError = _AgentCallError
client_service_mock.AgentDiscoveryError = _AgentDiscoveryError
sys.modules["management.services.a2a.catalog"] = client_service_mock

server_service_mock = MagicMock()
server_service_mock.a2a_server_service = MagicMock()
sys.modules["management.services.a2a.service"] = server_service_mock

sys.modules["management.db.a2a.repository"] = MagicMock()

auth_utils_mock = MagicMock()
auth_utils_mock.get_current_user_info = MagicMock(return_value=("user_1", "tenant_1", None))
sys.modules["permission.authentication.session"] = auth_utils_mock
sys.modules["permission.authentication.session"] = auth_utils_mock

from agentos.errors import RuntimeMetadataValidationCode
from contracts.errors.exceptions import AppException
from agentos.errors import RuntimeMetadataValidationError

from management.api.a2a.client import router

app = FastAPI()
app.include_router(router)

@app.exception_handler(AppException)
async def _app_exception_handler(_request, exc):
    return JSONResponse(
        status_code=exc.http_status,
        content=exc.to_dict(),
    )

client = TestClient(app)

CHAT_URL = "/a2a/client/agents/7/chat"


@pytest.mark.parametrize("connection_error", [True, False])
def test_nacos_connection_does_not_disclose_exceptions(connection_error, caplog):
    from management.services.a2a.nacos import NacosConnectionError

    error = NacosConnectionError if connection_error else RuntimeError
    with patch("management.services.a2a.nacos.NacosClient", side_effect=error("private-server-details")):
        response = client.post("/a2a/client/nacos-configs/test-connection", json={"nacos_addr": "http://nacos"})

    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert response.json()["data"]["success"] is False
    assert "private-server-details" not in response.text
    assert "private-server-details" not in caplog.text


@pytest.mark.parametrize("status", [200, 500])
def test_nacos_connection_does_not_relay_upstream_errors(status):
    upstream = MagicMock(status=status)
    upstream.json = AsyncMock(return_value={"code": 1, "message": "private-server-details"})
    upstream.text = AsyncMock(return_value="private-server-details")
    session = MagicMock()
    session.get.return_value.__aenter__.return_value = upstream
    with patch("management.services.a2a.nacos.NacosClient._get_session", return_value=session):
        response = client.post("/a2a/client/nacos-configs/test-connection", json={"nacos_addr": "http://nacos"})

    assert response.status_code == 200
    assert response.json()["data"]["success"] is False
    session.get.assert_called_once()
    assert "private-server-details" not in response.text


@pytest.mark.parametrize("value", [True, False])
def test_url_discovery_forwards_ssl_preference(value):
    target = "management.api.a2a.client.a2a_client_service.discover_from_url"
    with patch(target, new=AsyncMock(return_value={"id": 1})) as operation:
        response = client.post("/a2a/client/discover/url", json={"url": "https://peer/card", "ssl_verify": value})
    assert response.status_code == 200
    assert operation.await_args.kwargs["ssl_verify"] is value


def test_url_discovery_defaults_verification_and_rejects_null():
    target = "management.api.a2a.client.a2a_client_service.discover_from_url"
    with patch(target, new=AsyncMock(return_value={"id": 1})) as operation:
        assert client.post("/a2a/client/discover/url", json={"url": "https://peer/card"}).status_code == 200
        assert operation.await_args.kwargs["ssl_verify"] is True
        response = client.post("/a2a/client/discover/url", json={"url": "https://peer/card", "ssl_verify": None})
    assert response.status_code == 422
    assert operation.await_count == 1


@pytest.fixture(autouse=True)
def _patch_auth():
    """Stub identity resolution so tests focus on the chat endpoint logic."""
    with patch("management.api.a2a.client.get_current_user_info", return_value=("user_1", "tenant_1", None)):
        yield


@pytest.fixture(autouse=True)
def _mock_call_agent():
    """Default successful external agent call."""
    with patch(
        "management.api.a2a.client.a2a_client_service.call_agent",
        new=AsyncMock(return_value={"reply": "hello"}),
    ) as mock_call:
        yield mock_call


def _chat(payload=None, **kwargs):
    return client.post(
        CHAT_URL,
        json={"message": "hello", **(payload or {})},
        **kwargs,
    )


# =============================================================================
# Runtime metadata: validation pass / fail paths
# =============================================================================

def test_chat_without_metadata_omits_metadata_key(_mock_call_agent):
    """metadata=None must skip validation and omit the message metadata key."""
    resp = _chat()
    assert resp.status_code == 200

    called = _mock_call_agent.await_args
    assert called is not None
    message = called.kwargs["message"]
    assert "metadata" not in message
    assert _mock_call_agent.await_args.kwargs["external_agent_id"] == 7
    assert _mock_call_agent.await_args.kwargs["tenant_id"] == "tenant_1"


def test_chat_with_metadata_embeds_metadata(_mock_call_agent):
    """Valid metadata must be embedded into the A2A message and forwarded."""
    metadata = {"session_id": "s-1", "language": "zh"}
    resp = _chat({"metadata": metadata})
    assert resp.status_code == 200
    assert resp.json() == {"status": "success", "data": {"reply": "hello"}}

    message = _mock_call_agent.await_args.kwargs["message"]
    assert message["metadata"] == metadata


def test_chat_metadata_too_large_returns_413(_mock_call_agent):
    """METADATA_TOO_LARGE validation errors map to HTTP 413."""
    with patch(
        "management.api.a2a.client.validate_runtime_metadata",
        side_effect=RuntimeMetadataValidationError(
            RuntimeMetadataValidationCode.METADATA_TOO_LARGE,
            "too large",
        ),
    ):
        resp = _chat({"metadata": {"big": "x"}})
    assert resp.status_code == 413
    _mock_call_agent.assert_not_awaited()
    assert resp.json()["code"] == "010107"
    assert resp.json()["message"] == "Runtime metadata exceeds the maximum allowed size."
    assert resp.json()["details"] == {"reason": "METADATA_TOO_LARGE"}


def test_chat_metadata_invalid_returns_422(_mock_call_agent):
    """Other validation errors map to HTTP 422."""
    with patch(
        "management.api.a2a.client.validate_runtime_metadata",
        side_effect=RuntimeMetadataValidationError(
            RuntimeMetadataValidationCode.INVALID_METADATA_TYPE,
            "must be object",
        ),
    ):
        resp = _chat({"metadata": {"invalid": "value"}})
    assert resp.status_code == 422
    _mock_call_agent.assert_not_awaited()
    assert resp.json()["code"] == "010106"
    assert resp.json()["message"] == "Runtime metadata is invalid."
    assert resp.json()["details"] == {"reason": "INVALID_METADATA_TYPE"}


def test_chat_metadata_real_validator_too_large_returns_413(_mock_call_agent):
    """A genuinely oversized payload is rejected by the real validator as 413."""
    oversized = {"payload": "x" * (64 * 1024 + 1)}
    resp = _chat({"metadata": oversized})
    assert resp.status_code == 413
    _mock_call_agent.assert_not_awaited()


def test_chat_metadata_real_validator_invalid_type_returns_422(_mock_call_agent):
    """A non-object metadata payload is rejected by the real validator as 422."""
    resp = _chat({"metadata": ["not", "an", "object"]})
    assert resp.status_code == 422
    _mock_call_agent.assert_not_awaited()


# =============================================================================
# Pre-existing chat flow behavior (regression guards)
# =============================================================================

def test_chat_empty_message_returns_400():
    """Empty or whitespace-only messages must be rejected."""
    resp = _chat({"message": "   "})
    assert resp.status_code == 400


def test_chat_agent_call_error_returns_400():
    """AgentCallError is mapped to HTTP 400."""
    with patch(
        "management.api.a2a.client.a2a_client_service.call_agent",
        new=AsyncMock(side_effect=_AgentCallError("boom")),
    ):
        resp = _chat()
    assert resp.status_code == 400


def test_chat_agent_discovery_error_returns_404():
    """AgentDiscoveryError is mapped to HTTP 404."""
    with patch(
        "management.api.a2a.client.a2a_client_service.call_agent",
        new=AsyncMock(side_effect=_AgentDiscoveryError("not found")),
    ):
        resp = _chat()
    assert resp.status_code == 404


def test_chat_generic_error_returns_500():
    """Unexpected errors are mapped to HTTP 500."""
    with patch(
        "management.api.a2a.client.a2a_client_service.call_agent",
        new=AsyncMock(side_effect=RuntimeError("unexpected")),
    ):
        resp = _chat()
    assert resp.status_code == 500


@pytest.mark.parametrize("mode,payload", [
    ("url", {"url": "https://example.com/card"}),
    ("nacos", {"nacos_config_id": "config", "agent_names": ["Agent"]}),
])
def test_discovery_deadline_cancels_service_and_allows_retry(mode, payload):
    """Exercise real cancellation, HTTP error mapping and subsequent success."""
    canceled = []

    async def pending(**kwargs):
        try:
            await asyncio.Event().wait()
        finally:
            canceled.append(True)

    target = f"management.api.a2a.client.a2a_client_service.discover_from_{mode}"
    with patch("management.api.a2a.client.AGENT_CARD_TIMEOUT", 0.01), patch(target, new=AsyncMock(side_effect=pending)):
        response = client.post(f"/a2a/client/discover/{mode}", json=payload)
    assert response.status_code == 504
    assert "timed out after 10 seconds" in response.json()["detail"]
    assert "retry" in response.json()["detail"]
    assert canceled == [True]

    data = {"id": 1} if mode == "url" else [{"id": 1}]
    with patch(target, new=AsyncMock(return_value=data)) as operation:
        response = client.post(f"/a2a/client/discover/{mode}", json=payload)
    assert response.status_code == 200
    assert response.json() == {"status": "success", "data": data}
    assert operation.await_args.kwargs["tenant_id"] == "tenant_1"


@pytest.mark.parametrize("mode,payload", [
    ("url", {"url": "https://example.com/card"}),
    ("nacos", {"nacos_config_id": "config", "agent_names": ["Agent"]}),
])
@pytest.mark.parametrize("failure,status,detail", [
    (_AgentDiscoveryError("Invalid Agent Card"), 400, "Invalid Agent Card"),
    (RuntimeError("internal"), 500, None),
])
def test_discovery_retains_ordinary_failures(mode, payload, failure, status, detail):
    target = f"management.api.a2a.client.a2a_client_service.discover_from_{mode}"
    with patch(target, new=AsyncMock(side_effect=failure)):
        response = client.post(f"/a2a/client/discover/{mode}", json=payload)
    assert response.status_code == status
    if detail:
        assert response.json()["detail"] == detail
    else:
        assert "internal" not in response.json()["detail"]
