# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse

from contracts.agentos import AgentLegacyResume, AgentResume
from contracts.constants import environment
from gateway.identity.downstream import IDENTITY_HEADER, sign_identity
from gateway.identity.middleware import GatewayIdentityMiddleware
from infrastructure.agentos_identity import ServicePrincipal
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
