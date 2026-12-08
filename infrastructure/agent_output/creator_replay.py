# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Replay Creator output across replicas using generation-bound checkpoints and saved units."""

import json
import logging

from redis.exceptions import RedisError

from contracts.errors.exceptions import RuntimeCoordinationUnavailableError
from infrastructure.agent_output.creator_events import creator_sse_chunks, unit_event
from infrastructure.agent_stream_replay import ExecutionReplayUnavailable, follow_execution_replay, subscribe_shared_checkpoint
from nexent.core.concurrency.errors import ThreadManagerError

logger = logging.getLogger(__name__)


async def creator_checkpoint_stream(service, channel, generation, user_id, conversation_id):
    """A source is usable only when it belongs to the generation being resumed."""
    # Prefer the local channel when it belongs to the requested generation.
    if channel is not None and (
        not generation or getattr(channel, "generation", None) == generation
    ):
        return channel.subscribe_with_history(0, include_replay_checkpoint=True)
    if service.enabled:
        try:
            checkpoint = await service.read_replay_checkpoint_async(user_id, conversation_id)
        except (RedisError, RuntimeError):
            return None
        # An empty or older Redis checkpoint cannot satisfy this replay.
        if checkpoint and checkpoint.get("generation") == generation and checkpoint.get("entries"):
            return subscribe_shared_checkpoint(service, user_id, conversation_id, checkpoint)
    return None


def _sse_frame(event):
    return "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"


async def _owned_creator_saved_suffix(message_id, last_index, *, read_units, dispatch):
    if message_id is None:
        return
    units = await dispatch("creator-owned-resume-units", read_units, message_id)
    context = {}
    for unit in units:
        event = unit_event(unit, context)
        if unit["unit_index"] > last_index:
            yield _sse_frame(event)


async def resume_owned_creator(
    service, conversation_id, user_id, execution_id, snapshot, message_id, *, is_current, read_units, dispatch,
):
    """Replay an owned Creator generation without ever recovering or mutating the producer."""
    if snapshot is None or (snapshot["checkpoint"] is None and snapshot["terminal_status"]):
        async for frame in _owned_creator_saved_suffix(message_id, -1, read_units=read_units, dispatch=dispatch):
            yield frame
        return

    last_index = -1
    unavailable = False

    async def is_active():
        return await is_current() and await service.creator_lease_async(user_id, conversation_id, snapshot["generation"])

    try:
        async for frame, _outcome in follow_execution_replay(
            service, user_id, conversation_id, execution_id, snapshot, is_active=is_active,
        ):
            if frame is None:
                return
            for chunk in creator_sse_chunks(frame):
                last_index = max(last_index, chunk.get("unit_index", -1))
            yield frame
    except (RedisError, ThreadManagerError, RuntimeCoordinationUnavailableError, ExecutionReplayUnavailable):
        unavailable = True

    async for frame in _owned_creator_saved_suffix(message_id, last_index, read_units=read_units, dispatch=dispatch):
        yield frame
    if unavailable:
        yield 'data: {"type":"error","content":"Shared Creator replay unavailable; showing saved history."}\n\n'


class _CreatorReplay:
    """Track delivered unit indices for one subscriber across its replay sources."""

    def __init__(self, service, conversation_id, user_id, message, state, *, read_units, write_checkpoint, dispatch):
        self.service = service
        self.read_units = read_units
        self.write_checkpoint = write_checkpoint
        self.dispatch = dispatch
        self.conversation_id = conversation_id
        self.user_id = user_id
        self.message = message
        self.message_id = message["message_id"]
        self.state = state
        self.generation = state.get("generation")
        self.last_index = -1

    def advance_from_checkpoint(self, frame):
        for chunk in creator_sse_chunks(frame):
            self.last_index = max(self.last_index, chunk.get("unit_index", -1))

    async def run(self, preferred, *, shared_only):
        if preferred is not None:
            try:
                async for frame in preferred:
                    # Durable fallback starts after the last unit delivered by the checkpoint.
                    self.advance_from_checkpoint(frame)
                    yield frame
                return
            except (RedisError, RuntimeError):
                logger.warning("Creator replay checkpoint unavailable conversation_id=%s", self.conversation_id)
        async for saved in self.persisted("creator-resume-units"):
            yield saved
        if self.message.get("status") == "streaming":
            async for frame in self.follow(shared_only=shared_only):
                yield frame

    async def persisted(self, operation="creator-replay-checkpoint", *, until=None):
        units = await self.dispatch(operation, self.read_units, self.message_id)
        context = {}
        for unit in units:
            # Earlier units reconstruct the context used to decode legacy events.
            event = unit_event(unit, context)
            index = unit["unit_index"]
            if index <= self.last_index or (until is not None and index >= until):
                continue
            if index != self.last_index + 1:
                raise RuntimeError("Creator replay checkpoint has a gap")
            self.last_index = index
            yield _sse_frame(event)

    async def fresh(self, frame):
        for chunk in creator_sse_chunks(frame):
            index = chunk.get("unit_index", -1)
            if index <= self.last_index:
                continue
            if index > self.last_index + 1:
                async for saved in self.persisted(until=index):
                    yield saved
                if index != self.last_index + 1:
                    raise RuntimeError("Creator replay buffer is incomplete")
            self.last_index = index
            yield _sse_frame(chunk)

    async def lease_is_alive(self):
        return await self.service.creator_lease_async(
            self.user_id, self.conversation_id, self.generation
        )

    async def run_state(self):
        return await self.service.get_run_state_async(self.user_id, self.conversation_id)

    async def finish(self, *, interrupted=False):
        async for saved in self.persisted():
            yield saved
        if not interrupted:
            return
        current = await self.run_state()
        if current.get("generation") != self.generation:
            return
        error = {
            "unit_index": self.last_index + 1,
            "unit_type": "error",
            "unit_content": "Creator execution was interrupted. Retry to continue.",
        }
        try:
            await self.dispatch(
                "creator-mark-interrupted", self.write_checkpoint,
                self.message_id, self.conversation_id, self.user_id, [error],
                self.message.get("message_content", ""), "failed",
            )
        except ValueError:
            # A terminal checkpoint or a newer turn won the conversation lock.
            return
        await self.service._run_managed(
            "creator-interrupted-state", self.service.mark_run_finished,
            self.user_id, self.conversation_id, "failed", self.generation,
        )
        yield _sse_frame(unit_event(error))

    async def follow(self, *, shared_only):
        if self.state.get("status") in {"completed", "failed", "stopped"}:
            async for saved in self.finish():
                yield saved
            return
        if shared_only and not self.service.enabled:
            return
        if not self.service.enabled or not await self.lease_is_alive():
            async for frame in self.finish(interrupted=True):
                yield frame
            return
        last_id = "0-0"
        while True:
            current = await self.run_state()
            if current.get("generation") != self.generation:
                return
            events = await self.service.wait_for_stream_events_async(
                self.user_id, self.conversation_id, last_id
            )
            for last_id, frame in events:
                async for chunk in self.fresh(frame):
                    yield chunk
            if current.get("status") != "running":
                async for saved in self.finish():
                    yield saved
                return
            if not await self.lease_is_alive():
                async for frame in self.finish(interrupted=True):
                    yield frame
                return


async def resume_legacy_creator(
    service, channel, conversation_id, user_id, message, state, *, read_units, write_checkpoint, dispatch,
    shared_only=False,
):
    """Replay complete live events and use durable units for a missing suffix."""
    preferred = await creator_checkpoint_stream(service, channel, state.get("generation"), user_id, conversation_id)
    replay = _CreatorReplay(
        service, conversation_id, user_id, message, state, read_units=read_units,
        write_checkpoint=write_checkpoint, dispatch=dispatch,
    )
    return replay.run(preferred, shared_only=shared_only and channel is None)
