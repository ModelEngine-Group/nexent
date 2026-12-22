# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadQueueTimedOut
from nexent.core.models.capacity_resolver import ProviderCapabilityUnknown
from starlette.responses import JSONResponse

from agentos.protocol import AgentLegacyResume, AgentResume
from contracts.constants import environment
from contracts.errors.exceptions import (
    AgentNotFoundError,
    ForbiddenError,
    SnapshotCompilationError,
    UnknownMCPArgumentOverrideError,
    ValidationError,
)
from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from permission.identity.downstream import IDENTITY_HEADER, sign_identity
from permission.identity.middleware import GatewayIdentityMiddleware
from agentos.identity import ServicePrincipal
from runtime.agentos.debug import preparation as debug_preparation
from runtime.api.agent import conversation as conversation_run

RUN_ID = "a" * 32
ACTOR = ServicePrincipal("actor", "tenant")
PATH = "/api/agent/run"
FIRST_KEY = "first-" + "4" * 32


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


@pytest.mark.parametrize(("failure", "code", "message", "retry_after"), [
    (ThreadCapacityExceeded("agent-run", 16, 8), "THREAD_POOL_CAPACITY_FULL", "The thread pool is at capacity.", "1"),
    (ThreadQueueTimedOut("agent-run", 2.5), "THREAD_POOL_QUEUE_TIMEOUT", "Thread pool queue wait timed out.", "3"),
])
def test_runtime_returns_retryable_thread_pool_errors(client, mocker, failure, code, message, retry_after):
    dispatch = mocker.patch.object(conversation_run, "open_conversation", side_effect=failure)

    response = call(client, {"agent_id": 7, "query": "hello"})

    assert response.status_code == 429
    assert response.headers["retry-after"] == retry_after
    assert response.json() == {"code": code, "message": message, "retryable": True}
    dispatch.assert_awaited_once()
    assert dispatch.await_args.args[1] == ACTOR


def test_first_submission_key_routes_to_the_durable_first_turn(client, mocker):
    first = mocker.patch.object(
        conversation_run, "open_first_conversation",
        return_value=JSONResponse({"accepted": True}, headers={"conversation_id": "42"}),
    )
    normal = mocker.patch.object(conversation_run, "open_conversation")

    response = call(client, {"agent_id": 7, "query": "first question"}, **{"Idempotency-Key": FIRST_KEY})

    assert response.status_code == 200
    assert response.headers["conversation_id"] == "42"
    first.assert_awaited_once()
    payload, request, actor = first.await_args.args
    assert payload.metrics_started_ns > 0
    assert (payload.idempotency_key, request.query, request.conversation_id, actor) == (
        FIRST_KEY, "first question", None, ACTOR,
    )
    normal.assert_not_awaited()


@pytest.mark.parametrize("key", [FIRST_KEY, "turn-" + "d" * 32])
@pytest.mark.parametrize("title", [None, "Recovered title"])
def test_submission_receipt_returns_only_public_fields(client, mocker, title, key):
    receipt = {"conversation_id": 42, "run_id": RUN_ID, "status": "admitted"}
    if title is not None:
        receipt["title"] = title
    status = mocker.patch.object(conversation_run, "first_submission_status", return_value={
        **receipt, "opening_events": ["private event"], "user_message_id": 17,
    })
    path = PATH + "/submission"
    claims = {"user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id, "kind": "session"}
    signature = sign_identity(claims, "runtime", "GET", path, b"")

    response = client.get(path, headers={IDENTITY_HEADER: signature, "Idempotency-Key": key})

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == receipt
    status.assert_awaited_once_with(ACTOR, key)


@pytest.mark.parametrize(("state", "saved", "code", "expected"), [
    ("stopped", True, "model_unavailable", {"configuration_saved": True}),
    ("failed", True, None, {"configuration_saved": True}),
    ("failed", True, "model_unavailable", {"configuration_saved": True, "error_code": "model_unavailable"}),
    ("failed", False, "model_unavailable", {"error_code": "model_unavailable"}),
    ("queued", True, None, {}),
    ("admitted", True, None, {}),
])
def test_first_receipt_exposes_only_applicable_terminal_fields(client, mocker, state, saved, code, expected):
    receipt = {"conversation_id": 42, "run_id": RUN_ID, "status": state}
    mocker.patch.object(conversation_run, "first_submission_status", return_value={
        **receipt, "configuration_saved": saved, "error_code": code, "opening_events": ["private"],
    })
    path = PATH + "/submission"
    claims = {"user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id, "kind": "session"}
    signature = sign_identity(claims, "runtime", "GET", path, b"")
    response = client.get(path, headers={IDENTITY_HEADER: signature, "Idempotency-Key": FIRST_KEY})
    assert response.status_code == 200
    assert response.json() == {**receipt, **expected}


@pytest.mark.parametrize(("kind", "key", "expected"), [
    (None, FIRST_KEY, 401),
    ("api_key", FIRST_KEY, 401),
    ("session", "submit-once", 404),
    ("session", "turn-invalid", 404),
])
def test_first_receipt_rejects_unauthorized_clients_and_other_keys(client, mocker, kind, key, expected):
    status = mocker.patch.object(conversation_run, "first_submission_status")
    path = PATH + "/submission"
    headers = {"Idempotency-Key": key}
    if kind is not None:
        claims = {"user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id, "kind": kind}
        headers[IDENTITY_HEADER] = sign_identity(claims, "runtime", "GET", path, b"")

    response = client.get(path, headers=headers)

    assert response.status_code == expected
    if expected == 404:
        assert response.json() == {"detail": {"code": "AGENTOS_SUBMISSION_NOT_FOUND"}}
    status.assert_not_awaited()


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
