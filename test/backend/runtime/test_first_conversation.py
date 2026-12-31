# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, sentinel

import pytest
from fastapi import HTTPException
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadQueueTimedOut
from nexent.core.model_service.profiles.outlet_storage import ProfileStorageError
from nexent.core.models.capacity_resolver import ProviderCapabilityUnknown
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import StreamingResponse

from contracts.agent.requests import AgentRequest, WorkbenchSessionConfig
from agentos.protocol import AgentResume, AgentRunReference, CompatibilityConversationRun
from contracts.constants import environment
from contracts.constants.constants import DEFAULT_EN_TITLE
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import (
    AppException,
    RuntimeMetadataVersionConflict,
    WorkbenchConfigVersionConflict,
    WorkbenchError,
)
from agentos.identity import ServicePrincipal
from infrastructure.rdb.agent_admission import AdmissionRequestConflict, AdmissionScopeError
from infrastructure.rdb.conversation_admission_state import SavedUserTurn
from infrastructure.rdb.first_conversation_submission import FirstTurnJob
from infrastructure.workbench_credentials import conversation_mount_scope, protect_workbench_config
from runtime.agentos.conversation import first_turn as first_conversation
from runtime.agentos.conversation import preparation as conversation_preparation

ACTOR = ServicePrincipal("owner", "tenant")
KEY = "first-" + "4" * 32
RUN_ID = "a" * 32


@pytest.fixture
def store(monkeypatch):
    receipt = {"conversation_id": 7, "run_id": RUN_ID, "status": "queued", "user_message_id": 42}
    enqueue = Mock(return_value=(receipt, "hello"))
    prepare = AsyncMock()
    monkeypatch.setattr(first_conversation, "_first_turn_settings", Mock(return_value=(9, None, {})))
    monkeypatch.setattr(first_conversation, "enqueue_first_turn", enqueue)
    monkeypatch.setattr(first_conversation, "_stage_claimed", prepare)
    monkeypatch.setattr(first_conversation, "generate_first_title", AsyncMock())

    async def io(_task, fn, *args):
        return fn(*args)

    monkeypatch.setattr(first_conversation, "_io", io)
    return enqueue, prepare, receipt


@pytest.mark.asyncio
async def test_first_message_acknowledges_durable_conversation_and_names_it_after_disconnect(store):
    enqueue, prepare, _ = store
    allow_completion = asyncio.Event()
    title_completed = asyncio.Event()

    async def generate(*args):
        await allow_completion.wait()
        title_completed.set()

    generate_title = first_conversation.generate_first_title
    generate_title.side_effect = generate
    request = AgentRequest(query="hello", agent_id=9)
    payload = CompatibilityConversationRun(request=request.model_dump(mode="json"), idempotency_key=KEY)

    response = await first_conversation.open_first_conversation(payload, request, ACTOR)

    assert response.headers["conversation_id"] == "7"
    assert response.headers["X-User-Message-Id"] == "42"
    assert response.headers["run_id"] == RUN_ID
    assert response.headers["X-Conversation-Title-Managed"] == "true"
    first_event = await anext(response.body_iterator)
    assert json.loads(first_event.removeprefix("data: ")) == {
        "type": "conversation_created", "content": {"conversation_id": 7, "title_managed": True},
    }
    enqueue.assert_called_once()
    prepare.assert_not_awaited()
    assert not title_completed.is_set()
    await response.body_iterator.aclose()
    allow_completion.set()
    await asyncio.wait_for(title_completed.wait(), timeout=1)
    generate_title.assert_awaited_once_with(7, "hello", payload.language, ACTOR)


@pytest.mark.asyncio
@pytest.mark.parametrize("question", [None, "", "  "])
async def test_replay_or_blank_message_does_not_schedule_a_title(store, question):
    enqueue, _, receipt = store
    enqueue.return_value = (receipt, question)
    request = AgentRequest(query="hello", agent_id=9)
    payload = CompatibilityConversationRun(request=request.model_dump(mode="json"), idempotency_key=KEY)

    response = await first_conversation.open_first_conversation(payload, request, ACTOR)

    assert response.headers["conversation_id"] == "7"
    first_conversation.generate_first_title.assert_not_called()
    await response.body_iterator.aclose()


@pytest.mark.asyncio
async def test_first_message_rejects_key_reuse_with_different_body(store):
    enqueue, prepare, _ = store
    enqueue.side_effect = AdmissionRequestConflict
    request = AgentRequest(query="different", agent_id=9)
    payload = CompatibilityConversationRun(request=request.model_dump(mode="json"), idempotency_key=KEY)

    with pytest.raises(HTTPException) as failure:
        await first_conversation.open_first_conversation(payload, request, ACTOR)

    assert failure.value.status_code == 409
    assert failure.value.detail["code"] == "AGENTOS_IDEMPOTENCY_CONFLICT"
    prepare.assert_not_awaited()
    first_conversation.generate_first_title.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [None, "model_capacity_not_configured"])
async def test_first_stream_keeps_the_receipt_when_preparation_fails(store, monkeypatch, code):
    receipt = {"conversation_id": 7, "run_id": RUN_ID, "status": "failed", "error_code": code}
    resumed = AsyncMock()
    monkeypatch.setattr(first_conversation, "resume_run", resumed)

    frames = [frame async for frame in first_conversation._first_events(receipt, ACTOR, KEY)]

    assert "conversation_created" in frames[0]
    expected = {"type": "error", "content": first_conversation.SAFE_AGENT_STREAM_ERROR_MESSAGE}
    if code is not None:
        expected["code"] = code
    assert json.loads(frames[1].removeprefix("data: ")) == expected
    resumed.assert_not_awaited()


def test_first_workbench_turn_uses_the_published_agent(monkeypatch):
    published = Mock(side_effect=[{"agent_id": 23}, None])
    monkeypatch.setattr(first_conversation, "read_published_workbench_main", published)
    request = AgentRequest(query="question", entrypoint="workbench", workbench=WorkbenchSessionConfig(mode="generic_chat"))

    assert first_conversation._first_turn_settings(request, ACTOR) == (23, None, {})
    with pytest.raises(HTTPException) as failure:
        first_conversation._first_turn_settings(request, ACTOR)
    assert (failure.value.status_code, failure.value.detail["code"]) == (404, "WORKBENCH_MAIN_UNAVAILABLE")


def test_first_ordinary_turn_validates_the_requested_agent_version(monkeypatch):
    resolve = Mock()
    monkeypatch.setattr(first_conversation, "resolve_root_version", resolve)

    with pytest.raises(HTTPException) as failure:
        first_conversation._first_turn_settings(AgentRequest(query="question"), ACTOR)
    assert failure.value.status_code == 422
    resolve.assert_not_called()

    request = AgentRequest(query="question", agent_id=23, version_no=3)
    assert first_conversation._first_turn_settings(request, ACTOR) == (23, None, {})
    resolve.assert_called_once_with(23, ACTOR.tenant_id, 3, is_debug=False)


@pytest.mark.parametrize("workbench", [False, True])
def test_queued_model_choices_are_scoped_before_preparation(monkeypatch, workbench):
    agent = {"model_ids": [2]}
    lookup = Mock(return_value=agent)
    model = Mock(return_value={"model_type": "llm"})
    profile = Mock(return_value=SimpleNamespace(identity=SimpleNamespace(model_type="llm")))
    monkeypatch.setattr(first_conversation, "read_published_workbench_main", lambda: {"agent_id": 23})
    monkeypatch.setattr(conversation_preparation, "search_agent_info_by_agent_id", lookup)
    monkeypatch.setattr(conversation_preparation, "get_model_by_model_id", model)
    monkeypatch.setattr(conversation_preparation, "get_resolved_model_record", profile)
    monkeypatch.setattr(conversation_preparation, "model_service_references", lambda: {})
    monkeypatch.setattr(conversation_preparation, "merge_conversation_parameters", Mock())
    prefs = {"2": {"temperature": 0.4, "top_p": 0.8}}
    target = ({"entrypoint": "workbench", "workbench": WorkbenchSessionConfig(mode="generic_chat")}
              if workbench else {"agent_id": 23, "version_no": 3})
    request = AgentRequest(query="hello", model_id=2, model_parameter_preferences=prefs, **target)
    assert first_conversation._first_turn_settings(request, ACTOR) == (23, 2, prefs)
    model.assert_called_once_with(2, ACTOR.tenant_id)
    profile.assert_called_once_with(2, ACTOR.tenant_id, registered_references={})
    if workbench:
        lookup.assert_not_called()
    else:
        lookup.assert_called_once_with(23, ACTOR.tenant_id, 3)
        agent["model_ids"] = [1]
        assert first_conversation._first_turn_settings(request, ACTOR) == (23, None, {})
        agent["model_ids"] = [2]
    profile.side_effect = ProfileStorageError()
    assert first_conversation._first_turn_settings(request, ACTOR) == (23, None, {})
    profile.side_effect = None
    profile.return_value = None
    assert first_conversation._first_turn_settings(request, ACTOR) == (23, None, {})
    selection = request.model_copy(update={"model_parameter_preferences": {}})
    assert first_conversation._first_turn_settings(selection, ACTOR) == (23, 2, {})
    if not workbench:
        agent["model_ids"] = [1]
        assert first_conversation._first_turn_settings(selection, ACTOR) == (23, None, {})
        agent["model_ids"] = [2]
    model.return_value = None
    assert first_conversation._first_turn_settings(selection, ACTOR) == (23, None, {})
    assert request.model_id == 2 and request.model_parameter_preferences == prefs


@pytest.mark.asyncio
@pytest.mark.parametrize(("effect", "status"), [(None, 404), (AdmissionScopeError(), 404), (SQLAlchemyError(), 503)])
async def test_read_receipt_maps_missing_foreign_and_unavailable_records(monkeypatch, effect, status):
    read = Mock(return_value=None, side_effect=effect)
    monkeypatch.setattr(first_conversation, "read_submission", read)

    async def execute(_task, call, *args, **kwargs):
        return call(*args)

    blocking = AsyncMock(side_effect=execute)
    monkeypatch.setattr(first_conversation, "run_blocking", blocking)

    with pytest.raises(HTTPException) as failure:
        await first_conversation.first_submission_status(ACTOR, KEY)

    assert failure.value.status_code == status
    code = "AGENTOS_SUBMISSION_NOT_FOUND" if status == 404 else "AGENTOS_ADMISSION_UNAVAILABLE"
    assert failure.value.detail == {"code": code}
    read.assert_called_once_with(ACTOR, KEY)
    blocking.assert_awaited_once_with("first-conversation-status", read, ACTOR, KEY, lane="control-io", owner="runtime")


@pytest.mark.asyncio
async def test_queued_stream_replays_and_projects_the_admitted_run(store, monkeypatch):
    _, _, receipt = store
    opening = {"type": "workbench_config_resolved", "content": {"config_version": 1}}
    read = Mock(return_value={**receipt, "status": "admitted", "opening_events": [opening]})
    monkeypatch.setattr(first_conversation, "read_submission", read)
    monkeypatch.setattr(first_conversation, "QUEUE_POLL_SECONDS", 0)
    published = {"assistant_message_id": 61, "turn_metrics": {"run_id": RUN_ID, "server_e2e_ms": 2400}}
    project = AsyncMock(return_value=published)
    monkeypatch.setattr(first_conversation, "project_conversation", project)

    async def events():
        yield f'id: {RUN_ID}:1\nevent: agentos_observer\ndata: {{"type":"text","content":"answer"}}\n\n'
        yield f'id: {RUN_ID}:2\nevent: agentos_terminal\ndata: {{"status":"completed"}}\n\n'

    resume = AsyncMock(return_value=StreamingResponse(events(), headers={"X-AgentOS-Run-ID": RUN_ID}))
    monkeypatch.setattr(first_conversation, "resume_run", resume)
    frames = [frame async for frame in first_conversation._first_events(receipt, ACTOR, KEY)]
    content = "".join(frame.decode() if isinstance(frame, bytes) else frame for frame in frames)

    assert frames[0].startswith('data: {"type": "conversation_created"')
    assert "workbench_config_resolved" in content
    assert '{"type":"text","content":"answer"}' in content
    public_events = [json.loads(line[6:]) for line in content.splitlines() if line.startswith("data: ")]
    assert {"type": "turn_metrics", "content": published} in public_events
    assert "agentos_terminal" in content
    read.assert_called_once_with(ACTOR, KEY)
    cursor = AgentResume(conversation_id=7, run_id=RUN_ID)
    resume.assert_awaited_once_with(cursor, ACTOR)
    project.assert_awaited_once_with(cursor, ACTOR)


@pytest.mark.asyncio
async def test_stopped_first_stream_reports_stop_without_opening_replay(store, monkeypatch):
    _, _, receipt = store
    resume = AsyncMock()
    monkeypatch.setattr(first_conversation, "resume_run", resume)

    frames = [frame async for frame in first_conversation._first_events({**receipt, "status": "stopped"}, ACTOR, KEY)]

    assert len(frames) == 2
    assert frames[1] == 'event: stream_status\ndata: {"status":"stopped"}\n\n'
    resume.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("failure", "code", "message"), [
    (ThreadCapacityExceeded("control-io", 48, 32), "THREAD_POOL_CAPACITY_FULL",
     "The thread pool is at capacity. Please reconnect shortly."),
    (ThreadQueueTimedOut("control-io", 3), "THREAD_POOL_QUEUE_TIMEOUT", "Thread pool queue wait timed out."),
])
async def test_first_stream_can_reconnect_after_thread_pool_failure(store, mocker, failure, code, message):
    _, _, receipt = store
    resume = mocker.patch.object(first_conversation, "resume_run", side_effect=failure)
    project = mocker.patch.object(first_conversation, "project_conversation")

    frames = [
        frame async for frame in first_conversation._first_events({**receipt, "status": "admitted"}, ACTOR, KEY)
    ]

    assert len(frames) == 2
    assert json.loads(frames[0].removeprefix("data: "))["type"] == "conversation_created"
    assert json.loads(frames[1].removeprefix("data: ")) == {
        "type": "error", "content": message, "code": code, "retryable": True,
    }
    resume.assert_awaited_once_with(AgentResume(conversation_id=7, run_id=RUN_ID), ACTOR)
    project.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, HTTPException(503)])
async def test_rejected_replay_returns_safe_stream_error(store, monkeypatch, failure):
    _, _, receipt = store
    resume = AsyncMock(side_effect=failure, return_value=StreamingResponse(iter(()), status_code=503))
    monkeypatch.setattr(first_conversation, "resume_run", resume)
    frames = [frame async for frame in first_conversation._first_events({**receipt, "status": "admitted"}, ACTOR, KEY)]

    assert len(frames) == 2
    assert json.loads(frames[1].removeprefix("data: ")) == {
        "type": "error", "content": first_conversation.SAFE_AGENT_STREAM_ERROR_MESSAGE,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(("failure", "status", "code"), [
    (AdmissionScopeError(), 404, "AGENTOS_RUN_NOT_FOUND"),
    (SQLAlchemyError(), 503, "AGENTOS_ADMISSION_UNAVAILABLE"),
])
async def test_first_turn_rejects_failed_admission_without_scheduling_title(store, failure, status, code):
    enqueue, _, _ = store
    enqueue.side_effect = failure
    request = AgentRequest(query="question", agent_id=9)
    payload = CompatibilityConversationRun(request=request.model_dump(mode="json"), idempotency_key=KEY)

    with pytest.raises(HTTPException) as rejected:
        await first_conversation.open_first_conversation(payload, request, ACTOR)

    assert (rejected.value.status_code, rejected.value.detail) == (status, {"code": code})
    first_conversation.generate_first_title.assert_not_called()


@pytest.mark.asyncio
async def test_first_turn_validates_before_enqueueing(store, monkeypatch):
    enqueue, _, _ = store
    request = AgentRequest(query="question", agent_id=9)
    payload = CompatibilityConversationRun(request=request.model_dump(mode="json"), idempotency_key=KEY)
    with pytest.raises(HTTPException) as existing:
        await first_conversation.open_first_conversation(payload, request.model_copy(update={"conversation_id": 7}), ACTOR)
    assert existing.value.status_code == 422

    monkeypatch.setattr(first_conversation, "MAX_REQUEST_BYTES", 1)
    with pytest.raises(HTTPException) as oversized:
        await first_conversation.open_first_conversation(payload, request, ACTOR)
    assert oversized.value.status_code == 413
    enqueue.assert_not_called()


@pytest.mark.asyncio
async def test_first_receipt_omits_missing_message_header_and_uses_english_title(store):
    enqueue, _, receipt = store
    enqueue.return_value = ({**receipt, "user_message_id": None}, None)
    request = AgentRequest(query="question", agent_id=9)
    payload = CompatibilityConversationRun(request=request.model_dump(mode="json"), language="en", idempotency_key=KEY)
    response = await first_conversation.open_first_conversation(payload, request, ACTOR)

    assert response.headers["conversation_id"] == "7"
    assert "X-User-Message-Id" not in response.headers
    enqueue.assert_called_once_with(payload, request, ACTOR, 9, DEFAULT_EN_TITLE, None, {})
    await response.body_iterator.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(("failure", "code"), [
    (None, None),
    (ProviderCapabilityUnknown("private"), "model_capacity_not_configured"),
    (HTTPException(422, detail={"code": "model_capacity_not_configured"}), "model_capacity_not_configured"),
    (HTTPException(409, detail={"code": "model_unavailable", "details": "private"}), "model_unavailable"),
    (HTTPException(422, detail={"code": "RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE"}), "RUNTIME_SKILL_DEPENDENCY_UNAVAILABLE"),
    (RuntimeMetadataVersionConflict(2), "CHAT_METADATA_VERSION_CONFLICT"),
    (AppException(ErrorCode.CHAT_METADATA_VERSION_CONFLICT), "CHAT_METADATA_VERSION_CONFLICT"),
    (AppException(ErrorCode.CHAT_METADATA_INVALID), None),
    (WorkbenchConfigVersionConflict(2, {"mode": "generic_chat"}), "WORKBENCH_CONFIG_VERSION_CONFLICT"),
    (WorkbenchError("WORKBENCH_KNOWLEDGE_UNAVAILABLE"), "WORKBENCH_KNOWLEDGE_UNAVAILABLE"),
    (WorkbenchError("internal_error"), None),
    (HTTPException(422, detail={"code": "another_error"}), None),
    (HTTPException(503, detail="private"), None),
    (ThreadCapacityExceeded("control-io", 48, 32), "THREAD_POOL_CAPACITY_FULL"),
    (ThreadQueueTimedOut("control-io", 3), "THREAD_POOL_QUEUE_TIMEOUT"),
])
async def test_preparation_admits_or_records_safe_first_turn_failure(store, monkeypatch, failure, code):
    _, prepare, _ = store
    prepare.return_value = sentinel.prepared
    admit = AsyncMock(side_effect=failure)
    fail = Mock(return_value=False)
    finalize = AsyncMock(side_effect=lambda _name, fn, *args, **_kwargs: fn(*args))
    monkeypatch.setattr(first_conversation, "admit_staged_conversation", admit)
    monkeypatch.setattr(first_conversation, "fail_queued_turn", fail)
    monkeypatch.setattr(first_conversation, "run_blocking", finalize)
    payload = CompatibilityConversationRun(request={"query": "question", "agent_id": 9}, idempotency_key=KEY)
    job = SimpleNamespace(payload=payload, actor=ACTOR, reference=SimpleNamespace(run_id=RUN_ID))

    await first_conversation._prepare_job(job)

    prepare.assert_awaited_once_with(payload, AgentRequest(query="question", agent_id=9), ACTOR, first_job=job)
    admit.assert_awaited_once_with(sentinel.prepared, ACTOR)
    if failure is None:
        fail.assert_not_called()
    else:
        fail.assert_called_once_with(job, code)
    if code in {"THREAD_POOL_CAPACITY_FULL", "THREAD_POOL_QUEUE_TIMEOUT"}:
        finalize.assert_awaited_once_with(
            "first-conversation-failure", fail, job, code, lane="run-finalization", owner="runtime",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(("code", "public_code"), [
    ("model_unavailable", "model_unavailable"),
    ("AGENTOS_ATTACHMENT_FORBIDDEN", None),
])
async def test_first_failure_keeps_diagnostic_codes_separate_from_receipts(store, monkeypatch, code, public_code):
    _, prepare, _ = store
    failure = HTTPException(409, detail={"code": code})
    prepare.side_effect = failure
    fail = Mock(return_value=True)
    capture = AsyncMock()
    monkeypatch.setattr(first_conversation, "fail_queued_turn", fail)
    monkeypatch.setattr(first_conversation, "record_preparation_failure", capture)
    payload = CompatibilityConversationRun(request={"query": "question", "agent_id": 9}, idempotency_key=KEY)
    job = FirstTurnJob(payload, ACTOR, AgentRunReference(run_id=RUN_ID, conversation_id=7),
                       SavedUserTurn(42, 0, "CHAT"), "lease", agent_id=9)

    await first_conversation._prepare_job(job)

    fail.assert_called_once_with(job, public_code)
    capture.assert_awaited_once()
    assert capture.await_args.args[2:] == ("first_turn", code)
    assert capture.await_args.kwargs["failure"] is failure


@pytest.mark.asyncio
@pytest.mark.parametrize("conversation_id", [7, 8])
async def test_first_worker_restores_credentials_only_for_the_queued_conversation(store, monkeypatch, conversation_id):
    _, prepare, _ = store
    monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-first-turn-key")
    admit = AsyncMock()
    fail = Mock(return_value=True)
    capture = AsyncMock()
    monkeypatch.setattr(first_conversation, "record_preparation_failure", capture)
    monkeypatch.setattr(first_conversation, "admit_staged_conversation", admit)
    monkeypatch.setattr(first_conversation, "fail_queued_turn", fail)
    config = WorkbenchSessionConfig.model_validate({
        "mode": "generic_chat",
        "skill_mounts": [{"skill_id": 3, "config_values": {"password": "synthetic-only", "limit": 2}}],
    })
    stored = protect_workbench_config(config.model_dump(mode="json"), conversation_mount_scope(ACTOR.user_id, 7))
    payload = CompatibilityConversationRun(
        request={"query": "question", "entrypoint": "workbench", "workbench": stored}, idempotency_key=KEY,
    )
    job = FirstTurnJob(payload, ACTOR, AgentRunReference(run_id=RUN_ID, conversation_id=conversation_id),
                       SavedUserTurn(42, 0, "CHAT"), "lease", agent_id=9)

    await first_conversation._prepare_job(job)

    assert "synthetic-only" not in payload.model_dump_json()
    if conversation_id == 7:
        request = AgentRequest(query="question", entrypoint="workbench", workbench=config)
        prepare.assert_awaited_once_with(payload, request, ACTOR, first_job=job)
        admit.assert_awaited_once_with(prepare.return_value, ACTOR)
        fail.assert_not_called()
        capture.assert_not_awaited()
    else:
        prepare.assert_not_awaited()
        admit.assert_not_awaited()
        fail.assert_called_once_with(job, None)
        capture.assert_awaited_once()
        metadata, timing, stage, _ = capture.await_args.args
        assert (metadata.conversation_id, metadata.agent_id, timing.run_id, stage) == (8, 9, RUN_ID, "first_turn")
        assert metadata.extra_metadata["trajectory_source_message_id"] == "42"
        assert "synthetic-only" not in str(metadata)


@pytest.mark.asyncio
async def test_recovery_keeps_processing_after_a_transient_claim_error(store, monkeypatch, caplog):
    claim = Mock(side_effect=[SQLAlchemyError(), [sentinel.job], asyncio.CancelledError()])
    prepare = AsyncMock()
    monkeypatch.setattr(first_conversation, "take_queued_turns", claim)
    monkeypatch.setattr(first_conversation, "_prepare_job", prepare)
    monkeypatch.setattr(first_conversation, "QUEUE_POLL_SECONDS", 0)

    with pytest.raises(asyncio.CancelledError):
        await first_conversation.recover_first_turns()

    assert claim.call_count == 3
    prepare.assert_awaited_once_with(sentinel.job)
    assert "Could not recover first conversation turns" in caplog.text
