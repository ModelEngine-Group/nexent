# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from redis.exceptions import RedisError
from starlette.responses import JSONResponse, StreamingResponse

from contracts.agent import NL2AgentRunRequest
from contracts.agentos import ManagementOperation, PreparedAgentCreatorRun, PreparedSkillCreatorRun
from contracts.constants import environment
from contracts.errors.exceptions import RuntimeServiceUnavailableError
from contracts.creator_ingress import CreatorIngressRequest
from gateway.identity.downstream import IDENTITY_HEADER, sign_identity
from gateway.identity.middleware import GatewayIdentityMiddleware
from infrastructure.agentos_client import AgentOSClient
from infrastructure.agentos_identity import ServicePrincipal, sign_call
from management.api.agent import creator_ingress as management_ingress
from runtime.agentos import creator_ingress as driver
from runtime.agentos import creator_local, creator_resume
from runtime.api import creator_ingress as public_ingress

ACTOR = ServicePrincipal("actor", "tenant")
RUN_ID = "a" * 32


@pytest.mark.parametrize("kind,path", [
    ("agent", "/api/agent/nl2agent/run"),
    ("skill", "/api/skills/nl2skill/run"),
])
def test_transient_creator_executes_without_management(mocker, monkeypatch, kind, path):
    monkeypatch.setattr(environment, "JWT_SECRET", "transient-creator-test")
    runtime = FastAPI(root_path="/api")
    runtime.include_router(public_ingress.router)
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)

    async def inline(_task, function, *args, **kwargs):
        return function(*args)

    monkeypatch.setattr(creator_local, "run_blocking", inline)
    membership = mocker.patch.object(creator_local, "may_create_resource", return_value=True)
    manager = mocker.patch.object(public_ingress, "_management_client")
    setup = {
        "run_id": RUN_ID, "language": "en", "input": {"query": "hello"},
        "model": {"model_id": 5, "alias": "model", "revision": "rev"},
        "input_budget": 512, "context_window_tokens": 1024,
    }
    if kind == "agent":
        snapshot = PreparedAgentCreatorRun(mode="nl2agent", agent_id=11, bound_resources="verified", **setup)
        mocker.patch.object(creator_local, "prepare_agent_creator_snapshot", return_value=snapshot)
        created = mocker.patch.object(creator_local, "open_nl2agent_tool_grant")
        revoked = mocker.patch.object(creator_local, "close_nl2agent_tool_grant")
    else:
        snapshot = PreparedSkillCreatorRun(mode="nl2skill", target_files=["docs/keep.md"], **setup)
        mocker.patch.object(creator_local, "prepare_skill_creator_snapshot", return_value=snapshot)

    async def events():
        yield b'data: {"type":"text","content":"observed"}\n\n'
        yield b'event: agentos_execution_complete\ndata: {}\n\n'

    @asynccontextmanager
    async def consume():
        yield

    worker = StreamingResponse(events(), media_type="text/event-stream")
    worker.consume = consume
    run = mocker.patch.object(creator_local, "open_ephemeral_run", return_value=worker)
    identity = {"kind": "session", "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id, "language": "en"}
    with TestClient(runtime) as client:
        headers = {IDENTITY_HEADER: sign_identity(identity, "runtime", "POST", path, b"")}
        response = client.post(path, json={"query": "hello", "persist_history": False}, headers=headers)
        membership.return_value = False
        forbidden = client.post(path, json={"query": "hello", "persist_history": False}, headers=headers)
    assert response.status_code == 200 and "observed" in response.text
    assert forbidden.status_code == 403
    assert "conversation_id" not in response.headers
    run.assert_awaited_once_with(None, snapshot, ACTOR, watch_disconnect=False)
    manager.assert_not_called()
    if kind == "agent":
        assert created.call_args.args[0].run_id == RUN_ID
        revoked.assert_called_once_with(RUN_ID)
    else:
        assert '"type": "target_files"' in response.text and '"type": "done"' in response.text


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


def test_public_creator_opens_model_only_in_runtime(monkeypatch, mocker):
    kind = "agent"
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
    snapshot = PreparedAgentCreatorRun(mode="nl2agent", agent_id=11, bound_resources="None", **common)
    path = "/api/agent/nl2agent/run"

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

    async def project(creation, actor, language, *, resume, open_response, apply_prompt=None):
        assert (creation.query, actor, language) == ("hello", ACTOR, "en")
        assert apply_prompt is management_ingress.apply_creator_prompt_in_runtime
        handoff.append(resume)
        raw = await open_response(snapshot, actor.user_id, actor.tenant_id)
        return StreamingResponse(raw.body_iterator, media_type="text/event-stream", headers={"run_id": RUN_ID})

    monkeypatch.setitem(management_ingress.CREATOR_APIS, kind, (NL2AgentRunRequest, project))
    identity = {"kind": "session", "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id, "language": "en"}
    with TestClient(runtime) as client:
        headers = {IDENTITY_HEADER: sign_identity(identity, "runtime", "POST", path, b"")}
        response = client.post(path, json={"query": "hello"}, headers=headers)
    assert response.status_code == 200
    assert response.headers["run_id"] == RUN_ID
    assert "observed" in response.text
    assert handoff == [False]
    membership.assert_called_once_with("actor", "tenant")
    permission.assert_called_once_with(("ADMIN",), f"{kind}:create")
    run.assert_awaited_once_with(None, snapshot, ACTOR, watch_disconnect=False)
    assert cleanup == ["closed"]


@pytest.mark.asyncio
async def test_persisted_skill_uses_local_admission(mocker):
    from contracts.agent import NL2SkillRunRequest
    from runtime.agentos import creator_turn

    request = NL2SkillRunRequest(query="Skill with history", conversation_id=42)
    identity = {"kind": "session", "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id, "language": "en"}
    mocker.patch.object(public_ingress, "trusted_identity", return_value=identity)
    manager = mocker.patch.object(public_ingress, "_management_client")
    authorize = mocker.patch.object(creator_local, "authorize_creator_request")
    response = JSONResponse({"accepted": True})
    admit = mocker.patch.object(creator_turn, "_admit_skill", return_value=response)

    assert await public_ingress.run_skill_creator(request) is response
    authorize.assert_awaited_once_with(request, "skill", ACTOR)
    admit.assert_awaited_once_with(request, ACTOR, "en")
    manager.assert_not_called()


@pytest.mark.parametrize(("kind", "mode", "query"), [
    ("agent", "startup", b"resume=true"),
    ("skill", "fixed_replicas", b""),
])
def test_creator_replays_owned_history_without_management(monkeypatch, mocker, kind, mode, query):
    monkeypatch.setattr(environment, "JWT_SECRET", "creator-resume-test")
    monkeypatch.setattr(environment, "NEXENT_RECOVERY_MODE", mode)
    runtime = FastAPI(root_path="/api")
    runtime.include_router(public_ingress.router)
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)

    async def inline(_task, function, *args, lane, owner, **kwargs):
        return function(*args, **kwargs)

    for module in (creator_local, creator_resume):
        monkeypatch.setattr(module, "run_blocking", inline)
    mocker.patch.object(creator_local, "may_create_resource", return_value=True)
    mocker.patch.object(creator_resume, "find_system_creator_id", return_value=11)
    mocker.patch.object(creator_resume, "find_owned_agent_execution", return_value=None)
    mocker.patch.object(creator_resume.replay_state, "get_run_state_async", return_value={"status": "completed"})
    target = {"type": "agent", "id": 42} if kind == "agent" else None
    target_admission = mocker.patch.object(creator_resume, "authorize_creator_target")
    history = mocker.patch.object(creator_resume, "read_creator_history", return_value={
        "target": target,
        "message_records": [{"role": "assistant", "message_id": 91, "status": "completed"}],
    })
    units = mocker.patch.object(creator_resume, "read_creator_message_units", return_value=[
        {"unit_index": 0, "unit_type": "final_answer", "unit_content": "saved output"},
    ])
    manager = mocker.patch.object(public_ingress, "_management_client")
    path = "/api/agent/nl2agent/run" if kind == "agent" else "/api/skills/nl2skill/run"
    url = f"{path}?{query.decode()}" if query else path
    identity = {"kind": "session", "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id}
    payload = {"query": "original prompt", "conversation_id": 21, "resume_message_id": 91}
    if target:
        payload["agent_id"] = target["id"]
    with TestClient(runtime) as client:
        headers = {IDENTITY_HEADER: sign_identity(identity, "runtime", "POST", path, query)}
        response = client.post(url, json=payload, headers=headers)
        stale = client.post(url, json={**payload, "resume_message_id": 90}, headers=headers)
        history.return_value = None
        forbidden = client.post(url, json=payload, headers=headers)

    assert response.status_code == 200 and "saved output" in response.text
    assert response.headers["conversation_id"] == "21"
    assert stale.status_code == 200 and '"replay_unavailable":true' in stale.text
    assert forbidden.status_code == 403
    history.assert_called_with(21, ACTOR.user_id, ACTOR.tenant_id, 11)
    units.assert_called_once_with(91, conversation_id=21, user_id=ACTOR.user_id, tenant_id=ACTOR.tenant_id)
    manager.assert_not_called()
    if target:
        target_admission.assert_called_with(target, ACTOR.user_id, ACTOR.tenant_id)


@pytest.mark.asyncio
@pytest.mark.parametrize(("scenario", "status"), [
    ("unauthenticated", 401), ("redis", 503), ("projection_unavailable", 503), ("projection_denied", 403),
])
async def test_creator_rejects_invalid_admissions_and_cancels_started_producer(mocker, scenario, status):
    identity = None if scenario == "unauthenticated" else {
        "kind": "session", "user_id": "actor", "tenant_id": "tenant",
    }
    mocker.patch.object(public_ingress, "trusted_identity", return_value=identity)
    producer = Mock()
    start = mocker.patch.object(public_ingress, "start_creator_observation", return_value=producer)
    async def denied():
        yield b'{"code":"denied"}'

    project = AsyncMock(return_value=StreamingResponse(denied(), status_code=403),
                        side_effect=RuntimeServiceUnavailableError("offline") if scenario == "projection_unavailable" else None)
    mocker.patch.object(public_ingress, "_management_client",
                        return_value=SimpleNamespace(project_creator_run=project))

    @asynccontextmanager
    async def bus(bridge, actor):
        assert actor == ACTOR
        if scenario == "redis":
            raise RedisError("offline")
        yield _Bus()

    mocker.patch.object(public_ingress, "creator_stream_bus", bus)
    if status == 401:
        with pytest.raises(HTTPException) as error:
            await public_ingress.run_agent_creator(NL2AgentRunRequest(query="hello"))
        assert error.value.status_code == 401
    else:
        result = await public_ingress.run_agent_creator(NL2AgentRunRequest(query="hello"))
        assert result.status_code == status
        if status == 503:
            assert result.headers["Retry-After"] == "1"
            assert b"RUNTIME_COORDINATION_UNAVAILABLE" in result.body
        else:
            assert [chunk async for chunk in result.body_iterator] == [b'{"code":"denied"}']

    started = scenario.startswith("projection")
    assert start.call_count == project.await_count == int(started)
    assert producer.cancel.call_count == int(started)


@pytest.mark.asyncio
async def test_creator_driver_reports_rejected_worker_without_leaking_task(mocker):
    transport = _Bus()
    await transport.publish_plan(SimpleNamespace(run_id=RUN_ID))
    mocker.patch.object(driver, "open_ephemeral_run", return_value=JSONResponse({}, status_code=429))

    @asynccontextmanager
    async def bus(bridge, actor):
        assert (bridge, actor) == ("rejected-bridge", ACTOR)
        yield transport

    mocker.patch.object(driver, "creator_stream_bus", bus)
    task = driver.start_creator_observation("rejected-bridge", ACTOR)

    assert task in driver.agent_stream_producer_tasks
    await task

    assert b"Creator execution failed" in transport.frames.get_nowait()
    assert transport.frames.get_nowait() == b""
    assert transport.frames.empty()
    assert task not in driver.agent_stream_producer_tasks


@pytest.mark.asyncio
async def test_creator_closed_bridge_cancels_pending_worker_without_failure(mocker):
    transport = _Bus()
    await transport.stop()
    open_run = mocker.patch.object(driver, "open_ephemeral_run")

    @asynccontextmanager
    async def bus(bridge, actor):
        yield transport

    mocker.patch.object(driver, "creator_stream_bus", bus)

    await driver.start_creator_observation("closed-bridge", ACTOR)

    open_run.assert_not_awaited()
    assert transport.frames.empty()


@pytest.mark.parametrize(("roles", "allowed", "status"), [
    (["USER"], False, 403), ([{"invalid": True}], True, 403), (["ADMIN"], True, 422),
])
def test_management_creator_rejects_invalid_membership_or_request_before_opening_projection(
    mocker, monkeypatch, roles, allowed, status,
):
    monkeypatch.setattr(environment, "JWT_SECRET", "test-creator-permission")
    mocker.patch.object(management_ingress, "run_blocking", return_value={"user_roles": roles})
    mocker.patch.object(management_ingress, "has_permission", return_value=allowed)
    projection = AsyncMock()
    monkeypatch.setitem(management_ingress.CREATOR_APIS, "agent", (NL2AgentRunRequest, projection))
    app = FastAPI()
    app.include_router(management_ingress.router)
    operation = ManagementOperation.PREPARE_CREATOR_RUN
    request = CreatorIngressRequest(bridge_id=RUN_ID, kind="agent", request={"query": {}}, language="en", resume=False)
    body = request.model_dump_json().encode()

    with TestClient(app) as client:
        response = client.post(operation.value, content=body,
                               headers={"Authorization": f"Bearer {sign_call(operation, body, ACTOR)}"})

    assert response.status_code == status
    assert response.json()["detail"] == (
        "Missing required permission: agent:create" if status == 403 else {"code": "AGENTOS_INVALID_REQUEST"}
    )
    projection.assert_not_awaited()
