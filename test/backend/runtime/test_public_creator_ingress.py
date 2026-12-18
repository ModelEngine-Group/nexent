# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse, StreamingResponse

from contracts.agent.requests import NL2AgentRunRequest
from agentos.protocol import ManagementOperation, PreparedAgentCreatorRun, PreparedSkillCreatorRun
from contracts.constants import environment
from agentos.ingress.creator import CreatorIngressRequest
from contracts.errors.exceptions import RuntimeCapacityExceededError, RuntimeQueueTimeoutError
from permission.identity.downstream import IDENTITY_HEADER, sign_identity
from permission.identity.middleware import GatewayIdentityMiddleware
from agentos.identity import ServicePrincipal
from permission.identity.agentos import sign_call
from management.api.agent.creator import ingress as management_ingress
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadQueueTimedOut
from runtime.agentos.creator import local as creator_local, resume as creator_resume
from runtime.api.agent import creator as public_ingress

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
    if kind == "agent":
        assert created.call_args.args[0].run_id == RUN_ID
        revoked.assert_called_once_with(RUN_ID)
    else:
        assert '"type": "target_files"' in response.text and '"type": "done"' in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize(("failure", "error_type", "code", "retry_after"), [
    (ThreadCapacityExceeded("control-io", 48, 32), RuntimeCapacityExceededError, "THREAD_POOL_CAPACITY_FULL", 1),
    (ThreadQueueTimedOut("control-io", 2.5), RuntimeQueueTimeoutError, "THREAD_POOL_QUEUE_TIMEOUT", 3),
])
async def test_persisted_creator_translates_control_io_rejection(mocker, failure, error_type, code, retry_after):
    from runtime.agentos.creator import turn as creator_turn

    mocker.patch.object(environment, "NEXENT_RECOVERY_MODE", "startup")
    run = mocker.patch.object(creator_turn, "run_blocking", side_effect=failure)
    prepare = mocker.patch.object(creator_turn, "_prepare_snapshot")
    request = NL2AgentRunRequest(query="Continue with history", conversation_id=42)

    with pytest.raises(error_type) as error:
        await creator_turn._admit(request, "agent", ACTOR, "en")

    assert (error.value.code, error.value.retry_after_seconds) == (code, retry_after)
    assert error.value.__cause__ is failure
    run.assert_awaited_once_with("creator-find-executor", creator_turn.find_system_creator_id, "nl2agent_main",
                                 lane="control-io", owner="runtime")
    prepare.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["agent", "skill"])
async def test_persisted_creator_uses_local_admission(mocker, kind):
    from contracts.agent.requests import NL2SkillRunRequest
    from runtime.agentos.creator import turn as creator_turn

    schema, endpoint = (
        (NL2AgentRunRequest, public_ingress.run_agent_creator) if kind == "agent"
        else (NL2SkillRunRequest, public_ingress.run_skill_creator)
    )
    request = schema(query="Continue with history", conversation_id=42)
    identity = {"kind": "session", "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id, "language": "en"}
    mocker.patch.object(public_ingress, "trusted_identity", return_value=identity)
    authorize = mocker.patch.object(creator_local, "authorize_creator_request")
    response = JSONResponse({"accepted": True})
    admit = mocker.patch.object(creator_turn, "_admit", return_value=response)

    assert await endpoint(request) is response
    authorize.assert_awaited_once_with(request, kind, ACTOR)
    admit.assert_awaited_once_with(request, kind, ACTOR, "en")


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
    if target:
        target_admission.assert_called_with(target, ACTOR.user_id, ACTOR.tenant_id)


@pytest.mark.parametrize(("roles", "allowed", "status"), [
    (["USER"], False, 403), ([{"invalid": True}], True, 403), (["ADMIN"], True, 422),
])
def test_management_creator_rejects_invalid_membership_or_request_before_opening_projection(
    mocker, monkeypatch, roles, allowed, status,
):
    monkeypatch.setattr(environment, "JWT_SECRET", "test-creator-permission")
    mocker.patch("management.services.agent.authorization.get_user_tenant_in_tenant", return_value={"user_roles": roles})
    mocker.patch("management.services.agent.authorization.has_permission", return_value=allowed)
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
