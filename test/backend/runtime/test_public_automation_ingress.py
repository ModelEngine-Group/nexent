# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from contracts.agent.automation import ProjectedRun
from agentos.protocol import (
    AgentRunReference,
    AgentStop,
    ManagementOperation,
    PreparedAgentRun,
)
from contracts.agent.automation import CapabilityResolution
from agentos.ingress.automation import (
    AutomationManualCompletion,
    AutomationManualPreparation,
    AutomationPreparedSource,
)
from contracts.constants import environment
from agentos.errors import RuntimeServiceTimeoutError, RuntimeUpstreamError
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from permission.identity.downstream import IDENTITY_HEADER, sign_identity
from permission.identity.middleware import GatewayIdentityMiddleware
from management.api.agent.ingress import automation as automation_ingress
from runtime.agentos.automation import admission as automation_admission, completion as automation_completion, snapshot as automation_snapshot
from runtime.api.agent import automation as agent_automation
from sqlalchemy import JSON, Integer, MetaData, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from agentos.identity import ServicePrincipal
from permission.identity.agentos import sign_call
from infrastructure.rdb import automation_execution as store
from infrastructure.rdb.automation_ownership import (
    AgentAutomationRun,
    AgentAutomationTask,
)

PATH = "/api/agent/automations/runs/42/cancel"
ACTOR = ServicePrincipal("actor", "tenant")
RUN_ID = "a" * 32


@pytest.fixture(autouse=True)
def _automation_configuration(monkeypatch):
    snapshot = SimpleNamespace(
        get=lambda key: {"AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS": 1800}[key]
    )
    for module in (automation_admission, automation_completion):
        monkeypatch.setattr(module, "get_config_snapshot", lambda: snapshot)


def test_runtime_default_timeout_reads_changed_snapshot(monkeypatch):
    values = {"AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS": 1800}
    snapshot = SimpleNamespace(get=lambda key: values[key])
    monkeypatch.setattr(
        automation_completion,
        "get_config_snapshot",
        lambda: snapshot,
    )

    assert automation_completion._timeout_seconds({}) == 1800.0
    values["AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS"] = 3600
    assert automation_completion._timeout_seconds({}) == 3600.0
    assert automation_completion._timeout_seconds({"timeout_seconds": 60}) == 60.0


@pytest.mark.asyncio
async def test_runtime_admission_default_timeout_reads_changed_snapshot(monkeypatch):
    values = {"AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS": 1800}
    snapshot = SimpleNamespace(get=lambda key: values[key])
    monkeypatch.setattr(
        automation_admission,
        "get_config_snapshot",
        lambda: snapshot,
    )
    captured = []

    class DeadlineReached(Exception):
        pass

    def timeout_at(expires_at):
        captured.append(expires_at)
        raise DeadlineReached

    monkeypatch.setattr(
        automation_admission,
        "asyncio",
        SimpleNamespace(
            get_running_loop=lambda: SimpleNamespace(time=lambda: 100.0),
            timeout_at=timeout_at,
            CancelledError=asyncio.CancelledError,
        ),
    )

    async def inline(_name, function, *args, lane, owner, **kwargs):
        return function(*args, **kwargs)

    task = {"task_id": 8, "conversation_id": 7, "agent_id": 5}
    run = {
        "run_id": 42,
        "runtime_run_id": RUN_ID,
        "conversation_id": 7,
        "status": "RUNNING",
    }
    monkeypatch.setattr(automation_admission, "run_blocking", inline)
    monkeypatch.setattr(automation_admission.store, "get_task", lambda *args: task)
    monkeypatch.setattr(
        automation_admission,
        "find_active",
        AsyncMock(return_value=SimpleNamespace(run_id=None)),
    )
    monkeypatch.setattr(
        automation_admission.store,
        "create_manual_run",
        lambda *args, **kwargs: (task, run),
    )

    for timeout in (1800, 3600):
        values["AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS"] = timeout
        with pytest.raises(DeadlineReached):
            await automation_admission.prepare_manual_admission(8, ACTOR)

    task["timeout_seconds"] = 60
    with pytest.raises(DeadlineReached):
        await automation_admission.prepare_manual_admission(8, ACTOR)

    assert captured == [1900.0, 3700.0, 160.0]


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
    mocker.patch.object(agent_automation, "prepare_manual_admission", side_effect=failure)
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
        if model is AgentAutomationRun:
            table.c.run_id.type = Integer()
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
    task = store.get_task(8, "tenant", "actor")
    if kind == "scheduled":
        assert (task["status"], task["fire_count"], task["next_fire_at"], task["lock_owner"]) == (
            "COMPLETED", 1, None, None,
        )
    else:
        assert (task["status"], task["fire_count"], task["lock_owner"]) == ("ACTIVE", 0, "test-scheduler")


def test_runtime_admits_manual_automation_then_completes_locally(monkeypatch, mocker):
    monkeypatch.setattr(environment, "JWT_SECRET", "automation-manual-test")
    runtime = FastAPI(root_path="/api")
    runtime.include_router(agent_automation.router)
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)

    async def inline(_task, fn, *args, lane, owner, **kwargs):
        return fn(*args, **kwargs)

    snapshot = PreparedAgentRun.model_validate({
        "run_id": RUN_ID, "conversation_id": 7, "mode": "nexent",
        "resource": {"agent_id": 5, "version_no": 2, "name": "agent", "description": "", "prompt_templates": {}},
        "models": {"llm": {"model_id": 11, "alias": "llm", "revision": "rev"}},
        "input": {"query": "run"},
    })
    task = {"task_id": 8, "conversation_id": 7, "agent_id": 5, "agent_version_no": 2, "instruction": " run "}
    active = {
        "task_id": 8, "run_id": 42, "runtime_run_id": RUN_ID, "conversation_id": 7,
        "status": "RUNNING", "trigger_type": "MANUAL", "projection_message_index": 2, "user_message_id": 21,
    }
    monkeypatch.setattr(automation_admission, "run_blocking", inline)
    mocker.patch.object(automation_admission, "find_active", return_value=SimpleNamespace(run_id=None))
    mocker.patch.object(automation_admission.store, "get_task", return_value=task)
    reserve = mocker.patch.object(automation_admission.store, "create_manual_run", return_value=(task, active))
    mocker.patch.object(automation_admission, "bound_agent_deleted", return_value=False)
    mocker.patch.object(automation_admission, "read_automation_conversation", return_value={"selected_model_id": 11})
    mocker.patch.object(automation_admission, "get_model_by_model_id", return_value={"model_type": "llm"})
    capability = mocker.patch.object(automation_admission, "resolve_agent_capabilities",
                                    return_value=CapabilityResolution(executable=True))
    persist = mocker.patch.object(automation_admission, "create_run_message", return_value=21)
    revision = automation_admission.automation_task_revision(task)
    source = AutomationPreparedSource(model_id=11, message_id=21, task_revision=revision)
    terminal = {**active, "status": "SUCCEEDED", "assistant_message_id": 9}
    stage = mocker.patch.object(automation_admission, "compile_manual_automation_turn",
                               return_value=automation_snapshot.CompiledAutomationTurn(snapshot, 2))
    prepare_memory = mocker.patch.object(automation_admission, "prepare_snapshot_memory", return_value=snapshot)
    bound = mocker.patch.object(automation_admission, "bind_manual_automation_projection", return_value=(active, True))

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
    stage.assert_called_once_with(8, 42, source, ACTOR)
    prepare_memory.assert_awaited_once_with(snapshot, ACTOR)
    bound.assert_called_once_with(
        8, 42, source, "actor", "tenant", runtime_run_id=RUN_ID, assistant_message_index=2,
        workbench_version=None, memory_agent_id=None,
    )
    capability.assert_awaited_once_with(5, "tenant", "actor", " run ", 2)
    persist.assert_called_once_with(
        42, {"conversation_id": 7, "role": "user", "content": "run"}, "actor", "tenant",
        expected_task_revision=revision,
    )
    reserve.assert_called_once_with(task, conversation_busy=False, inspection_failed=False)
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
@pytest.mark.parametrize("scenario", ["interrupted_projection", "another_replica_projected", "expired", "still_running"])
async def test_runtime_recovers_pending_manual_projection(mocker, cancellation_database, scenario):
    now = datetime.now(timezone.utc)
    started = now - timedelta(minutes=5) if scenario == "expired" else now
    with cancellation_database() as session:
        session.add(AgentAutomationTask(
            task_id=8, tenant_id="tenant", user_id="actor", conversation_id=7, agent_id=5,
            title="test", instruction="run", status="PAUSED", source="MANUAL",
            schedule_mode="ONCE", schedule_rule_type="AT", timezone="UTC", schedule_config={},
            fire_count=7, timeout_seconds=60, overlap_policy="SKIP", misfire_policy="SKIP",
        ))
        session.add(AgentAutomationRun(
            run_id=42, task_id=8, tenant_id="tenant", user_id="actor", conversation_id=7,
            runtime_run_id=RUN_ID, projection_message_index=2, scheduled_fire_at=started,
            started_at=started, trigger_type="MANUAL", status="RUNNING",
        ))

    async def inline(_task, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    mocker.patch.object(automation_completion, "_io", side_effect=inline)
    completed = scenario in {"interrupted_projection", "another_replica_projected"}
    mocker.patch.object(automation_completion, "inspect_run",
                        return_value=SimpleNamespace(status="completed" if completed else "running"))
    stop = mocker.patch.object(automation_completion, "stop_run", return_value=SimpleNamespace(status="stopped"))
    receipt = mocker.patch.object(automation_completion, "get_prepared_projection_receipt")
    ack = mocker.patch.object(automation_completion, "acknowledge_projection")
    resume = mocker.patch.object(automation_completion, "resume_run", side_effect=HTTPException(404))
    reference = AgentRunReference(run_id=RUN_ID, conversation_id=7)
    if scenario == "interrupted_projection":
        receipt.side_effect = [OperationalError(None, None, RuntimeError("storage unavailable")), (32, "completed")]
        completion = AutomationManualCompletion(run_id=42, reference=reference, outcome="project")
        assert (await automation_completion.complete_manual_run(completion, ACTOR))["status"] == "RUNNING"
    elif scenario == "another_replica_projected":
        receipt.side_effect = [None, (32, "completed")]
    else:
        receipt.return_value = None

    run, = store.list_pending_manual_projections(0, 4)
    await automation_completion.reconcile_manual_projection(run)
    updated = store.get_run(42, ACTOR.tenant_id, ACTOR.user_id)
    if completed:
        stop.assert_not_awaited()
        assert resume.await_count == int(scenario == "another_replica_projected")
        ack.assert_awaited_once_with(reference, ACTOR)
        assert updated["status"] == "SUCCEEDED"
        assert updated["assistant_message_id"] == 32
    elif scenario == "expired":
        stop.assert_awaited_once_with(AgentStop(**reference.model_dump(), prevent_start=True), ACTOR)
        assert updated["status"] == "TIMEOUT"
        assert updated["error_code"] == "AUTOMATION_RUN_TIMEOUT"
    else:
        stop.assert_not_awaited()
        receipt.assert_not_called()
        assert updated["status"] == "RUNNING"
        assert store.has_active_run_for_conversation(7, ACTOR.user_id, ACTOR.tenant_id)
        return
    assert store.list_pending_manual_projections(0, 4) == []
    assert not store.has_active_run_for_conversation(7, ACTOR.user_id, ACTOR.tenant_id)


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
    assert result == ProjectedRun(44, "completed", 4)
    resume.assert_awaited_once_with(reference, ACTOR)
    assert calls == ["commit", "ack"]


def test_manual_run_rejects_foreign_task_and_skips_busy_conversation_without_management(
    monkeypatch, mocker, cancellation_database,
):
    monkeypatch.setattr(environment, "JWT_SECRET", "automation-local-admission")
    app = FastAPI(root_path="/api")
    app.include_router(agent_automation.router)
    app.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)
    compile_snapshot = mocker.patch.object(automation_admission, "compile_manual_automation_turn")

    async def inline(_task, fn, *args, lane, owner, **kwargs):
        assert (lane, owner) == ("control-io", "runtime")
        return fn(*args, **kwargs)

    monkeypatch.setattr(automation_admission, "run_blocking", inline)
    lookup = mocker.patch.object(automation_admission, "find_active", return_value=SimpleNamespace(run_id=RUN_ID))
    fire_at = datetime.now(timezone.utc) + timedelta(hours=1)
    with cancellation_database() as session:
        session.add(AgentAutomationTask(
            task_id=8, tenant_id="tenant", user_id="actor", conversation_id=7, agent_id=5,
            title="test", instruction="run", status="ACTIVE", source="MANUAL",
            schedule_mode="ONCE", schedule_rule_type="AT", timezone="UTC",
            schedule_config={"mode": "ONCE"}, next_fire_at=fire_at, fire_count=0, timeout_seconds=60,
            overlap_policy="SKIP", misfire_policy="SKIP",
        ))

    path = "/api/agent/automations/8/run"

    def signed(user, tenant):
        token = sign_identity({"kind": "session", "user_id": user, "tenant_id": tenant}, "runtime", "POST", path, b"")
        return {IDENTITY_HEADER: token}

    with TestClient(app) as client:
        assert client.post(path, headers=signed("other", "tenant")).status_code == 404
        assert client.post(path, headers=signed("actor", "other")).status_code == 404
        result = client.post(path, headers=signed("actor", "tenant"))

    assert result.status_code == 200, result.text
    run = result.json()["data"]
    assert result.headers["X-AgentOS-Run-ID"] == run["runtime_run_id"]
    assert store.get_run(run["run_id"], "tenant", "actor")["status"] == "SKIPPED"
    task = store.get_task(8, "tenant", "actor")
    assert task["last_run_status"] == "SKIPPED" and task["fire_count"] == 0
    assert datetime.fromisoformat(task["next_fire_at"]) == fire_at
    lookup.assert_awaited_once()
    compile_snapshot.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("wrong_identity", [False, True])
async def test_manual_admission_binds_compilation_to_local_run(mocker, wrong_identity):
    run = {"run_id": 42, "runtime_run_id": RUN_ID, "conversation_id": 7, "status": "RUNNING"}
    task = {"task_id": 8, "conversation_id": 7, "agent_id": 5}
    mocker.patch.object(automation_admission, "bound_agent_deleted", return_value=False)
    mocker.patch.object(automation_admission.store, "get_task", return_value=task)
    write = mocker.patch.object(automation_admission.store, "create_manual_run", return_value=(task, run))
    fail = mocker.patch.object(automation_admission, "finish_legacy_run", return_value=(run, True))
    source = AutomationPreparedSource(model_id=11, message_id=21, task_revision="b" * 64)
    mocker.patch.object(automation_admission, "_prepare_source", return_value=source)
    mocker.patch.object(automation_admission, "find_active", return_value=SimpleNamespace(run_id=None))

    async def inline(_task, fn, *args, lane, owner, **kwargs):
        return fn(*args, **kwargs)

    mocker.patch.object(automation_admission, "run_blocking", side_effect=inline)
    snapshot = SimpleNamespace(run_id="b" * 32 if wrong_identity else RUN_ID, conversation_id=7,
                               workbench_config_version=None, memory_enabled=None)
    compile_snapshot = mocker.patch.object(automation_admission, "compile_manual_automation_turn",
                                           return_value=automation_snapshot.CompiledAutomationTurn(snapshot, 2))
    mocker.patch.object(automation_admission, "prepare_snapshot_memory", return_value=snapshot)
    canceled = {**run, "status": "CANCELED"}
    bind = mocker.patch.object(automation_admission, "bind_manual_automation_projection", return_value=(canceled, False))

    if wrong_identity:
        with pytest.raises(automation_admission.RuntimeServiceUnavailableError, match="does not match"):
            await automation_admission.prepare_manual_admission(8, ACTOR)
        assert fail.call_args.args[:3] == (run, task, "FAILED")
        bind.assert_not_called()
    else:
        result = await automation_admission.prepare_manual_admission(8, ACTOR)
        assert result.run == canceled and result.snapshot is None
        bind.assert_called_once()
        fail.assert_not_called()
    write.assert_called_once_with(task, conversation_busy=False, inspection_failed=False)
    compile_snapshot.assert_called_once_with(8, 42, source, ACTOR)


@pytest.mark.parametrize(("run_id", "admitted"), [
    (None, None),
    (42, None),
    (42, {"trigger_type": "SCHEDULED", "task_id": 8, "conversation_id": 7}),
    (42, {"trigger_type": "MANUAL", "task_id": 80, "conversation_id": 7}),
    (42, {"trigger_type": "MANUAL", "task_id": 8, "conversation_id": 70}),
])
def test_signed_automation_preparation_preserves_legacy_and_rejects_wrong_run(
    monkeypatch, mocker, run_id, admitted,
):
    monkeypatch.setattr(environment, "JWT_SECRET", "automation-admission-binding")
    application = FastAPI()
    application.include_router(automation_ingress.router)
    task = {"task_id": 8, "conversation_id": 7}
    mocker.patch.object(automation_ingress.agent_automation_facade, "_get_owned_task", return_value=task)
    lookup = mocker.patch("infrastructure.rdb.automation_execution.get_run", return_value=admitted)
    adopted = mocker.patch.object(automation_ingress.agent_automation_runner, "prepare_admitted_manual_run")
    legacy = mocker.patch.object(automation_ingress.agent_automation_runner, "prepare_manual_run",
                                 return_value=({"run_id": 99}, None, 0.0))

    async def inline(_task, fn, *args, lane, owner):
        assert (lane, owner) == ("control-io", "management")
        return fn(*args)

    mocker.patch.object(automation_ingress, "run_blocking", side_effect=inline)
    operation = ManagementOperation.PREPARE_AUTOMATION_RUN
    body = AutomationManualPreparation(task_id=8, run_id=run_id).model_dump_json(exclude_none=True).encode()
    token = sign_call(operation, body, ACTOR)
    with TestClient(application) as client:
        response = client.post(operation.value, content=body, headers={"Authorization": f"Bearer {token}"})

    adopted.assert_not_awaited()
    if run_id is None:
        assert response.status_code == 200
        legacy.assert_awaited_once_with(task)
        lookup.assert_not_called()
    else:
        assert response.status_code == 404
        legacy.assert_not_awaited()
        lookup.assert_called_once_with(run_id, ACTOR.tenant_id, ACTOR.user_id)


@pytest.mark.asyncio
@pytest.mark.parametrize(("deleted", "conversation", "model", "resolution", "error"), [
    (True, None, None, None, "AUTOMATION_AGENT_DELETED"),
    (False, None, None, None, "AUTOMATION_CONVERSATION_UNAVAILABLE"),
    (False, {"selected_model_id": 5}, {"model_type": "embedding"}, None, "AUTOMATION_MODEL_UNAVAILABLE"),
    (False, {"selected_model_id": 5}, {"model_type": "llm"}, CapabilityResolution(executable=True),
     "AUTOMATION_CAPABILITY_UNAVAILABLE"),
])
async def test_runtime_rejects_unavailable_automation_resources_before_writing(
    mocker, deleted, conversation, model, resolution, error,
):
    task = {"task_id": 8, "conversation_id": 7, "agent_id": 2, "agent_version_no": 4, "instruction": "run",
            "capability_bindings": [{"binding_ref": "tool:removed"}]}
    run = {"run_id": 42, "runtime_run_id": RUN_ID, "conversation_id": 7, "status": "RUNNING"}

    async def inline(_task, fn, *args, lane, owner, **kwargs):
        return fn(*args, **kwargs)

    mocker.patch.object(automation_admission, "run_blocking", side_effect=inline)
    mocker.patch.object(automation_admission, "find_active", return_value=SimpleNamespace(run_id=None))
    mocker.patch.object(store, "get_task", return_value=task)
    mocker.patch.object(store, "create_manual_run", return_value=(task, run))
    deletion = mocker.patch.object(automation_admission, "bound_agent_deleted", return_value=deleted)
    mocker.patch.object(automation_admission, "read_automation_conversation", return_value=conversation)
    mocker.patch.object(automation_admission, "get_model_by_model_id", return_value=model)
    mocker.patch.object(automation_admission, "resolve_agent_capabilities", return_value=resolution)
    create = mocker.patch.object(automation_admission, "create_run_message")
    terminal = {**run, "status": "FAILED", "error_code": error}
    finish = mocker.patch.object(automation_admission, "finish_legacy_run", return_value=(terminal, True))
    compile_snapshot = mocker.patch.object(automation_admission, "compile_manual_automation_turn")

    response = await automation_admission.prepare_manual_admission(8, ACTOR)

    assert response.run == terminal
    assert response.snapshot is None
    assert finish.call_args.args[3]["error_code"] == error
    deletion.assert_called_with(task["agent_id"], ACTOR.tenant_id)
    create.assert_not_called()
    compile_snapshot.assert_not_called()


def test_signed_snapshot_callback_rejects_a_stale_task_revision(monkeypatch, mocker):
    monkeypatch.setattr(environment, "JWT_SECRET", "automation-stale-task")
    application = FastAPI()
    application.include_router(automation_ingress.router)
    task = {"task_id": 8, "conversation_id": 7, "instruction": "requirements changed"}
    mocker.patch.object(automation_ingress.agent_automation_facade, "_get_owned_task", return_value=task)
    mocker.patch("infrastructure.rdb.automation_execution.get_run", return_value={
        "trigger_type": "MANUAL", "task_id": 8, "conversation_id": 7, "user_message_id": 21,
    })
    prepare = mocker.patch.object(automation_ingress.agent_automation_runner, "prepare_admitted_manual_run")

    async def inline(_task, fn, *args, lane, owner):
        return fn(*args)

    mocker.patch.object(automation_ingress, "run_blocking", side_effect=inline)
    operation = ManagementOperation.PREPARE_AUTOMATION_RUN
    source = AutomationPreparedSource(model_id=11, message_id=21, task_revision="b" * 64)
    body = AutomationManualPreparation(task_id=8, run_id=42, source=source).model_dump_json().encode()
    token = sign_call(operation, body, ACTOR)
    with TestClient(application) as client:
        response = client.post(operation.value, content=body, headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "AUTOMATION_CAPABILITY_BINDING_INVALID"
    prepare.assert_not_awaited()


@pytest.mark.parametrize("workbench", [False, True])
def test_local_automation_compiler_preserves_the_saved_turn_boundary(mocker, workbench):
    source = AutomationPreparedSource(model_id=11, message_id=21, task_revision="b" * 64)
    task_config = {"mode": "generic_chat", "requested_output_tokens": 128}
    task = {
        "agent_id": 2, "agent_version_no": 4,
        "runtime_snapshot": {"_workbench_execution": {"version": 3, "config": task_config}} if workbench else {},
    }
    run = {"runtime_run_id": RUN_ID, "conversation_id": 7, "generated_prompt": "scheduled prompt"}
    conversation = {
        "workbench_config": {"mode": "generic_chat"} if workbench else None, "workbench_config_version": 8,
        "runtime_metadata": {"customer": "alpha", "_mcp_headers": {"Authorization": "private"}},
        "runtime_metadata_version": 2,
    }
    history = {
        "current_user_message_index": 6,
        "conversation_turns": [
            {"user_message": "prior", "assistant_final_answer": "reply", "user_message_id": 10,
             "assistant_message_id": 11},
        ],
    }
    read = mocker.patch.object(automation_snapshot, "read_manual_automation_turn", return_value=SimpleNamespace(
        task=task, run=run, conversation=conversation, history=history,
    ))
    mocker.patch.object(automation_snapshot, "ENABLE_AGENT_WORKBENCH", True)
    mocker.patch.object(automation_snapshot, "prepare_runtime_monitoring_catalog", return_value=None)
    native = mocker.patch.object(automation_snapshot, "compile_native_conversation_snapshot")
    mounted = mocker.patch.object(automation_snapshot, "compile_workbench_snapshot")

    prepared = automation_snapshot.compile_manual_automation_turn(8, 42, source, ACTOR)

    read.assert_called_once_with(8, 42, source, ACTOR.user_id, ACTOR.tenant_id)
    selected, other = (mounted, native) if workbench else (native, mounted)
    other.assert_not_called()
    scope, run_input, actor = selected.call_args.args[-3:]
    assert prepared.snapshot == selected.return_value
    assert prepared.assistant_message_index == 7
    assert (scope.run_id, scope.conversation_id, actor) == (RUN_ID, 7, ACTOR)
    assert scope.runtime_metadata == {"customer": "alpha"}
    assert scope.runtime_metadata_version == 2
    assert scope.historical_context.conversation_turns[0].assistant_message_id == 11
    assert run_input.trace_query == "scheduled prompt"
    assert "already scheduled" in run_input.query
    assert "Do not create, update, or reschedule" in run_input.query
    assert run_input.query.endswith("scheduled prompt")
    assert [item.content for item in run_input.history] == ["prior", "reply"]
    assert selected.call_args.kwargs["model_id"] == 11
    if workbench:
        assert scope.workbench_config_version == 3
        assert selected.call_args.args[0].requested_output_tokens == 128
    else:
        assert selected.call_args.args[:2] == (2, 4)
        assert scope.workbench_config_version is None


def test_local_automation_compiler_does_not_reopen_a_terminal_run(mocker):
    source = AutomationPreparedSource(model_id=11, message_id=21, task_revision="b" * 64)
    mocker.patch.object(automation_snapshot, "read_manual_automation_turn", return_value=None)
    native = mocker.patch.object(automation_snapshot, "compile_native_conversation_snapshot")
    mounted = mocker.patch.object(automation_snapshot, "compile_workbench_snapshot")

    assert automation_snapshot.compile_manual_automation_turn(8, 42, source, ACTOR) is None
    native.assert_not_called()
    mounted.assert_not_called()
