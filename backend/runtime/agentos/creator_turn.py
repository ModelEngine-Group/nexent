# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Own the admission, execution and checkpoints of a persisted Creator turn."""

import asyncio
import json
import logging
import time
from contextlib import aclosing, suppress
from functools import partial
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from contracts.agentos import AgentVersionReference
from contracts.constants import environment
from contracts.errors.exceptions import (
    AgentRunAlreadyActiveError, AgentRunConcurrencyExceededError, RuntimeCapacityExceededError,
    RuntimeCoordinationUnavailableError, RuntimeQueueTimeoutError,
)
from infrastructure.agent_output.creator_checkpoints import checkpoint_creator_stream
from infrastructure.agent_output.creator_history import creator_history_context, validate_creator_card_action
from infrastructure.agent_output.creator_stream import CreatorStream
from infrastructure.agent_output.nexent_output import adapt_nexent_stream
from infrastructure.agent_output.runtime_output import is_runtime_event
from infrastructure.agent_output.stream import ClosingStreamingResponse
from infrastructure.agent_stream_channels import streaming_channel_manager
from infrastructure.rdb.agent_execution import (
    RUNTIME_CREATOR_RESOURCES, ActiveExecutionError, RunIdentity, begin_execution, finish_execution, mark_running,
    track_execution, untrack_execution,
)
from infrastructure.rdb.creator_access import authorize_creator_target
from infrastructure.rdb.creator_history import (
    checkpoint_creator_message, create_runtime_creator_conversation, creator_retry_turn, read_creator_history,
    stage_runtime_creator_turn,
)
from infrastructure.rdb.system_agent_records import find_system_creator_id
from infrastructure.redis.run_state import creator_runtime_state_service as state
from nexent.core.concurrency import ThreadCapacityExceeded, ThreadManagerError, ThreadQueueTimedOut, run_blocking
from nexent.core.model_service.profiles.protocol_parameters import without_outlet_token_limits
from nexent.core.models.sampling import without_unset_sampling
from nexent.monitor import AgentRunMetadata
from runtime.agentos.creator_local import (
    agent_creator_stream, apply_agent_creator_card, creator_card_subtype, open_creator_response, skill_creator_stream,
)
from runtime.agentos.creator_snapshot import prepare_agent_creator_snapshot, prepare_skill_creator_snapshot
from runtime.thread_management import agent_stream_producer_tasks, channel_cleanup_tasks

logger = logging.getLogger(__name__)
_active: dict[tuple[int, str], tuple[str, asyncio.Task | None]] = {}
_requests: dict[str, float] = {}


async def _io(task, function, *args, **kwargs):
    try:
        return await run_blocking(task, function, *args, lane="control-io", owner="runtime", **kwargs)
    except (AgentRunConcurrencyExceededError, ThreadCapacityExceeded) as exc:
        raise RuntimeCapacityExceededError() from exc
    except ThreadQueueTimedOut as exc:
        raise RuntimeQueueTimeoutError(exc.timeout_seconds) from exc
    except ActiveExecutionError as exc:
        raise AgentRunAlreadyActiveError("Creator conversation already has an active run") from exc
    except (SQLAlchemyError, ThreadManagerError) as exc:
        raise RuntimeCoordinationUnavailableError("Creator execution store is unavailable") from exc


async def _claim_request(key):
    if state.enabled:
        return await state.acquire_idempotency_async(key, environment.RUNTIME_RUN_TTL_SECONDS)
    now = time.monotonic()
    for expired in [request for request, expires in _requests.items() if expires <= now]:
        del _requests[expired]
    if key in _requests:
        return False
    _requests[key] = now + environment.RUNTIME_RUN_TTL_SECONDS
    return True


async def _release_request(key):
    if state.enabled:
        await state.release_idempotency_async(key)
    else:
        _requests.pop(key, None)


def stop_local_creator(conversation_id, actor, generation):
    active = _active.get((conversation_id, actor.user_id))
    if active is None:
        return None
    run_id, task = active
    if generation is not None and generation != run_id:
        return False
    if task is not None:
        if not task.cancelling():
            task.cancel()
        return True
    return None


async def _finish(key, run_id, durable, channel, status):
    conversation_id, user_id = key
    try:
        try:
            options = {"event_count": count} if channel is not None and (count := channel.durable_event_count) is not None else {}
            if channel is not None:
                channel.complete(status)
            await state.mark_stream_completed_async(user_id, conversation_id, status, generation=run_id, **options)
            await state._run_managed("creator-finish", state.mark_run_finished, user_id, conversation_id, status, run_id)
        finally:
            if channel is not None:
                await streaming_channel_manager.remove_channel(conversation_id, user_id, expected_channel=channel)
    finally:
        try:
            if durable is not None:
                while await state.creator_worker_state_async(user_id, conversation_id, run_id, "seal") == "running":
                    if not await state.creator_lease_async(user_id, conversation_id, run_id, True):
                        raise RuntimeCoordinationUnavailableError("Creator lost its execution lease")
                    await asyncio.sleep(0.25)
                await _io("creator-complete-execution", finish_execution, durable, status, repair_journal=False)
        finally:
            if durable is not None:
                untrack_execution(durable)
            _active.pop(key, None)


async def _watch(key, run_id, durable, task):
    conversation_id, user_id = key
    try:
        while True:
            alive = await state.creator_lease_async(user_id, conversation_id, run_id, True)
            if durable is not None:
                stopped = await state.is_execution_cancelled_async(user_id, conversation_id, run_id, run_id)
            else:
                stopped = await state.is_cancelled_async(user_id, conversation_id)
            if not alive or stopped:
                task.cancel()
                return
            await asyncio.sleep(0.25)
    except Exception:
        logger.exception("Creator cancellation watcher failed run_id=%s", run_id)
        task.cancel()


def _event_status(frame, status):
    if not frame.startswith("data: "):
        return status
    event = json.loads(frame[6:])
    if event.get("type") == "error":
        return "failed"
    if is_runtime_event(event) and event.get("type") == "run_terminal" and not event.get("invocation_id"):
        if event.get("status") in {"completed", "failed", "stopped"}:
            return event["status"]
    return status


async def _produce(source, metadata, turn, key, run_id, durable, channel, started):
    status = "completed"
    watcher = asyncio.create_task(_watch(key, run_id, durable, asyncio.current_task())) if state.enabled else None
    conversation_id, user_id = key
    writer = partial(checkpoint_creator_message, tenant_id=metadata.tenant_id, execution_identity=durable)
    try:
        async with aclosing(source):
            checkpointed = checkpoint_creator_stream(
                CreatorStream(source, metadata), message_id=turn.assistant_message_id, conversation_id=conversation_id,
                user_id=user_id, write_checkpoint=writer, dispatch=_io,
            )
            async with aclosing(checkpointed):
                started.set()
                async for frame in checkpointed:
                    status = _event_status(frame, status)
                    await channel.publish(frame)
    except asyncio.CancelledError:
        status = "stopped"
        # The checkpoint generator has already recorded stopped if cancellation arrived during iteration.
        with suppress(ValueError):
            await _io("creator-stop-message", writer, turn.assistant_message_id, conversation_id, user_id, [], "", status)
    except Exception:
        status = "failed"
        logger.exception("Creator producer failed run_id=%s", run_id)
        await channel.publish('data: {"type":"error","content":"Creator execution failed."}\n\n')
    finally:
        if watcher is not None:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
        settlement = asyncio.create_task(_finish(key, run_id, durable, channel, status))
        channel_cleanup_tasks.add(settlement)
        settlement.add_done_callback(channel_cleanup_tasks.discard)
        await asyncio.shield(settlement)


def _apply_history(request, history, run_id):
    saved = (history or {}).get("model_parameter_preferences") or {}
    request.__dict__["_runtime_model_parameter_preferences"] = {
        key: without_unset_sampling(without_outlet_token_limits(values)) if isinstance(values, dict) else values
        for key, values in saved.items()
    }
    request.__dict__["_creator_run_id"] = run_id
    if request.model_id is None:
        request.model_id = (history or {}).get("selected_model_id")
    if history is not None:
        retrying = request.retry_user_message_id is not None or request.retry_message_index is not None
        if retrying:
            source, assistant_index = creator_retry_turn(
                history["message_records"], request.query, request.minio_files,
                request.retry_user_message_id, request.retry_message_index,
            )
            retry_index = source["message_index"]
            last = history["message_records"][-1]
            request.__dict__["_resume_confirmed_requirements"] = (
                last["role"] == "assistant" and last["message_index"] == assistant_index
                and last["status"] in {"failed", "stopped"}
            )
        else:
            retry_index = None
            validate_creator_card_action(history, request.query)
        request.history = creator_history_context(history, retry_index)


async def _prepare_snapshot(request, kind, actor, language, executor_id):
    if kind == "agent":
        payload = await prepare_agent_creator_snapshot(request, actor, language)
    else:
        payload = await _io("nl2skill-prepare", prepare_skill_creator_snapshot, request, actor, language)
    return payload.model_copy(update={"system_agent": AgentVersionReference(agent_id=executor_id, version_no=0)})


async def _prepare_stream(payload, request, kind, actor):
    if kind == "skill":
        return skill_creator_stream(payload, actor)
    payload = payload.model_copy(update={"conversation_id": request.conversation_id})
    subtype = creator_card_subtype(request.query)
    if subtype == "prompt_generation":
        payload, frames = await apply_agent_creator_card(payload, actor, request)
        return agent_creator_stream(payload, actor, initial_frames=frames)
    if subtype in {"requirement_resources", "installed_resource_binding", "local_mcp_recommendation",
                   "suggested_resource_installation"}:
        await apply_agent_creator_card(payload, actor, request, validate_only=True)
    return agent_creator_stream(payload, actor, request=request)


async def _admit(request, kind, actor, language):
    request = request.model_copy()
    user_id, tenant_id = actor.user_id, actor.tenant_id
    scope, run_id = f"nl2{kind}_main", uuid4().hex
    coordinated = environment.NEXENT_RECOVERY_MODE == "fixed_replicas"
    if coordinated and not state.enabled:
        raise RuntimeCoordinationUnavailableError("Creator Redis coordination is unavailable")
    executor_id = await _io("creator-find-executor", find_system_creator_id, scope)
    if executor_id is None:
        raise HTTPException(status_code=409, detail={"code": "system_agent_not_ready", "retryable": True})
    request_key = f"creator-request:{tenant_id}:{user_id}:{request.request_id}" if request.request_id else None
    if request_key and not await _claim_request(request_key):
        raise AgentRunAlreadyActiveError("Creator request was already accepted")

    key = durable = turn = channel = source = None
    redis_claimed = False
    try:
        history = None
        if request.conversation_id is not None:
            history = await _io("creator-read-history", read_creator_history, request.conversation_id, user_id, tenant_id, executor_id)
            if history is None:
                raise PermissionError("Conversation is not an accessible creation session")
        stored_target = (history or {}).get("target")
        target = request.target.model_dump() if request.target is not None else None
        if target is None and kind == "agent" and request.agent_id is not None:
            target = {"type": "agent", "id": request.agent_id}
        if target is None:
            target = stored_target
        if target is not None:
            if target["type"] != kind:
                raise ValueError("Creator target type does not match executor")
            await _io("creator-target-access", authorize_creator_target, target, user_id, tenant_id)
        if kind == "agent":
            if target is None:
                raise ValueError("NL2Agent requires an editable Agent target")
            request.agent_id = target["id"]
        _apply_history(request, history, run_id)
        payload = await _prepare_snapshot(request, kind, actor, language, executor_id)
        if history is None:
            request.conversation_id = await _io(
                "creator-create-history", create_runtime_creator_conversation, request, kind=kind,
                user_id=user_id, tenant_id=tenant_id, executor_id=executor_id, target=target,
            )
            stored_target = target
        candidate = (request.conversation_id, user_id)
        if candidate in _active:
            raise AgentRunAlreadyActiveError("Creator conversation already has an active run")
        key = candidate
        _active[key] = (run_id, None)
        if coordinated:
            identity = RunIdentity(tenant_id, user_id, request.conversation_id, run_id)
            await _io("creator-admit-execution", begin_execution, identity, agent_scope=scope,
                      agent_limit=environment.RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS, resource_versions=RUNTIME_CREATOR_RESOURCES)
            track_execution(identity)
            durable = identity
        options = {"execution_id": run_id} if durable is not None else {}
        redis_claimed = await state.claim_creator_run_async(user_id, request.conversation_id, run_id, **options)
        if not redis_claimed:
            raise AgentRunAlreadyActiveError("Creator conversation already has an active run")
        head = max((row["message_id"] for row in (history or {}).get("message_records", [])), default=None)
        if kind == "agent" and creator_card_subtype(request.query) is not None:
            current = await _io("creator-card-history", read_creator_history, key[0], user_id, tenant_id, executor_id)
            if current is None or current["target"] != target or current["message_records"] != (history or {}).get("message_records", []):
                raise ValueError("Creator history changed before applying the card")
        source = await _prepare_stream(payload, request, kind, actor)
        turn = await _io(
            "creator-stage-turn", stage_runtime_creator_turn, request, kind=kind, user_id=user_id,
            tenant_id=tenant_id, executor_id=executor_id, target=target, expected_target=stored_target,
            expected_head=head, execution_identity=durable,
        )
        if durable is not None:
            if not await state.bind_execution_message_async(user_id, request.conversation_id, run_id, turn.assistant_message_id):
                raise RuntimeCoordinationUnavailableError("Creator lost its replay reservation")
            if not await _io("creator-mark-running", mark_running, durable, RUNTIME_CREATOR_RESOURCES):
                raise RuntimeCoordinationUnavailableError("Creator lost its execution reservation")
        channel = await streaming_channel_manager.get_or_create_channel(*key, generation=run_id)
        channel.is_creator = True
        channel.durable_replay = coordinated
    except BaseException:
        try:
            if source is not None:
                await source.aclose()
            if turn is not None:
                await _io("creator-fail-message", checkpoint_creator_message, turn.assistant_message_id,
                          key[0], user_id, [], "", "failed", tenant_id=tenant_id, execution_identity=durable)
        finally:
            if key is not None:
                if redis_claimed:
                    await _finish(key, run_id, durable, channel, "failed")
                else:
                    _active.pop(key, None)
                    if durable is not None:
                        await _io("creator-abort-execution", finish_execution, durable, "failed", repair_journal=False)
            if request_key and turn is None:
                await _release_request(request_key)
        raise

    metadata = AgentRunMetadata(
        tenant_id=tenant_id, user_id=user_id, agent_id=executor_id, conversation_id=key[0], query=request.query,
        is_debug=False,
        extra_metadata={
            "app_version": environment.APP_VERSION,
            "core_type": environment.NEXENT_AGENT_CORE,
            "creator_mode": f"nl2{kind}",
            "trajectory_source_message_id": str(turn.source_message_id),
        },
    )
    started = asyncio.Event()
    task = asyncio.create_task(_produce(source, metadata, turn, key, run_id, durable, channel, started))
    _active[key] = (run_id, task)
    agent_stream_producer_tasks.add(task)
    task.add_done_callback(agent_stream_producer_tasks.discard)
    await started.wait()
    stream = adapt_nexent_stream(channel.subscribe_with_history(0, include_replay_checkpoint=True))
    return ClosingStreamingResponse(stream, media_type="text/event-stream", headers={"conversation_id": str(key[0]), "run_id": run_id})


async def open_persisted_creator(request, kind, actor, language):
    async def admit():
        task = asyncio.create_task(_admit(request, kind, actor, language))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await asyncio.gather(task, return_exceptions=True)
            raise

    return await open_creator_response(request, kind, actor, admit)
