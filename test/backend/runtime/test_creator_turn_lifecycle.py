# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Creator admission, replay reservations and producer cleanup."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from agentos.identity import ServicePrincipal
from runtime.agentos.creator import local, turn


ACTOR = ServicePrincipal("user", "tenant")
KEY = (42, "user")
pytestmark = pytest.mark.asyncio


@pytest.fixture
def creator(mocker):
    request = SimpleNamespace(request_id="once", conversation_id=None, target=None, agent_id=7,
                              model_id=None, query="create", workbench_config=None)
    request.model_copy = lambda: SimpleNamespace(**vars(request))
    mocker.patch.object(turn, "_requests", {})
    mocker.patch.object(turn, "_active", {})
    mocker.patch.object(turn.environment, "NEXENT_RECOVERY_MODE", "single")
    state = mocker.patch.object(turn, "state", enabled=False)
    for method in ("claim_creator_run_async", "mark_stream_completed_async", "_run_managed",
                   "creator_lease_async", "creator_worker_state_async", "bind_execution_message_async",
                   "acquire_idempotency_async", "release_idempotency_async", "is_execution_cancelled_async",
                   "is_cancelled_async"):
        setattr(state, method, AsyncMock(return_value=True))
    state.creator_worker_state_async.return_value = "sealed"
    mocker.patch.object(local, "run_blocking", return_value=True)
    channel = Mock(durable_event_count=2, publish=AsyncMock())
    manager = mocker.patch.object(turn, "streaming_channel_manager")
    manager.get_or_create_channel = AsyncMock(return_value=channel)
    manager.remove_channel = AsyncMock()
    calls = {
        "creator-find-executor": 3,
        "creator-create-history": 42,
        "creator-stage-turn": SimpleNamespace(assistant_message_id=11, source_message_id=10),
        "creator-mark-running": True,
    }

    async def dispatch(task, function, *args, **kwargs):
        return calls.get(task)

    mocker.patch.object(turn, "run_blocking", side_effect=dispatch)
    mocker.patch.object(turn, "prepare_agent_creator_snapshot", return_value=Mock())
    mocker.patch.object(turn, "track_execution")
    mocker.patch.object(turn, "untrack_execution")
    mocker.patch.object(turn, "adapt_nexent_stream")
    mocker.patch.object(turn, "CreatorStream")
    mocker.patch.object(turn, "agent_creator_stream", return_value=SimpleNamespace(aclose=AsyncMock()))
    return SimpleNamespace(request=request, channel=channel, state=state, calls=calls)


@pytest.mark.parametrize("failure,status", [(None, "completed"), (ValueError, "failed"), (asyncio.CancelledError, "stopped")])
async def test_producer_settles_once_and_releases_channel(creator, mocker, failure, status):
    async def frames(*args, **kwargs):
        yield "data: {}"
        if failure:
            raise failure()

    mocker.patch.object(turn, "checkpoint_creator_stream", frames)
    response = await turn.open_persisted_creator(creator.request, "agent", ACTOR, "en")
    assert response.headers["conversation_id"] == "42"
    await asyncio.gather(*tuple(turn.agent_stream_producer_tasks))
    creator.channel.complete.assert_called_once_with(status)
    creator.state.mark_stream_completed_async.assert_awaited_once_with(
        "user", 42, status, generation=response.headers["run_id"], event_count=2,
    )
    assert KEY not in turn._active
    with pytest.raises(HTTPException) as caught:
        await turn.open_persisted_creator(creator.request, "agent", ACTOR, "en")
    assert caught.value.status_code == 409


@pytest.mark.parametrize("failure", ["store", "claim", "bind", "running"])
async def test_distributed_rejection_does_not_keep_local_ownership(creator, failure):
    turn.environment.NEXENT_RECOVERY_MODE = "fixed_replicas"
    creator.state.enabled = failure != "store"
    creator.state.claim_creator_run_async.return_value = failure != "claim"
    creator.state.bind_execution_message_async.return_value = failure != "bind"
    creator.calls["creator-mark-running"] = failure != "running"
    expected = turn.AgentRunAlreadyActiveError if failure == "claim" else turn.RuntimeCoordinationUnavailableError
    with pytest.raises(expected):
        await turn._admit(creator.request, "agent", ACTOR, "en")
    assert not turn._active
    if failure == "claim":
        creator.state.release_idempotency_async.assert_awaited_once()
    elif failure != "store":
        turn.untrack_execution.assert_called_once()
        creator.state.mark_stream_completed_async.assert_awaited_once()


async def test_history_denial_and_wrong_target_release_request(creator):
    creator.request.conversation_id = 42
    creator.request.agent_id = None
    with pytest.raises(PermissionError):
        await turn._admit(creator.request, "agent", ACTOR, "en")
    creator.calls["creator-read-history"] = {"target": {"type": "skill", "id": 7}}
    with pytest.raises(ValueError, match="target type"):
        await turn._admit(creator.request, "agent", ACTOR, "en")
    assert not turn._requests and not turn._active


async def test_missing_executor_or_target_cannot_stage(creator):
    creator.request.agent_id = None
    with pytest.raises(ValueError, match="editable"):
        await turn._admit(creator.request, "agent", ACTOR, "en")
    creator.calls["creator-find-executor"] = None
    with pytest.raises(HTTPException) as caught:
        await turn._admit(creator.request, "agent", ACTOR, "en")
    assert caught.value.status_code == 409
    creator.state.claim_creator_run_async.assert_not_awaited()


async def test_expired_request_and_stop_generation(creator):
    turn._requests["old"] = -1
    assert await turn._claim_request("old")
    assert turn.stop_local_creator(42, ACTOR, None) is None
    turn._active[KEY] = ("new", None)
    assert turn.stop_local_creator(42, ACTOR, "new") is None
    task = Mock()
    task.cancelling.side_effect = [False, True]
    turn._active[KEY] = ("new", task)
    assert not turn.stop_local_creator(42, ACTOR, "old")
    task.cancel.assert_not_called()
    assert turn.stop_local_creator(42, ACTOR, "new")
    assert turn.stop_local_creator(42, ACTOR, "new")
    task.cancel.assert_called_once()


@pytest.mark.parametrize("durable,alive", [(None, True), ("execution", False), ("execution", RuntimeError("offline"))])
async def test_watch_stops_on_cancellation_or_lost_lease(creator, durable, alive):
    if isinstance(alive, Exception):
        creator.state.creator_lease_async.side_effect = alive
    else:
        creator.state.creator_lease_async.return_value = alive
    task = Mock()
    await turn._watch(KEY, "run", durable, task)
    task.cancel.assert_called_once()


async def test_retried_message_restores_preferences(creator, mocker):
    request = creator.request
    request.retry_user_message_id = 1
    request.retry_message_index = None
    request.minio_files = []
    history = {"message_records": [{"role": "assistant", "message_index": 2, "status": "stopped"}],
               "model_parameter_preferences": {"7": {"top_p": 0.5}}, "selected_model_id": 7}
    mocker.patch.object(turn, "creator_retry_turn", return_value=({"message_index": 1}, 2))
    context = mocker.patch.object(turn, "creator_history_context", return_value=[])
    turn._apply_history(request, history, "run")
    assert request._resume_confirmed_requirements and request.model_id == 7
    assert request._runtime_model_parameter_preferences["7"]["top_p"] == 0.5
    context.assert_called_once_with(history, 1)


async def test_only_root_terminal_frames_change_status(mocker):
    mocker.patch.object(turn, "is_runtime_event", return_value=True)
    assert turn._event_status(": ping", "completed") == "completed"
    assert turn._event_status('data: {"type":"error"}', "completed") == "failed"
    assert turn._event_status('data: {"type":"run_terminal","status":"stopped"}', "completed") == "stopped"
    assert turn._event_status('data: {"type":"run_terminal","invocation_id":"child","status":"failed"}', "completed") == "completed"
