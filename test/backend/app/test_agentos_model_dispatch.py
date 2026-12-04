# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""AgentOS model dispatch masks provider failures and logs safe diagnostics."""

import logging
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI

from contracts.agentos import ChatInvocation, ChatMessage
from contracts.constants import environment
from contracts.errors.exceptions import RuntimeUpstreamError
from infrastructure.agentos_client import AgentOSClient
from runtime.agentos.middleware import AgentOSMiddleware
from runtime.agentos.model import create_model_router


@pytest.fixture
def app_factory(monkeypatch):
    monkeypatch.setattr(environment, "JWT_SECRET", "isolated-agentos-model-dispatch-key")

    def _build(service):
        app = FastAPI(root_path="/api")
        app.add_middleware(AgentOSMiddleware)
        app.include_router(create_model_router(service))
        return app

    return _build


def _client(app):
    return AgentOSClient("http://runtime", lambda **kwargs: httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), **kwargs,
    ))


@pytest.mark.asyncio
async def test_invoke_failure_returns_masked_502_and_logs_context(app_factory, caplog):
    service = MagicMock()
    service.invoke = AsyncMock(side_effect=ValueError("provider exploded"))
    app = app_factory(service)
    payload = ChatInvocation(model_id=99, input=[ChatMessage(role="user", content="hi")])
    with caplog.at_level(logging.WARNING, logger="runtime.agentos.model"):
        with pytest.raises(RuntimeUpstreamError) as error:
            await _client(app).invoke_model(payload, "owner", "tenant")
    # The wire contract stays masked: fixed code, fixed status, no detail.
    assert error.value.status_code == 502
    assert error.value.content == b'{"code":"MODEL_REQUEST_FAILED"}'
    # The server log carries the routing context support needs to localize.
    assert any(
        "AgentOS model request failed" in record.getMessage()
        and "operation=" in record.getMessage()
        and "model_id=99" in record.getMessage()
        and "tenant=tenant" in record.getMessage()
        and "error_type=ValueError" in record.getMessage()
        and "provider exploded" in record.getMessage()
        for record in caplog.records
    )


@pytest.mark.asyncio
async def test_invoke_failure_redacts_provider_credentials_in_log(app_factory, caplog):
    provider_request = httpx.Request(
        "POST",
        "https://provider.invalid/v1/chat/completions",
        headers={"Authorization": "Bearer sk-live-secret123"},
    )
    failure = httpx.ConnectError(
        "failed to connect with Bearer sk-live-secret123", request=provider_request
    )
    service = MagicMock()
    service.invoke = AsyncMock(side_effect=failure)
    app = app_factory(service)
    payload = ChatInvocation(model_id=99, input=[ChatMessage(role="user", content="hi")])
    with caplog.at_level(logging.WARNING, logger="runtime.agentos.model"):
        with pytest.raises(RuntimeUpstreamError) as error:
            await _client(app).invoke_model(payload, "owner", "tenant")
    assert error.value.status_code == 502
    assert b"sk-live-secret123" not in error.value.content
    combined = "\n".join(record.getMessage() for record in caplog.records)
    assert "error_type=ConnectError" in combined
    assert "sk-live-secret123" not in combined
    assert "[redacted]" in combined


@pytest.mark.asyncio
async def test_get_failure_logs_operation_and_model_id(app_factory, caplog):
    service = MagicMock()
    service.get = AsyncMock(side_effect=ValueError("metadata lookup exploded"))
    app = app_factory(service)
    with caplog.at_level(logging.WARNING, logger="runtime.agentos.model"):
        with pytest.raises(RuntimeUpstreamError) as error:
            await _client(app).get_model(99, "owner", "tenant")
    assert error.value.status_code == 502
    combined = "\n".join(record.getMessage() for record in caplog.records)
    assert "model/get" in combined
    assert "model_id=99" in combined
    assert "tenant=tenant" in combined
