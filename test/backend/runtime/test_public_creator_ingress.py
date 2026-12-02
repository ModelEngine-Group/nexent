# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import StreamingResponse

from contracts.agent import NL2AgentRunRequest, NL2SkillRunRequest
from contracts.agentos import PreparedAgentCreatorRun, PreparedSkillCreatorRun
from contracts.constants import environment
from gateway.identity.downstream import IDENTITY_HEADER, sign_identity
from gateway.identity.middleware import GatewayIdentityMiddleware
from infrastructure.agentos_client import AgentOSClient
from infrastructure.agentos_identity import ServicePrincipal
from management.api.agent import creator_ingress as management_ingress
from runtime.agentos import creator_ingress as driver
from runtime.api import creator_ingress as public_ingress

ACTOR = ServicePrincipal("actor", "tenant")
RUN_ID = "a" * 32


class _Bus:
    def __init__(self):
        self.prepared = asyncio.Queue()
        self.frames = asyncio.Queue()
        self.closed = False

    async def mark_writer(self, *, preparing=False):
        pass

    async def publish_plan(self, snapshot):
        await self.prepared.put(snapshot)

    async def wait_for_plan(self):
        return await self.prepared.get()

    async def publish(self, frame):
        await self.frames.put(frame)

    async def read_observer(self):
        while frame := await self.frames.get():
            yield frame

    async def stop(self):
        self.closed = True

    async def is_closed(self):
        return self.closed


@pytest.mark.parametrize("kind,resume", [("agent", False), ("skill", False), ("agent", True), ("skill", True)])
def test_public_creator_opens_model_only_in_runtime(monkeypatch, mocker, kind, resume):
    monkeypatch.setattr(environment, "JWT_SECRET", "creator-ingress-test")
    management = FastAPI(root_path="/api")
    management.include_router(management_ingress.router)
    runtime = FastAPI(root_path="/api")
    runtime.include_router(public_ingress.router)
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)

    manager = AgentOSClient(
        "http://management", lambda **options: httpx.AsyncClient(transport=httpx.ASGITransport(app=management), **options),
    )
    monkeypatch.setattr(public_ingress, "_management_client", lambda: manager)

    async def inline(_task, fn, *args, **_kwargs):
        return fn(*args)

    monkeypatch.setattr(management_ingress, "run_blocking", inline)
    membership = mocker.patch.object(management_ingress, "get_user_tenant_in_tenant", return_value={"user_roles": ["ADMIN"]})
    permission = mocker.patch.object(management_ingress, "has_permission", return_value=True)
    slots = {}

    @asynccontextmanager
    async def bus(bridge_id, actor):
        assert actor == ACTOR
        if bridge_id not in slots:
            slots[bridge_id] = _Bus()
        yield slots[bridge_id]

    for module in (management_ingress, public_ingress, driver):
        monkeypatch.setattr(module, "creator_stream_bus", bus)
    common = {
        "run_id": RUN_ID, "language": "en", "input": {"query": "hello"},
        "model": {"model_id": 5, "alias": "model", "revision": "rev"},
        "input_budget": 512, "context_window_tokens": 1024,
    }
    if kind == "agent":
        schema = NL2AgentRunRequest
        snapshot = PreparedAgentCreatorRun(mode="nl2agent", agent_id=11, bound_resources="None", **common)
        path = "/api/agent/nl2agent/run"
    else:
        schema = NL2SkillRunRequest
        snapshot = PreparedSkillCreatorRun(mode="nl2skill", **common)
        path = "/api/skills/nl2skill/run"

    async def events():
        yield b'data: {"type":"text","content":"observed"}\n\n'
        yield b'event: agentos_execution_complete\ndata: {}\n\n'

    cleanup = []

    @asynccontextmanager
    async def consume():
        try:
            yield
        finally:
            cleanup.append("closed")

    runtime_source = StreamingResponse(events(), media_type="text/event-stream")
    runtime_source.consume = consume
    run = AsyncMock(return_value=runtime_source)
    monkeypatch.setattr(driver, "open_ephemeral_run", run)
    handoff = []

    async def project(creation, actor, language, *, resume, open_response):
        assert (creation.query, actor, language) == ("hello", ACTOR, "en")
        handoff.append(resume)
        if resume:
            iterator = events()
        else:
            raw = await open_response(snapshot, actor.user_id, actor.tenant_id)
            iterator = raw.body_iterator
        return StreamingResponse(iterator, media_type="text/event-stream", headers={"run_id": RUN_ID})

    monkeypatch.setitem(management_ingress.CREATOR_APIS, kind, (schema, project))
    query = b"resume=true" if resume else b""
    url = f"{path}?{query.decode()}" if query else path
    identity = {"kind": "session", "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id, "language": "en"}
    with TestClient(runtime) as client:
        headers = {IDENTITY_HEADER: sign_identity(identity, "runtime", "POST", path, query)}
        response = client.post(url, json={"query": "hello"}, headers=headers)
    assert response.status_code == 200
    assert response.headers["run_id"] == RUN_ID
    assert "observed" in response.text
    assert handoff == [resume]
    membership.assert_called_once_with("actor", "tenant")
    permission.assert_called_once_with(("ADMIN",), f"{kind}:create")
    if resume:
        run.assert_not_awaited()
        assert not slots
    else:
        run.assert_awaited_once_with(None, snapshot, ACTOR, watch_disconnect=False)
        assert cleanup == ["closed"]
