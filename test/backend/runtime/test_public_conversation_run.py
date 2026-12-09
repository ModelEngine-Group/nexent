# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from nexent.core.models.capacity_resolver import ProviderCapabilityUnknown
from starlette.responses import JSONResponse

from contracts.agentos import AgentLegacyResume, AgentResume
from contracts.constants import environment
from contracts.errors.exceptions import (
    AgentNotFoundError, ForbiddenError, RuntimeServiceTimeoutError, RuntimeServiceUnavailableError,
    RuntimeUpstreamError, SnapshotCompilationError, UnknownMCPArgumentOverrideError, ValidationError,
)
from gateway.identity.downstream import IDENTITY_HEADER, sign_identity
from gateway.identity.middleware import GatewayIdentityMiddleware
from infrastructure.agentos_identity import ServicePrincipal
from runtime.agentos import debug_preparation
from runtime.api import conversation_run

RUN_ID = "a" * 32
ACTOR = ServicePrincipal("actor", "tenant")
PATH = "/api/agent/run"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(environment, "JWT_SECRET", "runtime-public-conversation-test")
    monkeypatch.setattr(conversation_run, "ENABLE_AGENT_WORKBENCH", True)
    app = FastAPI()
    app.include_router(conversation_run.router, prefix="/api")
    app.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)
    return TestClient(app)


def call(client, body, query="", *, audience="runtime", **headers):
    claims = {"user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id, "kind": "session"}
    signature = sign_identity(claims, audience, "POST", PATH, query.encode())
    return client.post(PATH + ("?" + query if query else ""), json=body, headers={IDENTITY_HEADER: signature, **headers})


def test_runtime_accepts_only_the_signed_runtime_audience(client, monkeypatch):
    dispatch = AsyncMock()
    monkeypatch.setattr(conversation_run, "open_conversation", dispatch)

    assert client.post(PATH, json={"agent_id": 1, "query": "hello"}).status_code == 401
    assert call(client, {"agent_id": 1, "query": "hello"}, audience="management").status_code == 401
    dispatch.assert_not_awaited()


def test_runtime_starts_a_public_turn_with_identity_and_request_context(client, monkeypatch):
    dispatch = AsyncMock(return_value=JSONResponse({"admitted": True}, headers={"run_id": RUN_ID}))
    monkeypatch.setattr(conversation_run, "open_conversation", dispatch)

    response = call(client, {"agent_id": 7, "query": "hello"}, **{
        "Idempotency-Key": "submit-once", "Cookie": "NEXT_LOCALE=en", "X-User-Timezone": "Asia/Shanghai",
    })

    assert response.status_code == 200
    assert response.headers["run_id"] == RUN_ID
    payload, actor = dispatch.await_args.args
    assert actor == ACTOR
    assert payload.request["agent_id"] == 7
    assert payload.metrics_started_ns > 0
    assert (payload.idempotency_key, payload.language, payload.timezone) == ("submit-once", "en", "Asia/Shanghai")


def test_runtime_resumes_by_exact_run_and_cursor(client, monkeypatch):
    dispatch = AsyncMock(return_value=JSONResponse({"resumed": True}))
    monkeypatch.setattr(conversation_run, "resume_conversation", dispatch)
    cursor = f"{RUN_ID}:12"
    query = f"resume=true&run_id={RUN_ID}&after_event_id={RUN_ID}%3A12"

    response = call(client, {"conversation_id": 42, "query": ""}, query)

    assert response.status_code == 200
    dispatch.assert_awaited_once_with(AgentResume(conversation_id=42, run_id=RUN_ID, after_event_id=cursor), ACTOR)


def test_runtime_preserves_cursorless_and_debug_dispatch(client, monkeypatch):
    cursorless = AsyncMock(return_value=JSONResponse({"resumed": True}))
    debug = AsyncMock(return_value=JSONResponse({"debug": True}))
    monkeypatch.setattr(conversation_run, "resume_cursorless_conversation", cursorless)
    monkeypatch.setattr(conversation_run, "open_debug_conversation", debug)

    assert call(client, {"conversation_id": 42, "query": ""}, "resume=true").status_code == 200
    assert call(client, {"conversation_id": 42, "query": "debug", "is_debug": True}).status_code == 200
    assert call(client, {"conversation_id": 42, "query": "debug", "is_debug": True},
                **{"Idempotency-Key": "not-debug"}).status_code == 422
    cursorless.assert_awaited_once_with(AgentLegacyResume(conversation_id=42), ACTOR)
    debug.assert_awaited_once()
    assert debug.await_args.args[-1] == 42


@pytest.mark.parametrize(("query", "body", "expected"), [
    (f"run_id={RUN_ID}", {"conversation_id": 42, "query": ""}, "AGENTOS_INVALID_RESUME_REQUEST"),
    ("resume=true", {"query": ""}, "AGENTOS_INVALID_RESUME_REQUEST"),
    ("", {"query": "hello", "conversation_id": 42, "entrypoint": "workbench"}, "WORKBENCH_DISABLED"),
])
def test_invalid_or_disabled_resume_and_workbench_requests_do_not_dispatch(client, mocker, query, body, expected):
    mocker.patch.object(conversation_run, "ENABLE_AGENT_WORKBENCH", False)
    start = mocker.patch.object(conversation_run, "open_conversation")
    replay = mocker.patch.object(conversation_run, "resume_conversation")
    legacy = mocker.patch.object(conversation_run, "resume_cursorless_conversation")

    response = call(client, body, query)

    assert response.status_code == (404 if expected == "WORKBENCH_DISABLED" else 422)
    assert response.json()["detail"]["code"] == expected
    start.assert_not_awaited()
    replay.assert_not_awaited()
    legacy.assert_not_awaited()


@pytest.mark.parametrize(("failure", "status", "detail"), [
    (ForbiddenError("forbidden"), 403, "forbidden"),
    (ValidationError("invalid"), 422, "invalid"),
    (ProviderCapabilityUnknown("private provider metadata"), 422, {"code": "model_capacity_not_configured"}),
    (RuntimeServiceTimeoutError("offline"), 504, "Management service timed out"),
    (RuntimeServiceUnavailableError("offline"), 503, "Conversation service is unavailable"),
    (RuntimeUpstreamError(401, b"internal authorization", {}), 503, "Conversation service is unavailable"),
    (RuntimeUpstreamError(409, b'{"detail":"conflict"}', {"X-Stream-Status": "conflict"}), 409, "conflict"),
])
def test_public_run_sanitizes_service_errors_but_preserves_business_conflict(client, mocker, failure, status, detail):
    start = mocker.patch.object(conversation_run, "open_conversation", side_effect=failure)

    response = call(client, {"agent_id": 7, "query": "hello"}, **{"X-User-Timezone": "t" * 129})

    assert response.status_code == status
    assert response.json()["detail"] == detail
    assert start.await_args.args[0].timezone is None
    if status == 409:
        assert response.headers["x-stream-status"] == "conflict"


def test_runtime_returns_the_public_error_for_a_missing_agent(client, mocker):
    mocker.patch.object(conversation_run, "open_conversation", side_effect=AgentNotFoundError("absent"))

    response = call(client, {"agent_id": 7, "query": "hello"}, **{"x-request-id": "absent-agent"})

    assert response.status_code == 404
    assert response.json() == {
        "code": "NOT_FOUND", "message": "Resource not found", "status": 404, "requestId": "absent-agent",
    }


def test_runtime_debug_rejects_an_unknown_mcp_override_as_a_bad_request(client, mocker):
    async def fail_snapshot(*args, **kwargs):
        cause = UnknownMCPArgumentOverrideError("Unknown MCP argument override")
        raise SnapshotCompilationError("resource", cause) from cause

    mocker.patch.object(debug_preparation, "run_blocking", side_effect=fail_snapshot)

    response = call(client, {"agent_id": 7, "query": "hello", "is_debug": True})

    assert response.status_code == 400
    assert response.json() == {"detail": "Unknown MCP argument override"}
