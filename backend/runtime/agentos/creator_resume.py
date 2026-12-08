# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resume Creator streams using Runtime's own database and Redis access."""

import re
from functools import partial

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from contracts.constants import environment
from contracts.errors.exceptions import RuntimeCoordinationUnavailableError
from infrastructure.agent_output.creator_replay import resume_legacy_creator, resume_owned_creator
from infrastructure.agent_output.nexent_output import adapt_nexent_stream
from infrastructure.agent_output.stream import ClosingStreamingResponse
from infrastructure.agent_stream_channels import streaming_channel_manager
from infrastructure.rdb.agent_execution import ACTIVE, find_owned_agent_execution
from infrastructure.rdb.creator_access import authorize_creator_target
from infrastructure.rdb.creator_history import checkpoint_creator_message, read_creator_history, read_creator_message_units
from infrastructure.rdb.system_agent_records import find_system_creator_id
from infrastructure.redis.run_state import creator_runtime_state_service as replay_state
from nexent.core.concurrency import ThreadManagerError, run_blocking
from runtime.agentos.creator_local import open_creator_response


async def _dispatch(task, function, *args, **kwargs):
    try:
        return await run_blocking(task, function, *args, lane="control-io", owner="runtime", **kwargs)
    except (SQLAlchemyError, ThreadManagerError) as exc:
        raise RuntimeCoordinationUnavailableError("Creator history is unavailable") from exc


async def _read_snapshot(user_id, conversation_id, execution_id):
    try:
        return await replay_state.read_execution_stream_async(user_id, conversation_id, execution_id)
    except (RedisError, RuntimeError, ThreadManagerError) as exc:
        raise RuntimeCoordinationUnavailableError("Creator replay coordination is unavailable") from exc


def _latest_assistant(history):
    return max(
        (message for message in history["message_records"] if message["role"] == "assistant"),
        key=lambda message: message["message_id"], default=None,
    )


async def _unavailable():
    yield 'event: stream_status\ndata: {"status":"stopped","replay_unavailable":true}\n\n'


async def _durable_replay(request, actor, scope, load_history, read_units):
    conversation_id, user_id = request.conversation_id, actor.user_id
    expected = request.resume_message_id

    async def find_owned(*, active_only=False):
        return await _dispatch(
            "creator-owned-execution", find_owned_agent_execution, actor.tenant_id, user_id, conversation_id,
            agent_scope=scope, active_only=active_only,
        )

    owned = await find_owned()
    execution_id, snapshot = None, None
    if owned is not None:
        execution_id, status, _ = owned
        snapshot = await _read_snapshot(user_id, conversation_id, execution_id)
        if snapshot is None and status in ACTIVE:
            if expected is not None:
                return _unavailable(), None
            raise RuntimeCoordinationUnavailableError("Creator replay is not ready")
    else:
        state = await replay_state.get_run_state_async(user_id, conversation_id)
        generation = state.get("generation") or ""
        if re.fullmatch(r"execution:[1-9][0-9]{0,9}", generation):
            legacy_id = int(generation.removeprefix("execution:"))
            candidate = await _read_snapshot(user_id, conversation_id, legacy_id)
            if candidate and candidate["generation"] == generation and candidate["terminal_status"]:
                if await find_owned() is not None:
                    raise RuntimeCoordinationUnavailableError("Creator replay changed during lookup")
                execution_id, snapshot = legacy_id, candidate

    if snapshot is None:
        message = _latest_assistant(await load_history())
        message_id = message["message_id"] if message else None
        if await find_owned() != owned:
            raise RuntimeCoordinationUnavailableError("Creator replay changed during lookup")
    else:
        message_id = snapshot["message_id"]
    if expected is not None and expected != message_id:
        return _unavailable(), None

    async def is_current():
        current = await find_owned(active_only=True)
        return current is not None and current[0] == execution_id

    stream = resume_owned_creator(
        replay_state, conversation_id, user_id, execution_id, snapshot, message_id,
        is_current=is_current, read_units=read_units, dispatch=_dispatch,
    )
    return adapt_nexent_stream(stream), snapshot["generation"] if snapshot else None


async def _resume_response(request, kind, actor):
    conversation_id, user_id, tenant_id = request.conversation_id, actor.user_id, actor.tenant_id
    if conversation_id is None:
        raise ValueError("Resume requires a creator conversation")
    scope = f"nl2{kind}_main"
    system_id = await _dispatch("creator-system-id", find_system_creator_id, scope)
    if system_id is None:
        raise HTTPException(status_code=409, detail={"code": "system_agent_not_ready", "retryable": True})

    async def load_history():
        history = await _dispatch("creator-resume-history", read_creator_history, conversation_id, user_id, tenant_id, system_id)
        if history is None:
            raise HTTPException(status_code=403, detail="Conversation is not accessible to the current identity")
        return history

    history = await load_history()
    target = request.target.model_dump() if request.target is not None else None
    if kind == "agent" and target is None and request.agent_id is not None:
        target = {"type": "agent", "id": request.agent_id}
    if target is not None and target != history.get("target"):
        raise ValueError("Resume target does not match creator history")
    target = history.get("target")
    if target is not None:
        if target["type"] != kind:
            raise ValueError("Creator target type does not match executor")
        await _dispatch("creator-target-permission", authorize_creator_target, target, user_id, tenant_id)
    elif kind == "agent":
        raise ValueError("NL2Agent requires an editable Agent target")

    read_units = partial(read_creator_message_units, conversation_id=conversation_id, user_id=user_id, tenant_id=tenant_id)
    generation = None
    if environment.NEXENT_RECOVERY_MODE == "fixed_replicas":
        stream, generation = await _durable_replay(request, actor, scope, load_history, read_units)
    else:
        message = _latest_assistant(history)
        expected = request.resume_message_id
        if expected is not None and (message is None or expected != message["message_id"]):
            stream = _unavailable()
        elif message is None:
            raise ValueError("Creator has no answer to resume")
        else:
            state = await replay_state.get_run_state_async(user_id, conversation_id)
            generation = state.get("generation")
            channel = streaming_channel_manager.get_channel(conversation_id, user_id)
            replay = await resume_legacy_creator(
                replay_state, channel, conversation_id, user_id, message, state,
                read_units=read_units, write_checkpoint=partial(checkpoint_creator_message, tenant_id=tenant_id),
                dispatch=_dispatch, shared_only=True,
            )
            stream = adapt_nexent_stream(replay)
    headers = {"conversation_id": str(conversation_id)}
    if generation:
        headers["run_id"] = generation
    return ClosingStreamingResponse(stream, media_type="text/event-stream", headers=headers)


async def open_creator_resume(request, kind, actor):
    return await open_creator_response(request, kind, actor, lambda: _resume_response(request, kind, actor))
