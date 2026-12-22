# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify history, live data and terminal state for existing SSE clients."""

import json
from unittest.mock import AsyncMock, Mock

import pytest

from runtime.agentos.lifecycle import legacy_stream_replay as replay


async def frames(*args, **kwargs):
    yield "history"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["local", "remote", "checkpoint", "missing"])
async def test_resume_channel(mocker, mode):
    manager = Mock()
    channel = Mock(history_size=1, completion_status="completed")
    channel.subscribe_with_history = Mock(side_effect=frames)
    manager.get_channel.return_value = channel if mode == "local" else None
    state = Mock(enabled=True)
    state.read_replay_checkpoint_async = AsyncMock(return_value={"entries": [1]} if mode == "checkpoint" else None)
    state.read_stream_events_async = AsyncMock(return_value=[("1-0", "history")])
    state.wait_for_stream_events_async = AsyncMock(return_value=[("2-0", "live")])
    state.get_stream_status_async = AsyncMock(return_value={})
    state.get_run_state_async = AsyncMock(return_value={"status": "stopped"})
    mocker.patch.object(replay, "subscribe_shared_checkpoint", frames)
    response = replay.replay_legacy_stream(8, "user", 5, channel_manager=manager, state_service=state,
                                           is_remote_running=mode != "missing")
    if mode == "missing":
        assert json.loads(response.body)["status"] == "streaming"
        state.read_stream_events_async.assert_not_called()
        return
    assert response.headers["X-Last-Unit-Index"] == "5"
    chunks = [chunk async for chunk in response.body_iterator]
    assert chunks[0] == replay.STREAM_STATUS_EVENT and chunks[2] == "history"
    if mode == "checkpoint":
        assert len(chunks) == 3
        state.wait_for_stream_events_async.assert_not_called()
    elif mode == "remote":
        state.wait_for_stream_events_async.assert_awaited_once_with(user_id="user", conversation_id=8, last_id="1-0")
        assert chunks[3] == "live" and "stopped" in chunks[-1]
    else:
        assert "completed" in chunks[-1]
        channel.subscribe_with_history.assert_called_once_with(0, include_replay_checkpoint=True)


@pytest.mark.asyncio
async def test_cleanup_targets_original_generation():
    manager = AsyncMock()
    channel = object()
    await replay.cleanup_channel_later(manager, 8, "actor", delay=0, expected_channel=channel)
    manager.remove_channel.assert_awaited_once_with(8, "actor", expected_channel=channel)
