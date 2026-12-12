# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Signed request-owned execution for prepared ephemeral AgentOS runs."""

import asyncio
import json
import logging
from contextlib import aclosing, asynccontextmanager
from typing import Annotated

from anyio import CancelScope
from fastapi import APIRouter, HTTPException, Request
from pydantic import Field, TypeAdapter, ValidationError
from redis.exceptions import RedisError
from starlette.responses import JSONResponse, StreamingResponse

from contracts.agentos import (
    BODY_KEY, PRINCIPAL_KEY, AgentOperation, PreparedAgentCreatorRun, PreparedCreatorRun,
    PreparedEphemeralRun, PreparedSkillCreatorRun,
)
from contracts.constants.constants import SAFE_AGENT_STREAM_ERROR_MESSAGE
from contracts.constants.environment import (
    APP_VERSION, NEXENT_RECOVERY_MODE, RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS, RUNTIME_CANCEL_POLL_INTERVAL_SECONDS,
)
from contracts.errors.exceptions import RuntimeQueueTimeoutError, sampling_configuration_error_payload
from infrastructure.redis.run_state import runtime_state_service
from nexent.core.concurrency import ManagedTaskSpec, ThreadCapacityExceeded, ThreadQueueTimedOut, run_blocking
from nexent.monitor import AgentRunMetadata, agent_monitoring_context
from runtime.adapters.nexent.runner import DeferredAgentRun, agent_run
from backend.http.server.agentos_lifecycle import run_until_disconnect
from runtime.agentos.debug import debug_owner
from runtime.agentos.prepared_evaluation import discard_prepared_workspace, load_prepared_run, prepare_run_snapshot
from runtime.agentos.prepared_agent_creator import prepare_agent_creator_run
from runtime.agentos.prepared_skill_creator import prepare_skill_creator_run
from runtime.executions import AgentRunConcurrencyExceededError, agent_run_manager
from runtime.sandbox_runtime import check_agentos_admission, release_agentos_sandbox, reserve_agentos_sandbox
from runtime.thread_management import channel_cleanup_tasks, runtime_thread_manager, unregister_after_worker_exit

logger = logging.getLogger(__name__)
_EPHEMERAL_PAYLOAD = TypeAdapter(Annotated[
    PreparedEphemeralRun | PreparedSkillCreatorRun | PreparedAgentCreatorRun, Field(discriminator="mode"),
])


def _sse(event: dict) -> str:
    return "data: " + json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n\n"


async def _watch_debug_stop(run_id, owner, info):
    while not info.stop_event.is_set():
        if await runtime_state_service.is_cancelled_async(owner, run_id):
            agent_run_manager.stop_local_run(run_id, owner, expected_run=info)
            return
        await asyncio.sleep(RUNTIME_CANCEL_POLL_INTERVAL_SECONDS)


async def _observer_stream(info, execution, deferred, *, creator_mode=None, announce_ready=False):
    boundary_delivered = False
    try:
        if announce_ready:
            yield b": agentos-ready\n\n"
        async with aclosing(agent_run(
            info, thread_manager=runtime_thread_manager, execution=execution, deferred_run=deferred,
        )) as events:
            async for chunk in events:
                event = json.loads(chunk)
                if not isinstance(event, dict):
                    continue
                kind = event.get("type")
                if kind != "skill_artifact" and (not boundary_delivered or kind == "run_terminal"):
                    yield _sse(event)
                    if creator_mode == "nl2agent" and kind == "nl2a":
                        boundary_delivered = True
        if creator_mode:
            # The SDK drains observer messages and consumes worker exceptions without re-raising.
            execution.future.result()
            yield 'event: agentos_execution_complete\ndata: {}\n\n'
    except asyncio.CancelledError:
        # Explicit cancellation ends the stream. Preserve ASGI task cancellation on disconnect.
        if not info.stop_event.is_set() or asyncio.current_task().cancelling():
            raise
        if creator_mode == "nl2agent" and not boundary_delivered and info.observer.boundary_reached:
            # A stop request can arrive before the SDK drains the queued card.
            for chunk in info.observer.get_cached_message():
                event = json.loads(chunk)
                yield _sse(event)
                if event.get("type") == "nl2a":
                    return
    except Exception as exc:
        logger.exception("Ephemeral AgentOS execution failed")
        if creator_mode:
            name = "NL2Agent" if creator_mode == "nl2agent" else "NL2Skill"
            error = sampling_configuration_error_payload(exc) or {"type": "error", "content": f"{name} execution failed."}
            yield "event: agentos_execution_error\n" + _sse(error)
        else:
            yield _sse({"type": "error", "content": SAFE_AGENT_STREAM_ERROR_MESSAGE})


def _close_execution(execution, deferred):
    if not execution.future.done() and not execution.cancel_event.is_set():
        deferred.cancel()
        runtime_thread_manager.cancel(
            execution.execution_id, reason="ephemeral AgentOS stream closed",
            wait_timeout=0, mark_stuck_on_timeout=False,
        )


def _finish_creator_worker(creator_run, execution, info=None):
    async def settle():
        try:
            if execution is not None:
                await asyncio.gather(asyncio.shield(asyncio.wrap_future(execution.future)), return_exceptions=True)
            if info is not None:
                await run_blocking(
                    "creator-worker-workspace-cleanup", discard_prepared_workspace, info,
                    lane="control-io", owner="runtime",
                )
            await runtime_state_service.creator_worker_state_async(*creator_run, "complete")
        except Exception:
            logger.exception("Could not acknowledge Creator worker completion run_id=%s", creator_run[2])

    task = asyncio.create_task(settle(), name=f"creator-worker-finish:{creator_run[2]}")
    channel_cleanup_tasks.add(task)
    task.add_done_callback(channel_cleanup_tasks.discard)


async def _attach_creator_worker(creator_run):
    claim = asyncio.create_task(runtime_state_service.creator_worker_state_async(*creator_run, "start"))
    try:
        attached = await asyncio.shield(claim)
    except asyncio.CancelledError:
        def complete_if_attached(result):
            channel_cleanup_tasks.discard(result)
            if not result.cancelled() and result.exception() is None and result.result() == "running":
                _finish_creator_worker(creator_run, None)

        channel_cleanup_tasks.add(claim)
        claim.add_done_callback(complete_if_attached)
        raise
    except (RedisError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=503, detail={"code": "RUNTIME_COORDINATION_UNAVAILABLE"}) from exc
    if attached != "running":
        raise HTTPException(status_code=409, detail={"code": "AGENTOS_RUN_ALREADY_ACTIVE"})


class _EphemeralResponse(StreamingResponse):
    def __init__(
        self, info, execution, deferred, metadata: AgentRunMetadata, *, debug_owner=None, creator_mode=None,
        announce_ready=False, ownership=None, creator_run=None,
    ):
        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        self.debug_run_id = f"debug-{info.workspace_run_id}" if debug_owner is not None else None
        if self.debug_run_id is not None:
            headers["run_id"] = self.debug_run_id
        super().__init__(
            _observer_stream(info, execution, deferred, creator_mode=creator_mode, announce_ready=announce_ready),
            media_type="text/event-stream", headers=headers,
        )
        self.info = info
        self.execution = execution
        self.deferred = deferred
        self.metadata = metadata
        self.debug_owner = debug_owner
        self.ownership = ownership
        self.creator_run = creator_run

    @asynccontextmanager
    async def _observe(self):
        watcher = None
        try:
            if self.debug_run_id is not None:
                registration = asyncio.create_task(run_blocking(
                    "agentos-register-debug", agent_run_manager.register_agent_run,
                    self.debug_run_id, self.info, self.debug_owner, lane="control-io", owner="runtime",
                ))
                try:
                    await asyncio.shield(registration)
                except asyncio.CancelledError:
                    await asyncio.gather(registration, return_exceptions=True)
                    raise
                if runtime_state_service.enabled:
                    watcher = asyncio.create_task(_watch_debug_stop(self.debug_run_id, self.debug_owner, self.info))
            with agent_monitoring_context(self.metadata):
                yield
        finally:
            if watcher is not None:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)

    async def stream_response(self, send):
        async with self._observe():
            await super().stream_response(send)

    async def _release(self):
        try:
            await self.body_iterator.aclose()
        finally:
            try:
                _close_execution(self.execution, self.deferred)
            finally:
                try:
                    if self.debug_run_id is not None:
                        status = "stopped" if self.info.stop_event.is_set() else self.info.attempt_outcome or "completed"
                        await run_blocking(
                            "agentos-release-debug", unregister_after_worker_exit, agent_run_manager,
                            self.debug_run_id, self.debug_owner, status, self.info, lane="control-io", owner="runtime",
                        )
                finally:
                    if self.creator_run is not None:
                        _finish_creator_worker(self.creator_run, self.execution, self.info)
                    else:
                        discard_prepared_workspace(self.info)
                    if self.ownership is not None:
                        await release_agentos_sandbox(self.ownership, self.execution.future)

    @asynccontextmanager
    async def consume(self):
        """Apply worker ownership and monitoring when another Runtime handler consumes SSE."""
        try:
            async with self._observe():
                yield self
        finally:
            with CancelScope(shield=True):
                await self._release()

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self._release()


async def _open_ephemeral(payload, actor):
    check_agentos_admission()
    deferred = DeferredAgentRun()
    creator_mode = None if isinstance(payload, PreparedEphemeralRun) else payload.mode
    trajectory = payload.trajectory if isinstance(payload, PreparedCreatorRun) else None
    creator_run = None
    if isinstance(payload, PreparedEphemeralRun):
        agent_id = payload.resource.agent_id
        capacity = agent_run_manager.reserve_agent_capacity(agent_id, RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS)
        materialize = prepare_run_snapshot
    elif isinstance(payload, PreparedAgentCreatorRun):
        agent_id, capacity, materialize = payload.agent_id, None, prepare_agent_creator_run
    else:
        agent_id, capacity, materialize = None, None, prepare_skill_creator_run
    if trajectory is not None and NEXENT_RECOVERY_MODE == "fixed_replicas":
        creator_run = (actor.user_id, trajectory.conversation_id, payload.run_id)
        await _attach_creator_worker(creator_run)
    execution = None
    ownership = None
    try:
        execution = runtime_thread_manager.submit(
            "agent-run",
            ManagedTaskSpec(
                task_name="agentos-ephemeral-run", owner="runtime", run_id=payload.run_id,
                close_hook=deferred.cancel, pass_cancel_event=True,
            ),
            deferred.run,
        )
        if capacity is not None:
            execution.future.add_done_callback(lambda _: agent_run_manager.release_agent_capacity(capacity))
        await runtime_thread_manager.wait_until_started(execution)
        if isinstance(payload, PreparedEphemeralRun):
            ownership = await reserve_agentos_sandbox(
                actor.tenant_id, actor.user_id, f"debug:{payload.run_id}", payload.run_id,
                kind="DEBUG", cancel=deferred.cancel,
            )
        options = {"settle_on_cancel": True} if creator_run is not None else {}
        info = await load_prepared_run(payload, actor, materialize, **options)
    except BaseException:
        if execution is not None:
            _close_execution(execution, deferred)
        elif capacity is not None:
            agent_run_manager.release_agent_capacity(capacity)
        if creator_run is not None:
            _finish_creator_worker(creator_run, execution)
        if ownership is not None:
            await release_agentos_sandbox(ownership, execution.future)
        raise
    info.thread_future = execution.future
    info.thread_manager = runtime_thread_manager
    info.thread_execution_id = execution.execution_id
    extra_metadata = {"agentos_run_id": payload.run_id}
    if trajectory is not None:
        agent_id = payload.system_agent.agent_id
        extra_metadata.update(app_version=APP_VERSION, core_type=info.agent_config.agent_core)
        if trajectory.source_message_id is not None:
            extra_metadata["trajectory_source_message_id"] = str(trajectory.source_message_id)
    metadata = AgentRunMetadata(
        user_id=actor.user_id, tenant_id=actor.tenant_id, agent_id=agent_id,
        conversation_id=trajectory.conversation_id if trajectory is not None else None,
        query=payload.input.trace_query, language=payload.language, is_debug=trajectory is None, memory_enabled=False,
        history_count=len(payload.input.history), minio_files_count=len(payload.input.attachment_refs),
        extra_metadata=extra_metadata,
    )
    debug = isinstance(payload, PreparedEphemeralRun) and payload.debug
    return _EphemeralResponse(
        info, execution, deferred, metadata, debug_owner=debug_owner(actor) if debug else None, creator_mode=creator_mode,
        announce_ready=bool(debug and payload.native_knowledge), ownership=ownership, creator_run=creator_run,
    )


async def open_ephemeral_run(request, payload, actor, *, watch_disconnect: bool = True):
    try:
        execution = _open_ephemeral(payload, actor)
        return await run_until_disconnect(request, execution) if watch_disconnect else await execution
    except ThreadQueueTimedOut as exc:
        return JSONResponse({
            "code": "RUNTIME_QUEUE_TIMEOUT", "message": "Agent runtime queue wait timed out.", "retryable": True,
        }, status_code=429, headers={"Retry-After": str(RuntimeQueueTimeoutError(exc.timeout_seconds).retry_after_seconds)})
    except (ThreadCapacityExceeded, AgentRunConcurrencyExceededError):
        return JSONResponse({
            "code": "RUNTIME_CAPACITY_FULL", "message": "Agent runtime is at capacity.", "retryable": True,
        }, status_code=429, headers={"Retry-After": "1"})


def create_ephemeral_run_router() -> APIRouter:
    router = APIRouter()

    @router.post(AgentOperation.RUN_EPHEMERAL.value, include_in_schema=False)
    async def run_ephemeral(request: Request):
        actor = request.scope.get(PRINCIPAL_KEY)
        if actor is None:
            return JSONResponse({"code": "AGENTOS_UNAUTHORIZED"}, status_code=401)
        try:
            payload = _EPHEMERAL_PAYLOAD.validate_json(request.scope[BODY_KEY])
        except ValidationError:
            return JSONResponse({"code": "AGENTOS_INVALID_REQUEST"}, status_code=422)
        return await open_ephemeral_run(request, payload, actor)

    return router
