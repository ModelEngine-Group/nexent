# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import JSON, MetaData, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from contracts.agentos import AgentRunReference, AgentStop, PreparedAgentRun
from contracts.automation_ingress import AutomationManualCompletion
from contracts.constants import environment
from contracts.errors.exceptions import RuntimeServiceTimeoutError, RuntimeUpstreamError
from gateway.identity.downstream import IDENTITY_HEADER, sign_identity
from gateway.identity.middleware import GatewayIdentityMiddleware
from infrastructure.agentos_client import AgentOSClient
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb import automation_execution as store
from infrastructure.rdb.automation_ownership import AgentAutomationRun, AgentAutomationTask
from management.api.agent import automation_ingress
from runtime.agentos import automation_completion
from runtime.api import agent_automation

PATH = "/api/agent/automations/runs/42/cancel"
ACTOR = ServicePrincipal("actor", "tenant")
RUN_ID = "a" * 32


@pytest.mark.asyncio
@pytest.mark.parametrize(("failure", "remaining", "outcome"), [
    (agent_automation.AgentRunConcurrencyExceededError(), 10, "rejected"),
    (HTTPException(409, detail={"code": "AGENTOS_RUN_ALREADY_ACTIVE"}), 10, "skipped"),
    (HTTPException(422), 10, "rejected"),
    (HTTPException(503), 10, None),
    (None, 0, "timeout"),
])
async def test_manual_admission_classifies_known_rejections_and_stops_on_deadline(mocker, failure, remaining, outcome):
    complete = mocker.patch.object(agent_automation, "complete_manual_run", return_value={"status": "terminal"})
    reference = AgentRunReference(run_id=RUN_ID, conversation_id=7)
    run = {"run_id": 42, "status": "RUNNING"}
    prepared = SimpleNamespace(run=run, snapshot=reference, remaining_seconds=remaining)
    if remaining == 0:
        async def admit(*args):
            await asyncio.sleep(1)

        mocker.patch.object(agent_automation, "start_prepared_run", side_effect=admit)
    else:
        mocker.patch.object(agent_automation, "start_prepared_run", side_effect=failure)
    stop = mocker.patch.object(agent_automation, "stop_run", side_effect=HTTPException(404))

    result = await agent_automation._run_manual_task(prepared, ACTOR)

    if outcome is None:
        assert result is run
        complete.assert_not_awaited()
    else:
        assert result == {"status": "terminal"}
        complete.assert_awaited_once_with(
            AutomationManualCompletion(run_id=42, reference=reference, outcome=outcome), ACTOR,
        )
    if outcome == "timeout":
        stop.assert_awaited_once_with(AgentStop(**reference.model_dump(), prevent_start=True), ACTOR)
    else:
        stop.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("receipt", [None, AgentRunReference(run_id="b" * 32, conversation_id=7)])
async def test_manual_task_does_not_complete_when_no_owned_admission_exists(mocker, receipt):
    complete = mocker.patch.object(agent_automation, "complete_manual_run")
    reference = AgentRunReference(run_id=RUN_ID, conversation_id=7)
    run = {"run_id": 42, "status": "RUNNING"}
    prepared = SimpleNamespace(run=run, snapshot=reference if receipt else None, remaining_seconds=10)
    start = mocker.patch.object(agent_automation, "start_prepared_run", return_value=receipt)

    assert await agent_automation._run_manual_task(prepared, ACTOR) is run

    assert start.await_count == int(receipt is not None)
    complete.assert_not_awaited()


@pytest.mark.parametrize(("failure", "status"), [
    (RuntimeServiceTimeoutError("slow"), 503),
    (RuntimeUpstreamError(401, b"internal token", {}), 503),
    (RuntimeUpstreamError(409, b"known conflict", {"Retry-After": "1"}), 409),
])
def test_public_manual_automation_maps_service_errors(mocker, failure, status):
    mocker.patch.object(agent_automation, "trusted_identity",
                        return_value={"kind": "session", "user_id": "actor", "tenant_id": "tenant"})
    manager = SimpleNamespace(prepare_automation_run=AsyncMock(side_effect=failure))
    mocker.patch.object(agent_automation, "_management_client", return_value=manager)
    app = FastAPI()
    app.include_router(agent_automation.router)
    path = "/agent/automations/8/run"

    with TestClient(app) as client:
        result = client.post(path)

    assert result.status_code == status
    if status == 409:
        assert result.content == b"known conflict"
        assert result.headers["retry-after"] == "1"
    else:
        assert result.json() == {"detail": "Automation service is unavailable"}


@pytest.fixture
def cancellation_database(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        execution_options={"schema_translate_map": {"nexent": None}},
    )
    metadata = MetaData()
    for model in (AgentAutomationTask, AgentAutomationRun):
        table = model.__table__.to_metadata(metadata, schema=None)
        for column in table.c:
            if isinstance(column.type, JSONB):
                column.type = JSON()
    metadata.create_all(engine)

    @contextmanager
    def sessions(db_session=None):
        if db_session is not None:
            yield db_session
            return
        with Session(engine) as session, session.begin():
            yield session

    monkeypatch.setattr(store, "get_db_session", sessions)
    yield sessions
    engine.dispose()


@pytest.mark.parametrize("kind", ["prepared", "scheduled", "manual", "already_finished"])
def test_runtime_cancels_owned_automation_with_no_management_route(monkeypatch, mocker, cancellation_database, kind):
    monkeypatch.setattr(environment, "JWT_SECRET", "automation-cancel-test")
    runtime = FastAPI(root_path="/api")
    runtime.include_router(agent_automation.router)
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)
    management_client = mocker.patch.object(agent_automation, "_management_client",
                                            side_effect=AssertionError("Management is unavailable"))

    async def inline(_task, fn, *args, lane, owner):
        assert (lane, owner) == ("control-io", "runtime")
        return fn(*args)

    monkeypatch.setattr(agent_automation, "run_blocking", inline)
    fire_at = datetime.now(timezone.utc) - timedelta(minutes=3)
    with cancellation_database() as session:
        session.add(AgentAutomationTask(
            task_id=8, tenant_id="tenant", user_id="actor", conversation_id=7, agent_id=5,
            title="test", instruction="run", status="ACTIVE", source="MANUAL",
            schedule_mode="ONCE", schedule_rule_type="AT", timezone="UTC",
            schedule_config={"mode": "ONCE", "rule_type": "AT", "timezone": "UTC", "start_at": fire_at.isoformat()},
            next_fire_at=fire_at, fire_count=0, timeout_seconds=60, overlap_policy="SKIP", misfire_policy="SKIP",
            lock_owner="test-scheduler", lock_until=fire_at + timedelta(minutes=5),
        ))
        session.add(AgentAutomationRun(
            run_id=42, task_id=8, tenant_id="tenant", user_id="actor", conversation_id=7,
            runtime_run_id=RUN_ID, projection_message_index=2 if kind == "prepared" else None,
            scheduled_fire_at=fire_at, started_at=fire_at,
            trigger_type="SCHEDULED" if kind == "scheduled" else "MANUAL",
            status="SUCCEEDED" if kind == "already_finished" else "RUNNING",
        ))

    async def stop_persisted(reference, actor):
        assert (reference, actor) == (AgentStop(run_id=RUN_ID, conversation_id=7, prevent_start=True), ACTOR)
        assert store.get_run(42, "tenant", "actor")["status"] == "CANCELED"

    stop = mocker.patch.object(agent_automation, "stop_run", side_effect=stop_persisted)

    def headers(user, tenant):
        identity = {"kind": "session", "user_id": user, "tenant_id": tenant}
        return {IDENTITY_HEADER: sign_identity(identity, "runtime", "POST", PATH, b"")}

    with TestClient(runtime) as client:
        assert client.post(PATH).status_code == 401
        for user, tenant in [("other", "tenant"), ("actor", "other")]:
            denied = client.post(PATH, headers=headers(user, tenant))
            assert denied.status_code == 404
            assert denied.json()["detail"]["code"] == "AUTOMATION_TASK_NOT_FOUND"
        response = client.post(PATH, headers=headers("actor", "tenant"))
        repeated = client.post(PATH, headers=headers("actor", "tenant"))

    assert response.status_code == repeated.status_code == 200
    assert response.headers["X-AgentOS-Run-ID"] == RUN_ID
    result = response.json()["data"]
    replay = repeated.json()["data"]
    for key in ("finished_at", "update_time"):
        if result[key] is not None:
            assert datetime.fromisoformat(replay.pop(key).replace("Z", "+00:00")) == datetime.fromisoformat(
                result.pop(key).replace("Z", "+00:00"),
            )
        else:
            assert replay.pop(key) is result.pop(key) is None
    assert replay == result
    assert result["status"] == ("SUCCEEDED" if kind == "already_finished" else "CANCELED")
    assert "projection_message_index" not in result
    assert stop.await_count == int(kind != "already_finished")
    management_client.assert_not_called()
    task = store.get_task(8, "tenant", "actor")
    if kind == "scheduled":
        assert (task["status"], task["fire_count"], task["next_fire_at"], task["lock_owner"]) == (
            "COMPLETED", 1, None, None,
        )
    else:
        assert (task["status"], task["fire_count"], task["lock_owner"]) == ("ACTIVE", 0, "test-scheduler")


def test_runtime_admits_manual_automation_then_completes_locally(monkeypatch, mocker):
    monkeypatch.setattr(environment, "JWT_SECRET", "automation-manual-test")
    management = FastAPI(root_path="/api")
    management.include_router(automation_ingress.router)
    runtime = FastAPI(root_path="/api")
    runtime.include_router(agent_automation.router)
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)
    manager = AgentOSClient(
        "http://management", lambda **options: httpx.AsyncClient(transport=httpx.ASGITransport(app=management), **options),
    )
    monkeypatch.setattr(agent_automation, "_management_client", lambda: manager)

    async def inline(_task, fn, *args, **_kwargs):
        return fn(*args)

    monkeypatch.setattr(automation_ingress, "run_blocking", inline)
    snapshot = PreparedAgentRun.model_validate({
        "run_id": RUN_ID, "conversation_id": 7, "mode": "nexent",
        "resource": {"agent_id": 5, "version_no": 2, "name": "agent", "description": "", "prompt_templates": {}},
        "models": {"llm": {"model_id": 11, "alias": "llm", "revision": "rev"}},
        "input": {"query": "run"},
    })
    task = {"task_id": 8}
    active = {"task_id": 8, "run_id": 42, "runtime_run_id": RUN_ID, "status": "RUNNING", "projection_message_index": 2}
    terminal = {**active, "status": "SUCCEEDED", "assistant_message_id": 9}
    task_lookup = mocker.patch.object(automation_ingress.agent_automation_facade, "_get_owned_task", return_value=task)
    stage = AsyncMock(return_value=(active, snapshot, 10.0))
    monkeypatch.setattr(automation_ingress.agent_automation_runner, "prepare_manual_run", stage)

    reference = AgentRunReference(run_id=RUN_ID, conversation_id=7)
    start = AsyncMock(return_value=reference)
    monkeypatch.setattr(agent_automation, "start_prepared_run", start)

    async def complete(payload, actor):
        start.assert_awaited_once_with(snapshot, ACTOR)
        assert payload == AutomationManualCompletion(run_id=42, reference=reference, outcome="project")
        assert actor == ACTOR
        return terminal

    project = AsyncMock(side_effect=complete)
    monkeypatch.setattr(agent_automation, "complete_manual_run", project)
    remote = mocker.patch.object(automation_ingress.agent_automation_runner, "complete_manual_run",
                                 side_effect=AssertionError("Runtime must finish the run locally"))
    path = "/api/agent/automations/8/run"
    identity = {"kind": "session", "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id}
    with TestClient(runtime) as client:
        headers = {IDENTITY_HEADER: sign_identity(identity, "runtime", "POST", path, b"")}
        response = client.post(path, headers=headers)
    assert response.status_code == 200
    assert response.headers["X-AgentOS-Run-ID"] == RUN_ID
    assert response.json()["data"] == {key: value for key, value in terminal.items() if key != "projection_message_index"}
    task_lookup.assert_called_once_with(8, "tenant", "actor")
    stage.assert_awaited_once_with(task)
    project.assert_awaited_once()
    remote.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("outcome", "in_status", "expected"), [
    ("project", "RUNNING", "SUCCEEDED"),
    ("skipped", "RUNNING", "SKIPPED"),
    ("rejected", "RUNNING", "FAILED"),
    ("timeout", "RUNNING", "TIMEOUT"),
    ("timeout", "CANCELED", "CANCELED"),
    ("project", "CANCELED", "CANCELED"),
])
async def test_manual_completion_updates_local_state_with_an_owned_receipt(
    mocker, cancellation_database, outcome, in_status, expected,
):
    async def inline(_task, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    mocker.patch.object(automation_completion, "_io", side_effect=inline)
    receipt = mocker.patch.object(automation_completion, "get_prepared_projection_receipt", return_value=(32, "completed"))
    ack = mocker.patch.object(automation_completion, "acknowledge_projection")
    now = datetime.now(timezone.utc)
    with cancellation_database() as session:
        session.add(AgentAutomationTask(
            task_id=8, tenant_id="tenant", user_id="actor", conversation_id=7, agent_id=5,
            title="test", instruction="run", status="PAUSED", source="MANUAL",
            schedule_mode="ONCE", schedule_rule_type="AT", timezone="UTC", schedule_config={},
            fire_count=7, timeout_seconds=60, overlap_policy="SKIP", misfire_policy="SKIP",
        ))
        session.add(AgentAutomationRun(
            run_id=42, task_id=8, tenant_id="tenant", user_id="actor", conversation_id=7,
            runtime_run_id=RUN_ID, projection_message_index=2, scheduled_fire_at=now,
            started_at=now, finished_at=now if in_status == "CANCELED" else None,
            trigger_type="MANUAL", status=in_status,
        ))
    reference = AgentRunReference(run_id=RUN_ID, conversation_id=7)
    completion = AutomationManualCompletion(run_id=42, reference=reference, outcome=outcome)
    with pytest.raises(automation_completion.AutomationNotFoundError):
        await automation_completion.complete_manual_run(completion, ServicePrincipal("actor", "other"))
    with pytest.raises(automation_completion.AutomationNotFoundError):
        await automation_completion.complete_manual_run(
            completion.model_copy(update={"reference": AgentRunReference(run_id="b" * 32, conversation_id=7)}), ACTOR,
        )
    result = await automation_completion.complete_manual_run(completion, ACTOR)
    retry = await automation_completion.complete_manual_run(completion, ACTOR)

    assert result["status"] == retry["status"] == expected
    task = store.get_task(8, "tenant", "actor")
    assert (task["status"], task["fire_count"]) == ("PAUSED", 7)
    if outcome == "project":
        assert result["assistant_message_id"] == retry["assistant_message_id"] == 32
        assert receipt.call_count == 1
        ack.assert_awaited_once_with(reference, ACTOR)
    else:
        receipt.assert_not_called()
        ack.assert_not_awaited()


@pytest.mark.asyncio
async def test_local_automation_projection_persists_output_before_acknowledging(mocker):
    calls = []
    reference = AgentRunReference(run_id=RUN_ID, conversation_id=7)
    run = {"projection_message_index": 5, "projection_memory_agent_id": 8, "user_message_id": 41}
    mocker.patch.object(automation_completion, "get_prepared_projection_receipt", return_value=None)
    resume = mocker.patch.object(automation_completion, "resume_run", return_value=object())
    projection = SimpleNamespace(units=[], search_records=[], image_urls=[], automation_proposals=[])

    async def read_output(read, expected_reference, user_id, tenant_id):
        assert (expected_reference, user_id, tenant_id) == (reference, ACTOR.user_id, ACTOR.tenant_id)
        await read(reference, user_id, tenant_id)
        return SimpleNamespace(projection=projection, answer="reply", status="completed", chunks=4,
                               skill_files=[], checkpoints=[])

    async def inline(_task, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def persist(**kwargs):
        assert kwargs["message_source"].value == "AUTOMATION"
        assert (kwargs["memory_agent_id"], kwargs["memory_source_message_id"]) == (8, 41)
        assert kwargs["message_content"] == "reply"
        calls.append("commit")
        return 44

    async def ack(*_):
        calls.append("ack")

    mocker.patch.object(automation_completion, "_io", side_effect=inline)
    mocker.patch.object(automation_completion, "read_assistant_projection", side_effect=read_output)
    mocker.patch.object(automation_completion, "persist_prepared_assistant_projection", side_effect=persist)
    mocker.patch.object(automation_completion, "acknowledge_projection", side_effect=ack)
    result = await automation_completion._project(reference, run, ACTOR)
    assert result == automation_completion.ProjectedRun(44, "completed", 4)
    resume.assert_awaited_once_with(reference, ACTOR)
    assert calls == ["commit", "ack"]
