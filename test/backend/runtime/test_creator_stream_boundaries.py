# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Creator stream terminals, grant lifetime and authorization before snapshot work."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from agentos.identity import ServicePrincipal
from runtime.agentos.creator import local


ACTOR = ServicePrincipal("user", "tenant")
pytestmark = pytest.mark.asyncio


@pytest.fixture
def request_data():
    return SimpleNamespace(workbench_config=None, conversation_id=None, query="build")


async def test_missing_permission_or_disabled_workbench_blocks_snapshot(mocker, request_data):
    access = mocker.patch.object(local, "run_blocking", return_value=False)
    snapshot = mocker.patch.object(local, "prepare_agent_creator_snapshot")
    with pytest.raises(HTTPException) as denied:
        await local.open_transient_creator(request_data, "agent", ACTOR, "en")
    assert denied.value.status_code == 403
    access.return_value = True
    request_data.workbench_config = {}
    mocker.patch.object(local.environment, "ENABLE_AGENT_WORKBENCH", False)
    with pytest.raises(HTTPException) as disabled:
        await local.open_transient_creator(request_data, "agent", ACTOR, "en")
    assert disabled.value.status_code == 404
    snapshot.assert_not_called()


@pytest.mark.parametrize("error,status", [
    (local.AgentDraftEditError("agent_not_found"), 404),
    (local.AgentDraftEditError("agent_read_only"), 403),
    (local.RunModelControlsError("model_unavailable"), 409),
    (local.WorkbenchError("missing", 404), 404),
    (PermissionError("private"), 403),
    (ValueError("private"), 400),
    (RuntimeError("private"), 500),
])
async def test_creator_public_errors(mocker, request_data, error, status):
    mocker.patch.object(local, "run_blocking", return_value=True)
    with pytest.raises(HTTPException) as caught:
        await local.open_creator_response(request_data, "agent", ACTOR, AsyncMock(side_effect=error))
    assert caught.value.status_code == status and "private" not in str(caught.value.detail)


@pytest.mark.parametrize("mode", ["complete", "boundary", "truncated", "error"])
async def test_agent_frames_and_grant_cleanup(mocker, mode):
    async def frames(*args, **kwargs):
        yield b'data: {"type":"progress"}'
        if mode == "complete":
            yield local._COMPLETE
        elif mode == "boundary":
            yield b'data: {"type":"nl2a"}'
            yield b'data: {"type":"hidden"}'
            yield b'data: {"type":"run_terminal"}'
        elif mode == "error":
            yield local._ERROR + b'{"message":"rejected"}'

    payload = SimpleNamespace(agent_id=7, conversation_id=9, run_id="r", resource_pending=False,
                              input=SimpleNamespace(query="build"))
    grant = mocker.patch.object(local, "run_blocking")
    mocker.patch.object(local, "with_creator_progress", frames)
    result = [frame async for frame in local.agent_creator_stream(payload, ACTOR, initial_frames=[{"type": "start"}])]
    assert "start" in result[0] and "progress" in result[1]
    assert [call.args[0] for call in grant.await_args_list] == ["nl2agent-open-tool-grant", "nl2agent-close-tool-grant"]
    if mode == "boundary":
        assert "run_terminal" in result[-1] and "hidden" not in "".join(result)
    elif mode == "complete":
        assert len(result) == 2
    elif mode == "truncated":
        assert "NL2Agent execution failed" in result[-1]
    else:
        assert "rejected" in result[-1]


@pytest.mark.parametrize("terminal", ["complete", "error", "truncated"])
async def test_skill_frames_require_explicit_terminal(mocker, terminal):
    async def frames(*args):
        yield b'data: {"type":"progress"}'
        if terminal == "error":
            yield local._ERROR + b"denied"
        elif terminal == "complete":
            yield local._COMPLETE

    mocker.patch.object(local, "_local_observer_frames", frames)
    stream = local._skill_observer_events(None, ACTOR)
    assert "progress" in await anext(stream)
    if terminal == "truncated":
        with pytest.raises(RuntimeError, match="terminal"):
            await anext(stream)
    elif terminal == "error":
        assert await anext(stream) == {"type": "agentos_execution_error", "payload": "denied"}
    else:
        with pytest.raises(StopAsyncIteration):
            await anext(stream)
    await stream.aclose()


async def test_transient_conversation_cannot_rebind_target(mocker, request_data):
    request_data.conversation_id = 9
    mocker.patch.object(local, "prepare_agent_creator_snapshot", return_value=SimpleNamespace(agent_id=7))
    mocker.patch.object(local, "run_blocking", side_effect=[True, 3, {"target": {"id": 8}}])
    with pytest.raises(HTTPException) as denied:
        await local.open_transient_creator(request_data, "agent", ACTOR, "en")
    assert denied.value.status_code == 403
