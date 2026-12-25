# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, sentinel

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError
from starlette.background import BackgroundTask
from starlette.responses import JSONResponse, StreamingResponse

from contracts.agent.requests import AgentRequest
from agentos.protocol import (
    REPLAY_COUNT_HEADER,
    AgentLegacyResume,
    AgentResume,
    AgentRunReference,
    CompatibilityConversationRun,
    CursorlessConversationResume,
    DebugConversationIngress,
    PreparedAgentRun,
    PreparedConversationIngress,
    PreparedEphemeralRun,
    WorkbenchDebugSkillLookup,
)
from contracts.conversation.messages import MessageSource
from contracts.errors.exceptions import AgentRunConcurrencyExceededError
from agentos.errors import RuntimeServiceUnavailableError
from tools.snapshot.model_bindings import create_model_config_from_record
from tools.snapshot.compiler import LocalPreparedAgentRun
from tools.skill.versions import LocalSkillFiles
from agentos.identity import ServicePrincipal
from infrastructure.rdb.conversation_admission_state import PreparedTurn, SavedUserTurn
from infrastructure.rdb.first_conversation_submission import FirstTurnJob
from nexent.core.concurrency.errors import ThreadCapacityExceeded
from permission.authorization.workbench_plan import ResolvedSkillMount
from runtime.agentos.conversation import ingress as conversation_ingress, preparation as conversation_preparation, projection as conversation_projection
from test.backend.services.model_profile_helpers import canonical_record, legacy_record

ACTOR = ServicePrincipal("owner", "tenant")
REFERENCE = AgentRunReference(conversation_id=42, run_id="a" * 32)
PAYLOAD = CompatibilityConversationRun(request={"query": "hello", "agent_id": 7}, idempotency_key="once")
SNAPSHOT = PreparedAgentRun.model_validate({
    **REFERENCE.model_dump(), "mode": "nexent", "input": {"query": "hello"}, "language": "en",
    "resource": {"agent_id": 7, "version_no": 2, "name": "agent", "description": "test",
                 "prompt_templates": {"system_prompt": "Answer"}},
    "models": {"llm": {"model_id": 11, "alias": "demo", "revision": "revision"}},
    "workbench_config_version": 3, "runtime_metadata": {}, "runtime_metadata_version": 2,
})


@pytest.fixture
def services(monkeypatch):
    manager = SimpleNamespace(
        prepare_conversation_ingress=AsyncMock(return_value=PreparedConversationIngress(
            snapshot=SNAPSHOT, created=True, workbench_version=3,
            opening_events=[{"type": "workbench_config_resolved", "content": {"config_version": 3}}],
        )),
        confirm=AsyncMock(return_value=PreparedTurn(
            REFERENCE, ACTOR.user_id, ACTOR.tenant_id, 1, 24, datetime.now(timezone.utc),
            source_user_message_id=23,
        )),
        project=AsyncMock(return_value=True),
    )

    async def frames():
        yield f'id: {REFERENCE.run_id}:1\nevent: agentos_observer\ndata: {{"type":"text","content":"answer"}}\n\n'
        yield f'id: {REFERENCE.run_id}:2\nevent: agentos_terminal\ndata: {{"status":"completed"}}\n\n'

    admission = AsyncMock(return_value=REFERENCE)
    resume = AsyncMock(return_value=StreamingResponse(frames(), headers={"X-AgentOS-Run-ID": REFERENCE.run_id}))
    monkeypatch.setattr(conversation_ingress, "prepare_conversation", manager.prepare_conversation_ingress)
    monkeypatch.setattr(conversation_ingress, "project_conversation", manager.project)
    monkeypatch.setattr(conversation_ingress, "confirm_conversation", manager.confirm)
    monkeypatch.setattr(conversation_ingress, "start_prepared_run", admission)
    monkeypatch.setattr(conversation_ingress, "resume_run", resume)
    return manager, admission, resume


@pytest.mark.asyncio
async def test_runtime_admits_locally_and_streams_with_existing_public_format(services):
    manager, admission, resume = services

    response = await conversation_ingress.open_conversation(PAYLOAD, ACTOR)

    manager.prepare_conversation_ingress.assert_awaited_once_with(PAYLOAD, ACTOR)
    admission.assert_awaited_once_with(SNAPSHOT, ACTOR)
    manager.confirm.assert_awaited_once_with(REFERENCE, ACTOR)
    resume.assert_awaited_once_with(AgentResume(**REFERENCE.model_dump()), ACTOR)
    manager.project.assert_not_awaited()
    assert response.headers["conversation_id"] == "42"
    assert response.headers["run_id"] == REFERENCE.run_id
    assert response.headers["X-User-Message-Id"] == "23"
    assert response.headers["X-User-Message-Index"] == "0"
    assert response.headers["X-Workbench-Config-Version"] == "3"
    assert response.headers["X-Runtime-Metadata-Version"] == "2"
    content = b"".join([chunk async for chunk in response.body_iterator]).decode()
    assert '"type": "conversation_created"' in content
    assert '"type": "workbench_config_resolved"' in content
    assert '{"type":"text","content":"answer"}' in content
    assert "agentos_observer" not in content
    assert "event: agentos_terminal" in content
    manager.project.assert_awaited_once_with(REFERENCE, ACTOR)


@pytest.mark.asyncio
async def test_runtime_does_not_acknowledge_a_turn_without_a_confirmed_user(services):
    manager, _, _ = services
    manager.confirm.return_value = replace(manager.confirm.return_value, source_user_message_id=None)

    response = await conversation_ingress.open_conversation(PAYLOAD, ACTOR)

    assert "X-User-Message-Id" not in response.headers
    assert "X-User-Message-Index" not in response.headers


@pytest.mark.asyncio
@pytest.mark.parametrize("original_time", [None, datetime.fromisoformat("2026-12-21T23:55:00+08:00")])
async def test_runtime_retry_stages_original_user_and_returns_its_message_headers(services, mocker, original_time):
    request = AgentRequest(
        query="hello\n\n[Current time: 2026-12-22 12:00:00]", agent_id=7, conversation_id=42,
        retry_user_message_id=23, retry_message_index=0,
    )
    payload = CompatibilityConversationRun(
        request=request.model_dump(mode="json"), claimed_run_id=REFERENCE.run_id, metrics_started_ns=12345,
        language="en", timezone="America/Los_Angeles",
    )
    saved_user = SavedUserTurn(23, 0, "CHAT", memory_turn_time=original_time)

    async def inline(_task, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    preparation = conversation_preparation
    mocker.patch.object(preparation, "_io", side_effect=inline)
    mocker.patch.object(preparation.store, "read_conversation_preparation_state", return_value={})
    read_retry = mocker.patch.object(preparation, "read_retry_user_turn", return_value=saved_user)
    next_index = mocker.patch.object(preparation.store, "next_message_index")
    mocker.patch.object(preparation, "resolve_root_version", return_value=2)
    mocker.patch.object(preparation, "prepare_runtime_monitoring_catalog", return_value=None)
    mocker.patch.object(preparation, "compile_native_conversation_snapshot", side_effect=(
        lambda _agent, _version, _scope, run_input, _actor, **_: SNAPSHOT.model_copy(update={"input": run_input})
    ))
    mocker.patch.object(preparation, "prepare_snapshot_memory", side_effect=lambda snapshot, _actor, **_: snapshot)
    mocker.patch.object(preparation, "find_active", return_value=SimpleNamespace(run_id=None))
    mocker.patch.object(preparation, "_turn_record", return_value=({"query": "hello"}, []))
    stage = mocker.patch.object(preparation.store, "stage_turn")

    staged = await preparation._stage_claimed(payload, request, ACTOR)
    read_retry.assert_called_once_with(42, "owner", "tenant", 23, 0, "hello", None)
    next_index.assert_not_called()
    assert staged.snapshot.input.query == (
        "hello\n\n[Current time: 2026-12-21 23:55:00]" if original_time else "hello"
    )
    assert staged.snapshot.input.source_turn_time is None
    assert stage.call_args.args[4] == 0
    assert stage.call_args.args[5]["metrics_started_ns"] == 12345
    assert stage.call_args.args[5].get("memory_turn_time") == (original_time.isoformat() if original_time else None)
    assert payload.model_dump()["metrics_started_ns"] == 12345
    assert stage.call_args.kwargs["saved_user"] is saved_user and stage.call_args.kwargs["retry_user"] is True

    response = await conversation_ingress.open_staged_conversation(staged, ACTOR)
    assert response.headers["X-User-Message-Id"] == "23"
    assert response.headers["X-User-Message-Index"] == "0"


@pytest.mark.asyncio
@pytest.mark.parametrize("write_fails", [False, True])
async def test_preaccepted_first_turn_stages_the_saved_user_under_its_lease(mocker, write_fails):
    preparation = conversation_preparation
    request = AgentRequest(query="hello", agent_id=7)
    payload = CompatibilityConversationRun(
        request=request.model_dump(), claimed_run_id=REFERENCE.run_id, metrics_started_ns=12345,
    )
    source = SavedUserTurn(23, 0, "CHAT")
    job = FirstTurnJob(payload, ACTOR, REFERENCE, source, "first-turn-lease")
    opening = [{"type": "workbench_config_resolved", "content": {"config_version": 3}}]

    async def inline(_task, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    mocker.patch.object(preparation, "_io", side_effect=inline)
    allocate = mocker.patch.object(preparation.store, "allocate_conversation_id")
    compile_turn = mocker.patch.object(
        preparation, "_compile_turn", return_value=preparation.ConversationSnapshot(SNAPSHOT, None, None, 0),
    )
    mocker.patch.object(preparation, "prepare_snapshot_memory", return_value=SNAPSHOT)
    mocker.patch.object(preparation, "_turn_record", return_value=({"query": "hello"}, opening))
    reject = mocker.patch.object(preparation, "set_conversation_admission")
    error = RuntimeError("Could not stage the saved turn") if write_fails else None
    stage = mocker.patch.object(preparation.store, "stage_turn", side_effect=error)

    if write_fails:
        with pytest.raises(RuntimeError, match="Could not stage the saved turn"):
            await preparation._stage_claimed(payload, request, ACTOR, first_job=job)
    else:
        result = await preparation._stage_claimed(payload, request, ACTOR, first_job=job)
        assert (result.source_user_message_id, result.source_user_message_index) == (23, 0)
    allocate.assert_not_called()
    reject.assert_not_called()
    assert compile_turn.call_args.args[2] == REFERENCE
    assert compile_turn.call_args.kwargs["saved_user"] == source
    assert stage.call_args.kwargs["saved_user"] == source
    assert stage.call_args.kwargs["retry_user"] is False
    assert stage.call_args.kwargs["first_lease"] == job.lease
    assert stage.call_args.kwargs["first_opening_events"] == opening
    assert stage.call_args.args[5]["metrics_started_ns"] == 12345


@pytest.mark.asyncio
@pytest.mark.parametrize("first", [True, False])
async def test_local_workbench_hands_captured_skills_to_admission_without_serializing(first, services, mocker):
    preparation = conversation_preparation
    request = AgentRequest(
        query="hello", entrypoint="workbench", workbench={"mode": "generic_chat"},
        conversation_id=None if first else REFERENCE.conversation_id,
        expected_workbench_config_version=None if first else 3,
        enable_automation_tool=False,
    )
    payload = PAYLOAD.model_copy(update={"claimed_run_id": REFERENCE.run_id})
    source = SavedUserTurn(23, 0, "CHAT")
    first_job = FirstTurnJob(payload, ACTOR, REFERENCE, source, "lease") if first else None
    captured = (ResolvedSkillMount(
        9, "demo", "Guide", (), {}, files=(("SKILL.md", b"one captured guide"),), owner_tenant_id="tenant",
    ),)

    async def inline(_task, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    mocker.patch.object(preparation, "_io", side_effect=inline)
    mocker.patch.object(preparation.store, "read_conversation_preparation_state", return_value={"workbench_config": {}})
    mocker.patch.object(preparation.store, "next_message_index", return_value=2)
    mocker.patch.object(preparation, "find_active", return_value=SimpleNamespace(run_id=None))
    mocker.patch.object(preparation, "_compile_turn", return_value=preparation.ConversationSnapshot(
        SNAPSHOT, None, request.workbench, 3, workbench_skills=captured,
    ))
    mocker.patch.object(preparation, "prepare_snapshot_memory", return_value=SNAPSHOT)
    mocker.patch.object(preparation, "_turn_record", return_value=({"query": "hello"}, []))
    stage = mocker.patch.object(preparation.store, "stage_turn")

    staged = await preparation._stage_claimed(payload, request, ACTOR, first_job=first_job)
    assert "one captured guide" not in staged.model_dump_json()
    assert isinstance(PreparedConversationIngress.model_validate_json(staged.model_dump_json()), PreparedConversationIngress)
    turn = stage.call_args.args[5]
    assert set(turn) == {"query", "memory_turn_time"}
    assert turn["query"] == "hello"

    _, admit, _ = services
    await conversation_ingress.admit_staged_conversation(staged, ACTOR)
    admit.assert_awaited_once_with(SNAPSHOT, ACTOR, workbench_skills=captured)


@pytest.mark.asyncio
@pytest.mark.parametrize("temperature", [-1, 0.4])
async def test_first_turn_validates_unselected_model_preferences_before_staging(mocker, temperature):
    preparation = conversation_preparation
    request = AgentRequest(
        agent_id=7, query="hello", model_id=11,
        model_parameter_preferences={"11": {"temperature": 0.55}, "12": {"temperature": temperature}},
    )
    payload = CompatibilityConversationRun(request=request.model_dump(mode="json"), claimed_run_id=REFERENCE.run_id)

    async def inline(_task, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    records = {model_id: canonical_record(legacy_record(model_id=model_id)) for model_id in (11, 12)}
    profiles = {model_id: create_model_config_from_record(row).resolved_profile for model_id, row in records.items()}
    get_profile = mocker.patch.object(
        preparation, "get_resolved_model_record", side_effect=lambda model_id, *_args, **_kwargs: profiles[model_id],
    )
    mocker.patch.object(preparation, "get_model_by_model_id", side_effect=lambda model_id, tenant_id: records[model_id])
    mocker.patch.object(preparation, "_io", side_effect=inline)
    mocker.patch.object(preparation.store, "allocate_conversation_id", return_value=REFERENCE.conversation_id)
    mocker.patch.object(preparation, "resolve_root_version", return_value=2)
    mocker.patch.object(preparation, "search_agent_info_by_agent_id", return_value={"model_ids": [11, 12]})
    mocker.patch.object(preparation, "build_evaluation_input", return_value=SNAPSHOT.input)
    compile_snapshot = mocker.patch.object(preparation, "compile_native_conversation_snapshot", return_value=SNAPSHOT)
    mocker.patch.object(preparation, "prepare_runtime_monitoring_catalog", return_value=None)
    mocker.patch.object(preparation, "prepare_snapshot_memory", return_value=SNAPSHOT)
    mocker.patch.object(preparation, "_turn_record", return_value=({"query": "hello"}, []))
    cleanup = mocker.patch.object(preparation, "set_conversation_admission")
    stage = mocker.patch.object(preparation.store, "stage_turn")

    if temperature < 0:
        with pytest.raises(HTTPException) as exc:
            await preparation._stage_claimed(payload, request, ACTOR)
        assert (exc.value.status_code, exc.value.detail) == (422, {"code": "model_controls_invalid"})
        stage.assert_not_called()
        compile_snapshot.assert_not_called()
        cleanup.assert_called_once()
    else:
        await preparation._stage_claimed(payload, request, ACTOR)
        assert stage.call_args.kwargs["model_parameter_preferences"] == request.model_parameter_preferences
    assert [call.args[:2] for call in get_profile.call_args_list] == [(11, "tenant"), (12, "tenant")]


@pytest.mark.asyncio
async def test_duplicate_response_returns_without_admitting_or_subscribing(services):
    manager, admission, resume = services
    duplicate = JSONResponse({"status": "pending"}, status_code=202, headers={"Retry-After": "1"})
    manager.prepare_conversation_ingress.return_value = duplicate

    assert await conversation_ingress.open_conversation(PAYLOAD, ACTOR) is duplicate

    admission.assert_not_awaited()
    resume.assert_not_awaited()
    manager.confirm.assert_not_awaited()


@pytest.mark.asyncio
async def test_wrong_confirmed_reference_does_not_open_another_stream(services):
    manager, admission, resume = services
    manager.confirm.return_value = replace(
        manager.confirm.return_value, reference=REFERENCE.model_copy(update={"run_id": "b" * 32}),
    )

    with pytest.raises(RuntimeServiceUnavailableError, match="different conversation run"):
        await conversation_ingress.open_conversation(PAYLOAD, ACTOR)

    admission.assert_awaited_once()
    resume.assert_not_awaited()
    manager.project.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["confirm", "replay"])
async def test_overload_before_opening_sse_returns_429_with_admitted_run_id(services, stage):
    manager, _, replay = services
    target = manager.confirm if stage == "confirm" else replay
    target.side_effect = ThreadCapacityExceeded("control-io", 48, 32)

    response = await conversation_ingress.open_conversation(PAYLOAD, ACTOR)

    assert response.status_code == 429
    assert response.headers["retry-after"] == "1"
    assert response.headers["x-agentos-run-id"] == REFERENCE.run_id
    assert json.loads(response.body)["code"] == "THREAD_POOL_CAPACITY_FULL"
    manager.project.assert_not_awaited()


@pytest.mark.asyncio
async def test_rejection_releases_staged_turn_without_subscribing(services, monkeypatch):
    manager, admission, resume = services
    cleanup = AsyncMock()
    monkeypatch.setattr(conversation_ingress, "run_blocking", cleanup)
    admission.side_effect = HTTPException(409, detail={"code": "AGENTOS_RUN_ALREADY_ACTIVE"})

    with pytest.raises(HTTPException) as caught:
        await conversation_ingress.open_conversation(PAYLOAD, ACTOR)

    assert caught.value.headers["X-Stream-Status"] == "conflict"
    assert caught.value.headers["X-AgentOS-Run-ID"] == REFERENCE.run_id
    cleanup.assert_awaited_once_with(
        "agentos-reject-prepared-turn", conversation_ingress.reject_unconfirmed_turn,
        REFERENCE, ACTOR.user_id, ACTOR.tenant_id, lane="control-io", owner="runtime",
    )
    manager.confirm.assert_not_awaited()
    resume.assert_not_awaited()


@pytest.mark.parametrize(("kind", "status"), [("empty", None), ("settled", "completed"), ("pending", "streaming")])
@pytest.mark.asyncio
async def test_cursorless_terminal_and_pending_states_do_not_open_a_stream(services, monkeypatch, kind, status):
    import json

    _, admission, resume = services
    resolve = AsyncMock(return_value=CursorlessConversationResume(
        kind=kind, status=status if kind == "settled" else None,
    ))
    monkeypatch.setattr(conversation_ingress, "resolve_cursorless_plan", resolve)
    payload = AgentLegacyResume(conversation_id=42)

    response = await conversation_ingress.resume_cursorless_conversation(payload, ACTOR)

    assert json.loads(response.body)["status"] == status
    resolve.assert_awaited_once_with(payload.conversation_id, ACTOR)
    admission.assert_not_awaited()
    resume.assert_not_awaited()


@pytest.mark.parametrize(("status", "image_grant", "release"), [
    (200, False, True),
    (200, True, False),
    (429, True, True),
])
@pytest.mark.asyncio
async def test_debug_is_local_and_releases_mount_grants_after_admission(services, monkeypatch, status, image_grant, release):
    manager, admission, _ = services
    snapshot = PreparedEphemeralRun(
        mode="nexent", run_id=REFERENCE.run_id, resource=SNAPSHOT.resource,
        models=SNAPSHOT.models, input=SNAPSHOT.input, language="en", debug=True,
    )
    grant = WorkbenchDebugSkillLookup(run_id=snapshot.run_id, agent_id=7, agent_version=2)
    manager.prepare_debug_conversation = AsyncMock(return_value=DebugConversationIngress(
        snapshot=snapshot, opening_events=[], grant=grant, preserve_image_grant=image_grant,
    ))
    monkeypatch.setattr(conversation_ingress, "prepare_debug_conversation", manager.prepare_debug_conversation)
    release_call = AsyncMock()
    monkeypatch.setattr(conversation_ingress, "run_blocking", release_call)

    async def frames():
        yield b'data: {"type":"text","content":"answer"}\n\n'

    upstream = StreamingResponse(frames(), status_code=status) if status == 200 else JSONResponse({}, status_code=status)
    run = AsyncMock(return_value=upstream)
    monkeypatch.setattr(conversation_ingress, "open_ephemeral_run", run)
    request = object()

    public = await conversation_ingress.open_debug_conversation(PAYLOAD, ACTOR, request, 42)

    assert public.status_code == status
    assert public.headers.get("conversation_id") == ("42" if status == 200 else None)
    manager.prepare_debug_conversation.assert_awaited_once_with(PAYLOAD, ACTOR)
    run.assert_awaited_once_with(request, snapshot, ACTOR)
    admission.assert_not_awaited()
    if release:
        release_call.assert_awaited_once_with(
            "release-workbench-debug-grant", conversation_ingress.release_workbench_debug_grant, grant, ACTOR,
            lane="control-io", owner="runtime",
        )
    else:
        release_call.assert_not_awaited()


@pytest.mark.asyncio
async def test_capacity_rejection_preserves_response_when_local_cleanup_is_deferred(services, monkeypatch):
    manager, admission, replay = services
    cleanup = AsyncMock(side_effect=SQLAlchemyError("database offline"))
    monkeypatch.setattr(conversation_ingress, "run_blocking", cleanup)
    admission.side_effect = AgentRunConcurrencyExceededError()

    response = await conversation_ingress.open_conversation(PAYLOAD, ACTOR)

    assert response.status_code == 429
    assert response.headers["retry-after"] == "1"
    assert response.headers["x-agentos-run-id"] == REFERENCE.run_id
    cleanup.assert_awaited_once_with(
        "agentos-reject-prepared-turn", conversation_ingress.reject_unconfirmed_turn,
        REFERENCE, ACTOR.user_id, ACTOR.tenant_id, lane="run-finalization", owner="runtime",
        error_code="THREAD_POOL_CAPACITY_FULL",
    )
    manager.confirm.assert_not_awaited()
    replay.assert_not_awaited()


@pytest.mark.asyncio
async def test_foreign_admission_receipt_is_never_confirmed(services):
    manager, admit, resume = services
    admit.return_value = REFERENCE.model_copy(update={"conversation_id": 53})

    with pytest.raises(RuntimeServiceUnavailableError, match="Runtime admitted a different"):
        await conversation_ingress.open_conversation(PAYLOAD, ACTOR)

    manager.confirm.assert_not_awaited()
    resume.assert_not_awaited()


@pytest.mark.asyncio
async def test_jiuwen_cursor_rebuilds_native_state_before_public_replay(services, mocker):
    _, _, read = services
    mocker.patch.object(conversation_ingress, "NEXENT_AGENT_CORE", "jiuwen")
    public = mocker.patch.object(conversation_ingress, "present_public_resume", return_value=sentinel.response)
    cursor = AgentResume(**REFERENCE.model_dump(), after_event_id=f"{REFERENCE.run_id}:1")

    result = await conversation_ingress.resume_conversation(cursor, ACTOR)

    assert result is sentinel.response
    assert public.call_args.kwargs["agent_core"] == "jiuwen"
    read.assert_awaited_once_with(cursor, ACTOR)
    await public.call_args.kwargs["replay_from_start"]()
    read.assert_awaited_with(AgentResume(**REFERENCE.model_dump()), ACTOR)


@pytest.mark.asyncio
@pytest.mark.parametrize("already_saved", [True, False], ids=["saved", "pending"])
async def test_cursor_resume_publishes_confirmed_turn_metrics(mocker, already_saved):
    cursor = AgentResume(**REFERENCE.model_dump(), after_event_id=f"{REFERENCE.run_id}:1")
    pending = {"run_id": REFERENCE.run_id, "server_e2e_ms": None}
    metrics = {**pending, "server_e2e_ms": 2400}
    published = {"assistant_message_id": 61, "turn_metrics": metrics}

    async def frames():
        observer_events = [
            {"type": "final_answer", "content": "Remaining answer"},
            {"type": "turn_metrics_pending", "content": pending},
        ]
        for index, event in enumerate(observer_events, 2):
            yield f"id: {REFERENCE.run_id}:{index}\nevent: agentos_observer\ndata: {json.dumps(event)}\n\n"
        yield f'id: {REFERENCE.run_id}:4\nevent: agentos_terminal\ndata: {{"status":"completed"}}\n\n'

    async def inline(_task, function, *args, **kwargs):
        return function(*args, **kwargs)

    turn = SimpleNamespace(
        reference=REFERENCE, assistant_message_id=61, message_index=2, message_source=MessageSource.CHAT,
    )
    mocker.patch.object(conversation_ingress, "NEXENT_AGENT_CORE", "smolagents")
    resume = mocker.patch.object(conversation_ingress, "resume_run", return_value=StreamingResponse(frames()))
    mocker.patch.object(conversation_projection, "_io", side_effect=inline)
    lookup = mocker.patch.object(conversation_projection.store, "read_prepared_turn",
                                return_value=None if already_saved else turn)
    read = mocker.patch.object(conversation_projection, "read_turn_metrics", return_value=published)
    mocker.patch.object(conversation_projection, "get_prepared_projection_receipt", return_value=(61, "completed"))
    acknowledge = mocker.patch.object(conversation_projection, "acknowledge_projection")
    finalize = mocker.patch.object(conversation_projection, "finalize_turn_metrics", return_value=metrics)
    close = mocker.patch.object(conversation_projection.store, "close_turn")

    response = await conversation_ingress.resume_conversation(cursor, ACTOR)
    finalize.assert_not_called()
    wire = [chunk.decode() async for chunk in response.body_iterator]
    events = [json.loads(line[6:]) for chunk in wire for line in chunk.splitlines() if line.startswith("data: ")]

    resume.assert_awaited_once_with(cursor, ACTOR)
    assert events == [
        {"type": "final_answer", "content": "Remaining answer"},
        {"type": "turn_metrics", "content": published},
        {"status": "completed"},
    ]
    lookup.assert_called_once_with(REFERENCE, ACTOR.user_id, ACTOR.tenant_id)
    if already_saved:
        read.assert_called_once_with(REFERENCE, ACTOR.user_id, ACTOR.tenant_id)
        finalize.assert_not_called()
        close.assert_not_called()
    else:
        read.assert_not_called()
        acknowledge.assert_awaited_once_with(REFERENCE, ACTOR)
        finalize.assert_called_once_with(turn)
        close.assert_called_once_with(turn)


@pytest.mark.asyncio
async def test_prepared_cursorless_resume_preserves_control_headers_when_projection_is_unavailable(services, mocker):
    manager, _, _ = services
    mocker.patch.object(conversation_ingress, "resolve_cursorless_plan", return_value=CursorlessConversationResume(
        kind="prepared", cursor=AgentResume(**REFERENCE.model_dump()),
    ))
    manager.project.return_value = False
    public = mocker.patch.object(conversation_ingress, "present_public_resume", return_value=JSONResponse({}))

    response = await conversation_ingress.resume_cursorless_conversation(AgentLegacyResume(conversation_id=42), ACTOR)

    assert response.headers["X-Stream-Status"] == "resumed"
    assert response.headers["run_id"] == REFERENCE.run_id
    assert response.headers["conversation_id"] == "42"
    assert await public.call_args.kwargs["on_terminal"]() is False
    manager.project.assert_awaited_once_with(REFERENCE, ACTOR)


@pytest.mark.asyncio
@pytest.mark.parametrize(("replay_count", "run_id", "status", "use_journal"), [
    ("4", REFERENCE.run_id, None, True),
    ("bad", REFERENCE.run_id, None, False),
    ("4", "b" * 32, None, False),
    ("4", REFERENCE.run_id, 410, False),
])
async def test_cursorless_legacy_replay_validates_journal_before_streaming(services, mocker, replay_count,
                                                                        run_id, status, use_journal):
    _, _, read = services
    cursor = AgentResume(**REFERENCE.model_dump())
    mocker.patch.object(conversation_ingress, "resolve_cursorless_plan", return_value=CursorlessConversationResume(
        kind="legacy", cursor=cursor, last_unit=2,
    ))
    cleanup = AsyncMock()
    read.return_value = JSONResponse({}, headers={REPLAY_COUNT_HEADER: replay_count, "X-AgentOS-Run-ID": run_id},
                                     background=BackgroundTask(cleanup))
    if status:
        read.side_effect = HTTPException(status)
    journal = mocker.patch.object(conversation_ingress, "present_legacy_journal", return_value=sentinel.journal)
    legacy = mocker.patch.object(conversation_ingress, "resume_legacy_run", return_value=sentinel.legacy)
    payload = AgentLegacyResume(conversation_id=42)

    response = await conversation_ingress.resume_cursorless_conversation(payload, ACTOR)

    assert response is (sentinel.journal if use_journal else sentinel.legacy)
    if use_journal:
        journal.assert_called_once_with(read.return_value, run_id, 2, 4)
        legacy.assert_not_awaited()
    else:
        journal.assert_not_called()
        legacy.assert_awaited_once_with(payload, ACTOR)
    assert cleanup.await_count == int(not use_journal and not status)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["fallback", "foreign"])
async def test_cursorless_plan_does_not_subscribe_to_an_unrelated_conversation(services, mocker, kind):
    _, _, read = services
    cursor = AgentResume(conversation_id=53, run_id=REFERENCE.run_id) if kind == "foreign" else None
    plan = CursorlessConversationResume(kind="prepared" if cursor else "fallback", cursor=cursor)
    mocker.patch.object(conversation_ingress, "resolve_cursorless_plan", return_value=plan)
    legacy = mocker.patch.object(conversation_ingress, "resume_legacy_run", return_value=sentinel.legacy)
    payload = AgentLegacyResume(conversation_id=42)

    if cursor:
        with pytest.raises(RuntimeServiceUnavailableError, match="Resolved a different"):
            await conversation_ingress.resume_cursorless_conversation(payload, ACTOR)
        legacy.assert_not_awaited()
    else:
        assert await conversation_ingress.resume_cursorless_conversation(payload, ACTOR) is sentinel.legacy
        legacy.assert_awaited_once_with(payload, ACTOR)
    read.assert_not_awaited()


@pytest.mark.asyncio
async def test_northbound_turn_passes_northbound_run_to_the_native_snapshot(mocker):
    """Northbound chat must mark the prepared resource for download links."""
    preparation = conversation_preparation
    request = AgentRequest(agent_id=7, query="hello")
    payload = CompatibilityConversationRun(
        request=request.model_dump(mode="json"), claimed_run_id=REFERENCE.run_id,
    )

    async def inline(_task, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    mocker.patch.object(preparation, "_io", side_effect=inline)
    mocker.patch.object(
        preparation.store, "allocate_conversation_id", return_value=REFERENCE.conversation_id,
    )
    mocker.patch.object(preparation, "resolve_root_version", return_value=2)
    mocker.patch.object(preparation, "build_evaluation_input", return_value=SNAPSHOT.input)
    compile_snapshot = mocker.patch.object(
        preparation, "compile_native_conversation_snapshot", return_value=SNAPSHOT,
    )
    mocker.patch.object(preparation, "prepare_runtime_monitoring_catalog", return_value=None)
    mocker.patch.object(preparation, "prepare_snapshot_memory", return_value=SNAPSHOT)
    mocker.patch.object(preparation, "_turn_record", return_value=({"query": "hello"}, []))
    mocker.patch.object(preparation, "set_conversation_admission")
    mocker.patch.object(preparation.store, "stage_turn")

    await preparation._stage_claimed(payload, request, ACTOR, northbound=True)

    assert compile_snapshot.call_args.kwargs["northbound_run"] is True
    assert compile_snapshot.call_args.kwargs["local_skill_versions"] is True


@pytest.mark.asyncio
async def test_admission_preserves_local_skill_files_without_serializing_them(services):
    snapshot = LocalPreparedAgentRun.model_validate(SNAPSHOT.model_dump())
    pinned = LocalSkillFiles("tenant", "Example", (("SKILL.md", b"private skill contents"),))
    snapshot._skill_files["revision"] = pinned
    staged = PreparedConversationIngress(snapshot=snapshot.model_copy(), created=True, workbench_version=3, opening_events=[])

    await conversation_ingress.admit_staged_conversation(staged, ACTOR)

    admitted = conversation_ingress.start_prepared_run.await_args.args[0]
    assert admitted._skill_files == {"revision": pinned}
    assert "private skill contents" not in staged.model_dump_json()
    assert not hasattr(PreparedConversationIngress.model_validate_json(staged.model_dump_json()).snapshot, "_skill_files")
