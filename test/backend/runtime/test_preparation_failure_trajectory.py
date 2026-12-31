# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Check trajectory capture at the boundary between preparation and SDK execution."""

import asyncio
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentos.protocol import AgentRunReference, CompatibilityConversationRun
from infrastructure.rdb import first_conversation_submission
from infrastructure.rdb.conversation_admission_state import SavedUserTurn
from runtime.execution import trajectory
from runtime.agentos.conversation import first_turn as first_conversation
from runtime.agentos.prepared import run as prepared_run
from test.backend.app import test_agentos_prepared_run as prepared_fixtures
from test.backend.app.test_agentos_prepared_run import ACTOR, RUN_ID

payload = prepared_fixtures.payload
runtime = prepared_fixtures.runtime


@pytest.fixture
def captured(mocker):
    records = []
    manager = mocker.Mock()
    manager.is_enabled = True
    manager._config.capture_local_traces = True

    @contextmanager
    def start(metadata, *, run_timing):
        span = mocker.Mock()
        records.append((metadata, run_timing.finish(), span))
        yield span

    manager.start_agent_run.side_effect = start
    mocker.patch.object(trajectory, "get_monitoring_manager", return_value=manager)

    async def local_io(task, fn, *args, lane, owner):
        assert (lane, owner) == ("control-io", "runtime")
        return fn(*args)

    mocker.patch.object(trajectory, "run_blocking", side_effect=local_io)
    return records


@pytest.mark.parametrize("phase", ["load", "register", "submit"])
async def test_admitted_failure_before_worker_has_one_safe_root(payload, runtime, captured, mocker, phase):
    if phase == "load":
        failure = HTTPException(422, detail={"code": "AGENTOS_RESOURCE_UNSUPPORTED", "url": "private"})
        runtime.prepare.side_effect = failure
    elif phase == "register":
        failure = RuntimeError("private configuration")
        runtime.registry.register_agent_run.side_effect = failure
    else:
        failure = RuntimeError("private configuration")

        async def rejected(*args, **kwargs):
            raise failure
            yield

        mocker.patch.object(prepared_run, "agent_run", rejected)
    identity = prepared_run.RunIdentity(ACTOR.tenant_id, ACTOR.user_id, 42, RUN_ID)

    with pytest.raises(type(failure)) as received:
        await prepared_run._run_snapshot(payload, ACTOR, identity, runtime.journal())

    assert received.value is failure
    (metadata, timing, span), = captured
    assert (metadata.tenant_id, metadata.user_id, metadata.conversation_id) == ("tenant", "actor", 42)
    assert (metadata.agent_id, metadata.agent_version_no, metadata.query) == (7, 3, "question")
    assert metadata.extra_metadata == {"agentos_run_id": RUN_ID, "core_type": prepared_run.NEXENT_AGENT_CORE}
    assert timing.run_id == RUN_ID and timing.execution_started_at is None
    reason = "Agent runtime preparation failed"
    if phase == "load":
        reason += " (AGENTOS_RESOURCE_UNSUPPORTED)"
    span.set_attribute.assert_any_call("nexent.preparation.failure_reason", reason)
    span.set_attribute.assert_any_call("nexent.business_status", "failed")
    assert "private" not in str(span.mock_calls)


async def test_recording_failure_preserves_original_exception(payload, runtime, captured, mocker):
    failure = RuntimeError("original")
    runtime.prepare.side_effect = failure
    manager = trajectory.get_monitoring_manager()
    manager.start_agent_run.side_effect = OSError("archive unavailable")
    identity = prepared_run.RunIdentity(ACTOR.tenant_id, ACTOR.user_id, 42, RUN_ID)
    with pytest.raises(RuntimeError) as received:
        await prepared_run._run_snapshot(payload, ACTOR, identity, runtime.journal())
    assert received.value is failure


async def test_remote_only_monitoring_does_not_create_a_preparation_root(payload, runtime, captured):
    manager = trajectory.get_monitoring_manager()
    manager._config.capture_local_traces = False
    manager._config.provider = "langfuse"
    manager._config.export_traces = True
    runtime.prepare.side_effect = ValueError("private")
    identity = prepared_run.RunIdentity(ACTOR.tenant_id, ACTOR.user_id, 42, RUN_ID)
    with pytest.raises(ValueError, match="private"):
        await prepared_run._run_snapshot(payload, ACTOR, identity, runtime.journal())
    assert not captured
    trajectory.run_blocking.assert_not_awaited()


@pytest.mark.parametrize("after_handoff", [False, True])
async def test_no_preparation_failure_on_stop_or_after_handoff(payload, runtime, captured, mocker, after_handoff):
    if after_handoff:
        async def failed_worker(info, **kwargs):
            info.thread_future = mocker.Mock()
            raise ValueError("worker failed")
            yield

        mocker.patch.object(prepared_run, "agent_run", failed_worker)
        expected = ValueError
    else:
        runtime.prepare.side_effect = asyncio.CancelledError()
        expected = asyncio.CancelledError
    identity = prepared_run.RunIdentity(ACTOR.tenant_id, ACTOR.user_id, 42, RUN_ID)
    with pytest.raises(expected):
        await prepared_run._run_snapshot(payload, ACTOR, identity, runtime.journal())
    assert not captured


@pytest.mark.parametrize("entrypoint, saved_agent, expected_agent, version", [
    ({"agent_id": 7, "version_no": 3}, None, 7, 3),
    ({"entrypoint": "workbench", "workbench": {"mode": "generic_chat"}}, 11, 11, None),
    ({"entrypoint": "workbench", "workbench": {"mode": "generic_chat"}}, None, None, None),
])
async def test_first_turn_failure_records_only_the_lease_that_persisted_it(
    captured, mocker, entrypoint, saved_agent, expected_agent, version,
):
    request = {"query": "question", **entrypoint}
    job = SimpleNamespace(
        payload=CompatibilityConversationRun(request=request), actor=ACTOR, agent_id=saved_agent,
        reference=AgentRunReference(conversation_id=42, run_id=RUN_ID), source=SavedUserTurn(9, 0, "CHAT"),
    )
    mocker.patch.object(first_conversation, "_stage_claimed", side_effect=HTTPException(
        422, detail={"code": "model_capacity_not_configured", "secret": "private"},
    ))
    persisted = mocker.patch.object(first_conversation, "fail_queued_turn", side_effect=[True, False])

    async def io(task, fn, *args):
        return fn(*args)

    mocker.patch.object(first_conversation, "_io", io)
    await first_conversation._prepare_job(job)
    await first_conversation._prepare_job(job)

    assert persisted.call_count == 2
    (metadata, timing, span), = captured
    assert (metadata.agent_id, metadata.agent_version_no, metadata.conversation_id) == (expected_agent, version, 42)
    assert metadata.extra_metadata["trajectory_source_message_id"] == "9"
    assert timing.run_id == RUN_ID
    span.set_attribute.assert_any_call(
        "nexent.preparation.failure_reason", "First turn preparation failed (model_capacity_not_configured)",
    )


@pytest.mark.parametrize("lease", [None, "old", "current"])
def test_fail_queued_turn_reports_only_a_committed_failure(lease, mocker):
    row = None if lease is None else SimpleNamespace(
        status="first_preparing", prepared_user_turn={"first_lease": lease},
    )
    session = mocker.Mock()
    session.scalar.return_value = row
    mocker.patch.object(first_conversation_submission, "get_db_session", return_value=nullcontext(session))
    insert = mocker.patch.object(first_conversation_submission, "insert_conversation_message")
    job = SimpleNamespace(
        payload=SimpleNamespace(idempotency_key="first-key"), actor=ACTOR, lease="current",
        reference=AgentRunReference(conversation_id=42, run_id=RUN_ID), source=SavedUserTurn(9, 0, "CHAT"),
    )
    saved = first_conversation_submission.fail_queued_turn(job, "model_capacity_not_configured")
    if lease == "current":
        assert saved is True and row.status == "rejected"
        assert row.prepared_user_turn == {"first_user_message_id": 9, "first_error_code": "model_capacity_not_configured"}
        insert.assert_called_once()
    else:
        assert saved is False
        insert.assert_not_called()


@pytest.mark.parametrize("lang, expected", [("zh", "上下文窗口"), ("en", "context window")])
async def test_first_turn_capacity_failure_keeps_safe_explanation_and_original_receipt(captured, mocker, lang, expected):
    from nexent.core.models.capacity_budget import NoSafeInputCapacity

    job = SimpleNamespace(
        payload=CompatibilityConversationRun(request={"query": "test", "agent_id": 7}, language=lang),
        actor=ACTOR, agent_id=7, reference=AgentRunReference(conversation_id=42, run_id=RUN_ID),
        source=SavedUserTurn(9, 0, "CHAT"),
    )
    failure = NoSafeInputCapacity("private URL or provider response")
    mocker.patch.object(first_conversation, "_stage_claimed", side_effect=failure)
    io = mocker.patch.object(first_conversation, "_io", return_value=True)
    await first_conversation._prepare_job(job)
    io.assert_awaited_once_with("first-conversation-failure", first_conversation.fail_queued_turn, job, None)
    (_, _, span), = captured
    attrs = dict(call.args for call in span.set_attribute.call_args_list)
    reason = attrs["nexent.preparation.failure_reason"]
    assert expected in reason and "NoSafeInputCapacity" in reason
    assert "private" not in str(span.mock_calls)


@pytest.mark.parametrize("reason, keyword", [
    ("small_window", "至少需要 2"),
    ("missing_window", "未配置"),
    ("legacy_budget", "旧版"),
])
async def test_runtime_capacity_failure_uses_typed_cause(payload, runtime, captured, reason, keyword):
    from nexent.core.models.capacity_budget import NoSafeInputCapacity

    failure = RuntimeError("private wrapper")
    failure.__cause__ = NoSafeInputCapacity("private detail", reason=reason)
    runtime.prepare.side_effect = failure
    identity = prepared_run.RunIdentity(ACTOR.tenant_id, ACTOR.user_id, 42, RUN_ID)
    with pytest.raises(RuntimeError) as received:
        await prepared_run._run_snapshot(payload.model_copy(update={"language": "zh"}), ACTOR, identity, runtime.journal())
    assert received.value is failure
    (_, _, span), = captured
    attrs = dict(call.args for call in span.set_attribute.call_args_list)
    diagnostic = attrs["nexent.preparation.failure_reason"]
    assert keyword in diagnostic and "NoSafeInputCapacity" in diagnostic
    assert "private" not in str(span.mock_calls)


def test_preparation_diagnostics_accept_only_known_capacity_errors_and_codes():
    from nexent.core.models.capacity_budget import InvalidReservePolicy
    from nexent.core.models.capacity_resolver import InvalidCapacityConfiguration

    for error, text in [
        (InvalidReservePolicy("private"), "预留策略"),
        (InvalidCapacityConfiguration("private"), "模型容量配置"),
    ]:
        reason = trajectory._preparation_reason("first_turn", None, error, "zh")
        assert text in reason and type(error).__name__ in reason
        assert "private" not in reason
    assert trajectory._preparation_reason("first_turn", "private", ValueError("private"), "zh") == (
        "First turn preparation failed"
    )
