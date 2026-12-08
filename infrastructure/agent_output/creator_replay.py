# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Replay Creator output across replicas using generation-bound checkpoints and saved units."""

import json
import logging

from redis.exceptions import RedisError

from contracts.errors.exceptions import RuntimeCoordinationUnavailableError
from infrastructure.agent_output.creator_events import unit_event
from infrastructure.agent_stream_replay import ExecutionReplayUnavailable, follow_execution_replay, subscribe_shared_checkpoint
from nexent.core.concurrency.errors import ThreadManagerError

logger = logging.getLogger(__name__)


async def creator_checkpoint_stream(service, channel, generation, user_id, conversation_id):
    """A source is usable only when it belongs to the generation being resumed."""
    if channel is not None and (
        not generation or getattr(channel, "generation", None) == generation
    ):
        return channel.subscribe_with_history(0, include_replay_checkpoint=True)
    if service.enabled:
        try:
            checkpoint = await service.read_replay_checkpoint_async(user_id, conversation_id)
        except (RedisError, RuntimeError):
            return None
        if checkpoint and checkpoint.get("generation") == generation and checkpoint.get("entries"):
            return subscribe_shared_checkpoint(service, user_id, conversation_id, checkpoint)
    return None


async def resume_owned_creator(
    service, conversation_id, user_id, execution_id, snapshot, message_id, *, is_current, read_units, dispatch,
):
    """Replay an owned Creator generation without ever recovering or mutating the producer."""
    last_index = -1
    unavailable = False

    async def is_active():
        return await is_current() and await service.creator_lease_async(user_id, conversation_id, snapshot["generation"])

    if snapshot is not None and (snapshot["checkpoint"] is not None or not snapshot["terminal_status"]):
        try:
            async for frame, _outcome in follow_execution_replay(
                service, user_id, conversation_id, execution_id, snapshot, is_active=is_active,
            ):
                if frame is None:
                    return
                for line in frame.splitlines():
                    if line.startswith("data: "):
                        last_index = max(last_index, json.loads(line[6:]).get("unit_index", -1))
                yield frame
        except (RedisError, ThreadManagerError, RuntimeCoordinationUnavailableError, ExecutionReplayUnavailable):
            unavailable = True

    if message_id is not None:
        units = await dispatch("creator-owned-resume-units", read_units, message_id)
        context = {}
        for unit in units:
            event = unit_event(unit, context)
            if unit["unit_index"] > last_index:
                yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
    if unavailable:
        yield 'data: {"type":"error","content":"Shared Creator replay unavailable; showing saved history."}\n\n'


async def resume_legacy_creator(
    service, channel, conversation_id, user_id, message, state, *, read_units, write_checkpoint, dispatch,
    shared_only=False,
):
    """Replay complete live events and use durable units for a missing suffix."""
    message_id = message["message_id"]
    generation = state.get("generation")
    preferred = await creator_checkpoint_stream(service, channel, generation, user_id, conversation_id)

    async def replay():
        last_index = -1
        if preferred is not None:
            try:
                async for frame in preferred:
                    for line in frame.splitlines():
                        if line.startswith("data: "):
                            last_index = max(last_index, json.loads(line[6:]).get("unit_index", -1))
                    yield frame
                return
            except (RedisError, RuntimeError):
                logger.warning("Creator replay checkpoint unavailable conversation_id=%s", conversation_id)
        units = await dispatch("creator-resume-units", read_units, message_id)
        context = {}
        for unit in units:
            event = unit_event(unit, context)
            if unit["unit_index"] > last_index:
                if unit["unit_index"] != last_index + 1:
                    raise RuntimeError("Creator replay checkpoint has a gap")
                last_index = unit["unit_index"]
                yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
        if message.get("status") != "streaming":
            return

        async def persisted(until=None):
            nonlocal last_index
            latest = await dispatch(
                "creator-replay-checkpoint", read_units, message_id
            )
            context.clear()
            for unit in latest:
                event = unit_event(unit, context)
                index = unit["unit_index"]
                if index > last_index and (until is None or index < until):
                    if index != last_index + 1:
                        raise RuntimeError("Creator replay checkpoint has a gap")
                    last_index = index
                    yield (
                        "data: "
                        + json.dumps(event, ensure_ascii=False)
                        + "\n\n"
                    )

        async def fresh(event):
            nonlocal last_index
            for line in event.splitlines():
                if line.startswith("data: "):
                    chunk = json.loads(line[6:])
                    index = chunk.get("unit_index", -1)
                    if index > last_index + 1:
                        async for saved in persisted(index):
                            yield saved
                        if index != last_index + 1:
                            raise RuntimeError("Creator replay buffer is incomplete")
                    if index > last_index:
                        last_index = index
                        yield "data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n"

        async def interrupted():
            async for saved in persisted():
                yield saved
            current = await service.get_run_state_async(
                user_id, conversation_id
            )
            if current.get("generation") != generation:
                return
            error = {
                "unit_index": last_index + 1,
                "unit_type": "error",
                "unit_content": "Creator execution was interrupted. Retry to continue.",
            }
            try:
                await dispatch(
                    "creator-mark-interrupted",
                    write_checkpoint,
                    message_id,
                    conversation_id,
                    user_id,
                    [error],
                    message.get("message_content", ""),
                    "failed",
                )
            except ValueError:
                # A terminal checkpoint or a newer turn won the conversation lock.
                return
            await service._run_managed(
                "creator-interrupted-state",
                service.mark_run_finished,
                user_id,
                conversation_id,
                "failed",
                generation,
            )
            yield "data: " + json.dumps(unit_event(error), ensure_ascii=False) + "\n\n"

        if state.get("status") in {"completed", "failed", "stopped"}:
            async for saved in persisted():
                yield saved
            return
        if shared_only and not service.enabled and channel is None:
            return
        alive = (
            service.enabled
            and await service.creator_lease_async(
                user_id, conversation_id, generation
            )
        )
        if not alive:
            async for chunk in interrupted():
                yield chunk
            return
        last_id = "0-0"
        while True:
            current = await service.get_run_state_async(
                user_id, conversation_id
            )
            if current.get("generation") != generation:
                return
            events = await service.wait_for_stream_events_async(
                user_id, conversation_id, last_id
            )
            for event_id, event in events:
                last_id = event_id
                async for chunk in fresh(event):
                    yield chunk
            if current.get("status") != "running":
                async for saved in persisted():
                    yield saved
                return
            if not await service.creator_lease_async(
                user_id, conversation_id, generation
            ):
                async for chunk in interrupted():
                    yield chunk
                return

    return replay()
