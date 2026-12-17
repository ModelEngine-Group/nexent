# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Creator worker ownership and recoverable subscriptions, independent of HTTP."""

from contracts.constants import environment
from infrastructure.rdb.agent_execution import active_creator_owner
from infrastructure.rdb.conversation_state import conversation_belongs_to
import asyncio
import json
import logging
import time
import uuid
from concurrent.futures import Future
from contextlib import aclosing, suppress
from threading import Event
from types import SimpleNamespace

from contracts.errors.exceptions import (
    AgentRunAlreadyActiveError,
    RuntimeCapacityExceededError,
    RuntimeCoordinationUnavailableError,
    RuntimeQueueTimeoutError,
)
from infrastructure.agent_stream_channels import streaming_channel_manager
from infrastructure.local_execution_registry import LocalExecutionRegistry
from management.thread_management import config_thread_manager as runtime_thread_manager
from agent_execution.output import creator_replay
from infrastructure.agent_output.creator_events import creator_sse_chunks, creator_terminal_status
from management.db.conversation.repository import (
    checkpoint_creator_message,
    get_conversation_history,
    get_message_units,
)
from infrastructure.redis.run_state import creator_runtime_state_service as runtime_state_service
from management.services.agent.creator.admission import shutdown_creator_settlements
from management.services.agent.runtime.ownership import get_owned_execution
from nexent.core.agents.orchestration.entry import DeferredAgentRun
from nexent.core.concurrency import ManagedTaskSpec, RunCancellationScope, run_blocking
from nexent.core.concurrency.errors import ThreadCapacityExceeded, ThreadQueueTimedOut

logger = logging.getLogger(__name__)
class CreatorExecutionRegistry(LocalExecutionRegistry):
    """Track the Management-owned producer and leave SDK admission to Runtime."""


agent_run_manager = CreatorExecutionRegistry()
_producers: set[asyncio.Task] = set()
_request_claims: dict[str, float] = {}


async def wait_creator_step(operation):
    """Let a submitted preparation write settle before unwinding its owner."""
    task = asyncio.create_task(operation)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not task.cancelled():
            task.exception()
        raise


async def required_creator_redis(operation, *args, **kwargs):
    try:
        if not runtime_state_service.enabled:
            raise RuntimeError("Runtime Redis is disabled")
        return await operation(*args, **kwargs)
    except Exception as exc:
        raise RuntimeCoordinationUnavailableError("Creator Redis coordination is unavailable") from exc


async def claim_request(key, ttl):
    if runtime_state_service.enabled:
        return await runtime_state_service.acquire_idempotency_async(key, ttl)
    now = time.monotonic()
    for expired in [k for k, deadline in _request_claims.items() if deadline <= now]:
        del _request_claims[expired]
    if key in _request_claims:
        return False
    _request_claims[key] = now + ttl
    return True


async def release_request(key):
    if runtime_state_service.enabled:
        await runtime_state_service.release_idempotency_async(key)
    else:
        _request_claims.pop(key, None)


class CreatorControl:
    """One admitted generation; all cancellation paths share its scope."""

    def __init__(self):
        self.generation = uuid.uuid4().hex
        self.stop_event = Event()
        self.scope = RunCancellationScope(self.stop_event)
        self.deferred = DeferredAgentRun()
        self.execution = None
        self.info = None
        self.durable = None
        self.transport_done = Future()
        self.producer_started = False

    def close_transport(self):
        if not self.transport_done.done():
            self.transport_done.set_result(None)

    def bind_reservation(self, reservation):
        self.durable = reservation
        self.generation = reservation.run_id

    async def is_cancelled(self, conversation_id, user_id):
        if self.durable is not None:
            return await runtime_state_service.is_execution_cancelled_async(
                user_id, conversation_id, self.durable.run_id, self.generation,
            )
        return await runtime_state_service.is_cancelled_async(user_id, conversation_id)

    def configure(self, info):
        self.info = info
        info.stop_event = self.stop_event
        info.cancellation_scope = self.scope
        info.__dict__["_automation_runtime_generation"] = self.generation

    def guard_preparation(self, conversation_id, user_id):
        """Renew ownership while async target/model preparation is still pending."""
        if not runtime_state_service.enabled:
            return None
        owner = asyncio.current_task()

        async def renew():
            try:
                while await runtime_state_service.creator_lease_async(
                    user_id, conversation_id, self.generation, True
                ):
                    await asyncio.sleep(0.25)
            except Exception:
                logger.exception(
                    "Creator preparation heartbeat failed conversation_id=%s",
                    conversation_id,
                )
            self.cancel()
            owner.cancel()

        return asyncio.create_task(renew())

    async def admit(self, *, early=False):
        if self.execution is not None or (self.info is None and not early):
            return
        try:
            self.execution = runtime_thread_manager.submit(
                "agent-run",
                ManagedTaskSpec(
                    task_name="creator-run",
                    owner=__name__,
                    run_id=self.generation,
                    close_hook=self.deferred.cancel,
                    pass_cancel_event=True,
                ),
                self.deferred.run,
            )
            await runtime_thread_manager.wait_until_started(self.execution)
        except ThreadCapacityExceeded as exc:
            raise RuntimeCapacityExceededError() from exc
        except ThreadQueueTimedOut as exc:
            self.cancel()
            raise RuntimeQueueTimeoutError(exc.timeout_seconds) from exc

    def cancel(self):
        self.scope.cancel()
        self.deferred.cancel()
        if self.execution is not None:
            runtime_thread_manager.cancel(
                self.execution.execution_id,
                reason="creator execution cancelled",
                wait_timeout=0,
                mark_stuck_on_timeout=False,
            )

    def registered_info(self):
        return self.info or SimpleNamespace(
            stop_event=self.stop_event,
            cancellation_scope=self.scope,
            _automation_runtime_generation=self.generation,
        )


async def claim_creator(conversation_id, user_id, generation, *, execution_id=None):
    reservation = agent_run_manager.reserve_agent_run(conversation_id, user_id)
    try:
        claim = runtime_state_service.claim_creator_run_async
        args = (user_id, conversation_id, generation)
        claimed = (
            await required_creator_redis(claim, *args, execution_id=execution_id)
            if execution_id is not None else await claim(*args)
        )
        if not claimed:
            raise AgentRunAlreadyActiveError(
                "Creator conversation already has an active execution"
            )
        return reservation
    except BaseException:
        agent_run_manager.release_agent_run_reservation(
            conversation_id, user_id, reservation
        )
        raise


async def _watch_creator_cancel(control, producer, conversation_id, user_id):
    try:
        while await runtime_state_service.creator_lease_async(
            user_id, conversation_id, control.generation, True
        ):
            if control.stop_event.is_set() or await control.is_cancelled(conversation_id, user_id):
                break
            await asyncio.sleep(0.25)
        control.cancel()
        producer.cancel()
    except Exception:
        logger.exception("Creator ownership heartbeat failed run_id=%s", control.generation)
        control.cancel()
        producer.cancel()


async def _release_creator_producer(control, channel, info, conversation_id, user_id, status):
    def release(_future=None):
        agent_run_manager.unregister_agent_run(
            conversation_id, user_id, status, agent_run_info=info
        )

    try:
        await streaming_channel_manager.remove_channel(
            conversation_id, user_id, expected_channel=channel
        )
    finally:
        try:
            if control.execution is not None and not control.execution.future.done():
                control.execution.future.add_done_callback(release)
            else:
                release()
        finally:
            if control.durable is not None:
                control.close_transport()
                control.durable.outcome = status
                control.durable.close()


async def _finish_creator_producer(stream, control, channel, info, conversation_id, user_id, status):
    try:
        try:
            await stream.aclose()
        except Exception:
            status = "failed"
            logger.exception("Creator stream cleanup failed conversation_id=%s", conversation_id)
        channel.complete(status)
        event_count = channel.durable_event_count
        await runtime_state_service.mark_stream_completed_async(
            user_id, conversation_id, status, generation=control.generation,
            **({"event_count": event_count} if event_count is not None else {}),
        )
        await runtime_state_service._run_managed(
            "creator-finish", runtime_state_service.mark_run_finished,
            user_id, conversation_id, status, control.generation,
        )
    finally:
        # An old producer only releases the channel and reservation it registered.
        await _release_creator_producer(control, channel, info, conversation_id, user_id, status)


async def _produce_creator(stream, control, channel, info, conversation_id, user_id, started):
    status = "completed"
    watcher = asyncio.create_task(
        _watch_creator_cancel(control, asyncio.current_task(), conversation_id, user_id)
    )
    try:
        started.set()
        async for event in stream:
            if control.stop_event.is_set() or not await runtime_state_service.creator_lease_async(
                user_id, conversation_id, control.generation
            ):
                raise asyncio.CancelledError()
            for chunk in creator_sse_chunks(event):
                status = creator_terminal_status(chunk) or status
            await channel.publish(event)
    except asyncio.CancelledError:
        status = "stopped"
        control.cancel()
    except Exception:
        status = "failed"
        control.cancel()
        logger.exception(
            "Creator producer failed conversation_id=%s run_id=%s",
            conversation_id, control.generation,
        )
        await channel.publish('data: {"type":"error","content":"Creator execution failed."}\n\n')
    finally:
        watcher.cancel()
        with suppress(asyncio.CancelledError):
            await watcher
        finalize = _finish_creator_producer(
            stream, control, channel, info, conversation_id, user_id, status
        )
        if control.durable is not None:
            await wait_creator_step(finalize)
        else:
            await finalize


async def launch_creator(stream, *, control, conversation_id, user_id, reservation):
    # Replacing a completed channel cannot affect subscribers holding its object.
    previous = streaming_channel_manager.get_channel(conversation_id, user_id)
    if previous is not None:
        await streaming_channel_manager.remove_channel(
            conversation_id, user_id, expected_channel=previous
        )
    channel = await streaming_channel_manager.get_or_create_channel(
        conversation_id, user_id
    )
    channel.generation = control.generation
    channel.is_creator = True
    channel.durable_replay = control.durable is not None
    info = control.registered_info()
    agent_run_manager.register_agent_run(conversation_id, info, user_id, reservation)
    started = asyncio.Event()

    task = asyncio.create_task(
        _produce_creator(stream, control, channel, info, conversation_id, user_id, started)
    )
    control.producer_started = True
    _producers.add(task)

    def finished(completed):
        _producers.discard(completed)
        if not completed.cancelled() and (error := completed.exception()) is not None:
            logger.error(
                "Creator finalization failed conversation_id=%s",
                conversation_id,
                exc_info=(type(error), error, error.__traceback__),
            )

    task.add_done_callback(finished)
    # Enter the checkpoint generator before accepting the request, so even an
    # immediate shutdown executes its terminal persistence and ownership cleanup.
    await started.wait()
    return channel.subscribe_with_history(0, include_replay_checkpoint=True)


async def resume_owned_creator(conversation_id, user_id, tenant_id, execution_id, snapshot, message_id, *, agent_scope):
    async def is_current():
        current = await get_owned_execution(tenant_id, user_id, conversation_id, agent_scope=agent_scope, active_only=True)
        return current is not None and current[0] == execution_id

    async with aclosing(creator_replay.resume_owned_creator(
        runtime_state_service, conversation_id, user_id, execution_id, snapshot, message_id, is_current=is_current,
        read_units=get_message_units, dispatch=run_blocking,
    )) as replay:
        async for frame in replay:
            yield frame


async def resume_creator(conversation_id, user_id):
    history = await run_blocking("creator-resume-history", get_conversation_history, conversation_id, user_id)
    message = max(
        (item for item in (history or {}).get("message_records", []) if item.get("role") == "assistant"),
        key=lambda item: item["message_id"], default=None,
    )
    if message is None:
        raise ValueError("Creator has no answer to resume")
    state = await runtime_state_service.get_run_state_async(user_id, conversation_id)
    channel = streaming_channel_manager.get_channel(conversation_id, user_id)
    return await creator_replay.resume_legacy_creator(
        runtime_state_service, channel, conversation_id, user_id, message, state,
        read_units=get_message_units, write_checkpoint=checkpoint_creator_message, dispatch=run_blocking,
    )


async def stop_creator(conversation_id, user_id, expected_generation=None):
    """Cancel only the caller's live creator generation, including remote producers."""
    local = agent_run_manager.get_agent_run_info(conversation_id, user_id)
    if local is not None:
        generation = local._automation_runtime_generation
        if expected_generation is not None and expected_generation != generation:
            return False
        return agent_run_manager.stop_local_run(conversation_id, user_id, expected_run=local)
    if not runtime_state_service.enabled:
        return None
    state = await runtime_state_service.get_run_state_async(user_id, conversation_id)
    generation = state.get("generation")
    if not generation or state.get("status") != "running":
        return None
    if not await runtime_state_service.creator_lease_async(user_id, conversation_id, generation):
        return None
    if expected_generation is not None and expected_generation != generation:
        return False
    return await runtime_state_service._run_managed(
        "creator-stop", runtime_state_service.set_cancel_signal, user_id, conversation_id, generation,
    )


async def shutdown_creator_streams(timeout):
    """Cancel producers and join settlements before the thread manager shuts down."""
    deadline = time.monotonic() + max(0, timeout)
    pending = list(_producers)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.wait(pending, timeout=max(0, deadline - time.monotonic()))
    pending_settlements = await shutdown_creator_settlements(deadline - time.monotonic())
    return pending_settlements + sum(not task.done() for task in pending)


async def stop_owned_creator(payload, actor) -> bool:
    owned = await run_blocking(
        "creator-stop-owner", conversation_belongs_to, payload.conversation_id, user_id=actor.user_id,
        tenant_id=actor.tenant_id, lane="control-io", owner="management",
    )
    if not owned:
        raise PermissionError()
    generation = payload.generation
    if environment.NEXENT_RECOVERY_MODE == "fixed_replicas":
        target = await run_blocking(
            "verify-creator-generation", active_creator_owner, payload.conversation_id, actor.user_id, actor.tenant_id,
            lane="control-io", owner="management",
        )
        if target is None or target[0] != "management" or (generation and target[1] != generation):
            return False
        generation = target[1]
    return await stop_creator(payload.conversation_id, actor.user_id, generation)
