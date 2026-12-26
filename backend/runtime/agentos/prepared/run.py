# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Execute signed conversation snapshots and retain Runtime observer events."""

import asyncio
import json
import logging
from concurrent.futures import Future
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Callable

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse

from agentos.protocol import BODY_KEY, PRINCIPAL_KEY, AgentOperation, AgentRunReference, PreparedAgentRun
from contracts.constants.environment import (
    APP_VERSION, NEXENT_AGENT_CORE, NEXENT_RECOVERY_MODE, RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS,
)
from agentos.identity import ServicePrincipal
from contracts.conversation.metrics import PENDING_TURN_METRICS
from infrastructure.rdb.agent_execution import (
    ActiveExecutionError, RunIdentity, begin_execution, finish_execution, mark_running, track_execution,
    untrack_execution,
)
from infrastructure.rdb.conversation_state import load_execution_result_record
from infrastructure.redis.agent_events import JOURNAL_BATCH_SIZE, AsyncRunJournal, JournalWriteCancelled
from infrastructure.redis.run_state import runtime_state_service
from nexent.core.concurrency import ManagedTaskSpec, ThreadCapacityExceeded, ThreadQueueTimedOut, run_blocking
from nexent.core.agents.context.execution_history import ExecutionHistory
from nexent.core.agents.context.native_history import decode_history_event
from nexent.monitor import AgentRunMetadata, agent_monitoring_context
from nexent.core.agents.orchestration.entry import DeferredAgentRun, agent_run
from nexent.monitor.run_timing import RunTiming
from permission.authorization.workbench_plan import ResolvedSkillMount
from runtime.agentos.lifecycle.capacity import THREAD_CAPACITY_ERRORS, runtime_capacity_code, runtime_capacity_response
from runtime.agentos.prepared.automation import request_automation_proposal
from runtime.agentos.prepared.evaluation import (
    discard_prepared_workspace, load_prepared_run, prepare_run_snapshot, release_prepared_run,
)
from runtime.agentos.conversation.history_sources import discover_summary_sources
from contracts.errors.exceptions import AgentRunConcurrencyExceededError
from runtime.execution.registry import agent_run_manager
from runtime.agentos.stop_monitor import prepared_run_stops
from runtime.sandbox.ownership import OwnedSandboxRun, release_agentos_sandbox, reserve_agentos_sandbox
from runtime.execution.threads import agent_stream_producer_tasks, runtime_thread_manager
from runtime.execution.trajectory import record_preparation_failure

logger = logging.getLogger(__name__)


@dataclass
class _AdmissionSlot:
    """Hold one runtime slot for the lifetime of its worker."""

    token: str
    worker: Future | None = None
    execution: object = None
    deferred: DeferredAgentRun | None = None
    ownership: OwnedSandboxRun | None = None
    lease_lost: asyncio.Event | None = None
    cleanup: Callable[[], bool | None] | None = None
    workbench_skills: tuple[ResolvedSkillMount, ...] = field(default=(), repr=False)

    async def start_worker(self, run_id):
        self.deferred = DeferredAgentRun()
        self.execution = runtime_thread_manager.submit(
            "agent-run",
            ManagedTaskSpec(
                task_name="agentos-prepared-run", owner="runtime", run_id=run_id,
                close_hook=self.deferred.cancel, pass_cancel_event=True,
            ),
            self.deferred.run,
        )
        self.worker = self.execution.future
        await runtime_thread_manager.wait_until_started(self.execution)

    def cancel_worker(self):
        if self.deferred is not None and (self.worker is None or not self.worker.done()):
            self.deferred.cancel()

    def release(self, _completed=None):
        if self.worker is not None and not self.worker.done():
            self.worker.add_done_callback(self.release)
            return
        agent_run_manager.release_agent_capacity(self.token)


async def _control_io(task, function, *args, **kwargs):
    return await run_blocking(task, function, *args, lane="control-io", owner="runtime", **kwargs)


async def _wait_for_stop(identity, lease_lost=None):
    await prepared_run_stops.wait(identity, lease_lost)


async def _snapshot_chunks(info, slot=None):
    for event in info.agent_config.pre_run_tool_events:
        yield json.dumps(event, ensure_ascii=False)
    options = {} if slot is None or slot.execution is None else {
        "execution": slot.execution, "deferred_run": slot.deferred,
    }
    stream = agent_run(info, thread_manager=runtime_thread_manager, batch_size=JOURNAL_BATCH_SIZE, **options)
    async with aclosing(stream) as chunks:
        async for chunk in chunks:
            yield chunk


def _read_execution_result(user_id, tenant_id, conversation_id, message_id, unit_index):
    record = load_execution_result_record(user_id, tenant_id, conversation_id, message_id, unit_index)
    if record["record_type"] == "tool_result":
        event = decode_history_event(record)
        if event is None or not event.get("call_id"):
            raise ValueError("Invalid persisted native execution result")
        return event["result"]
    payload = json.loads(record["content"])
    if not isinstance(payload, dict) or not isinstance(payload.get("content"), str):
        raise ValueError("Invalid persisted execution content")
    return payload["content"]


async def _automation_proposal_chunks(info, payload, actor):
    reference = AgentRunReference(conversation_id=payload.conversation_id, run_id=payload.run_id)
    try:
        result = await request_automation_proposal(reference, actor)
        message = result.get("user_message")
        if not isinstance(message, str) or not message:
            raise RuntimeError("Scheduled-task proposal response is missing its message")
        if result["status"] == "proposal_ready":
            proposal = result.get("proposal")
            if not isinstance(proposal, dict) or not proposal.get("proposal_id"):
                raise RuntimeError("Scheduled-task proposal response is missing its proposal")
            yield json.dumps({
                "type": "automation_proposal",
                "content": json.dumps(proposal, ensure_ascii=False),
            }, ensure_ascii=False)
        elif result["status"] == "task_confirmed":
            confirmation = result.get("confirmation")
            if not isinstance(confirmation, dict) or any(
                type(confirmation.get(key)) is not int or confirmation[key] <= 0
                for key in ("proposal_id", "task_id")
            ):
                raise RuntimeError("Scheduled-task confirmation response is missing its receipt")
            yield json.dumps({"type": "automation_confirmation", "content": json.dumps(confirmation)})
        elif result["status"] == "error":
            info.attempt_outcome = "failed"
    except RuntimeError:
        logger.warning("Scheduled-task proposal request failed for run %s", reference.run_id)
        info.attempt_outcome = "failed"
        message = (
            "暂时无法处理定时任务请求，请稍后重试。"
            if payload.language == "zh"
            else "The scheduled-task request could not be processed. Try again shortly."
        )
    yield json.dumps({"type": "final_answer", "content": message}, ensure_ascii=False)


def _execution_record(history, event):
    value = event.get("content")
    try:
        value = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return None, None
    key = value.get("execution_key") if isinstance(value, dict) else None
    record = history.get(key) if isinstance(key, str) else None
    return (key, record) if record is not None and record.reference is None else (None, None)


def _event_frame(kind, payload):
    # Re-encode JSON to keep each payload within one SSE data line.
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"event: {kind}\ndata: {data}\n\n"


class _RunEventWriter:
    """Keep cursor allocation and dependent execution facts behind the same commit boundary."""

    def __init__(self, journal, run_id):
        self.journal = journal
        self.run_id = run_id
        self.index = 0
        self.facts = {}
        self.write_failed = False

    async def write(self, frames):
        if not frames:
            return
        self.write_failed = True
        try:
            if len(frames) == 1:
                await self.journal.append(self.index + 1, frames[0])
            else:
                await self.journal.append_batch(self.index + 1, frames)
        except JournalWriteCancelled as exc:
            # A size split can leave only a prefix committed. Resume metrics at its actual tail.
            self.index = exc.last_index
            self.write_failed = False
            raise
        self.index += len(frames)
        self.write_failed = False

    async def append(self, kind, payload):
        await self.write([_event_frame(kind, payload)])

    async def write_snapshot(self, chunks, history):
        frames = []
        for chunk in chunks:
            try:
                event = json.loads(chunk)
                if not isinstance(event, dict):
                    raise ValueError("Expected a prepared observer event")
                if event.get("type") == "skill_artifact":
                    raise ValueError("Prepared runs cannot journal local skill artifact paths")
            except (ValueError, TypeError):
                # Preserve the valid prefix just as the individual writer did.
                await self.write(frames)
                raise
            if event.get("type") != "execution_result":
                frames.append(_event_frame("agentos_observer", event))
                continue

            await self.write(frames)
            frames = []
            key, record = _execution_record(history, event)
            if record is None:
                continue
            fact = record.payload()
            for field in ("invocation_id", "tool_call_id", "step_id"):
                if isinstance(event.get(field), str):
                    fact[field] = event[field]
            await self.append("agentos_execution_fact", fact)
            history.bind_run(key, self.run_id, self.index)
            self.facts[self.index] = (record, fact.get("summary"), fact.get("model_view"))
        await self.write(frames)

    async def finish(self, metrics, *, compaction_scope=None):
        # An unconfirmed write may have committed only a prefix. Terminal repair
        # uses the actual Redis tail, so do not append metrics at a guessed ID.
        if self.write_failed:
            return
        if metrics is not None:
            turn_metrics = metrics.finish()
            if compaction_scope is not None:
                turn_metrics["ops_compaction_scope"] = compaction_scope
            await self.append("agentos_observer", {"type": PENDING_TURN_METRICS, "content": turn_metrics})
        for fact_index, (record, original_summary, original_view) in self.facts.items():
            update = {}
            if record.summary and record.summary != original_summary:
                update["summary"] = record.summary
            if record.model_view is not None and record.model_view != original_view:
                update["model_view"] = record.model_view
            if update:
                await self.append("agentos_execution_summary", {"fact_sequence": fact_index, **update})


async def _run_snapshot(payload, actor, identity, journal, slot=None):
    options = {"settle_on_cancel": True} if NEXENT_RECOVERY_MODE == "fixed_replicas" else {}
    origin = getattr(payload, "token_origin", None)
    metadata = AgentRunMetadata(
        user_id=actor.user_id, tenant_id=actor.tenant_id, conversation_id=identity.conversation_id,
        agent_id=payload.resource.agent_id, query=payload.input.trace_query, language=payload.language,
        is_debug=False, memory_enabled=bool(payload.memory_enabled), history_count=len(payload.input.history),
        minio_files_count=len(payload.input.attachment_refs),
        extra_metadata={
            "agentos_run_id": identity.run_id,
            "app_version": APP_VERSION,
            **({"workbench_version": payload.workbench_config_version}
               if payload.workbench_config_version is not None else {}),
        },
        monitoring_initiator_source=origin.source if origin is not None else None,
        monitoring_initiator_source_id=origin.source_id if origin is not None else None,
    )
    timing = RunTiming(run_id=identity.run_id)
    timing.start()
    info = None
    try:
        try:
            info = await load_prepared_run(
                payload, actor,
                partial(prepare_run_snapshot, workbench_skills=slot.workbench_skills)
                if slot is not None and slot.workbench_skills else prepare_run_snapshot,
                **options,
            )
        finally:
            if slot is not None:
                slot.workbench_skills = ()
        return await _run_loaded_snapshot(info, payload, actor, identity, journal, slot, metadata)
    except Exception as exc:
        # Once submitted, the SDK worker owns its root, including its own setup failures.
        if not payload.automation_proposal_only and (info is None or info.thread_future is None):
            timing.finish()
            code = exc.detail.get("code") if isinstance(exc, HTTPException) and isinstance(exc.detail, dict) else None
            failed_metadata = replace(
                metadata, agent_name=payload.resource.name, agent_version_no=payload.resource.version_no,
                extra_metadata={**metadata.extra_metadata, "core_type": NEXENT_AGENT_CORE},
            )
            await record_preparation_failure(failed_metadata, timing, "runtime", code, failure=exc)
        raise


async def _run_loaded_snapshot(info, payload, actor, identity, journal, slot, metadata):
    from nexent.core.model_service.turn_usage import TurnMetrics

    metrics = None if payload.automation_proposal_only else TurnMetrics(identity.run_id)
    info.turn_metrics = metrics
    try:
        agent_run_manager.register_agent_run(identity.conversation_id, info, identity.user_id)
    except BaseException:
        discard_prepared_workspace(info)
        raise

    status = "failed"
    writer = _RunEventWriter(journal, identity.run_id)
    try:
        versions = {
            "agent_id": payload.resource.agent_id,
            "agent_version_no": payload.resource.version_no,
            "model_id": payload.models.llm.model_id,
            "model_revision": payload.models.llm.revision,
            "mounted_agents": [
                {"agent_id": item.agent_id, "version_no": item.version_no}
                for item in payload.resource.subagents
            ],
        }
        if payload.runtime_metadata_version is not None:
            versions["runtime_metadata_version"] = payload.runtime_metadata_version
        if payload.workbench_config_version is not None:
            versions["workbench_config_version"] = payload.workbench_config_version
        if not versions["mounted_agents"]:
            del versions["mounted_agents"]
        if not await _control_io("agentos-prepared-running", mark_running, identity, versions):
            status = "stopped"
            return status
        checkpoint = payload.historical_context.history_summary if payload.historical_context is not None else None
        history = ExecutionHistory(read_conversation_result=partial(
            _read_execution_result, actor.user_id, actor.tenant_id, identity.conversation_id,
        ), discover_summary_sources=(partial(
            discover_summary_sources, actor.user_id, actor.tenant_id, identity.conversation_id,
            checkpoint.unit_id, checkpoint.covered_through_message_id,
        ) if checkpoint is not None else None))
        info.observer.execution_history = history
        if (checkpoint is not None and payload.historical_context.display_previous_summary is True
                and not payload.automation_proposal_only):
            await writer.append("agentos_observer", {
                "type": "history_summary",
                "content": json.dumps({
                    "status": "accepted", "summary": checkpoint.summary,
                    "covered_through_message_id": checkpoint.covered_through_message_id,
                    "display_id": f"checkpoint:{checkpoint.unit_id}", "display_scope": "turn_start",
                    **checkpoint.model_dump(include={"history_tokens_before", "history_tokens_after"}, exclude_none=True),
                }, ensure_ascii=False),
            })
        with agent_monitoring_context(metadata):
            stream = (
                _automation_proposal_chunks(info, payload, actor)
                if payload.automation_proposal_only else _snapshot_chunks(info, slot)
            )
            async with aclosing(stream) as chunks:
                async for snapshot in chunks:
                    await writer.write_snapshot([snapshot] if isinstance(snapshot, str) else snapshot, history)
        status = info.attempt_outcome or "completed"
        return status
    except asyncio.CancelledError:
        status = "stopped"
        raise
    finally:
        try:
            compaction_scope = None
            if metrics is not None and status == "completed":
                timing = getattr(info, "run_timing", None)
                started = timing.execution_started_at if timing is not None else None
                if started is not None:
                    compaction_scope = {
                        "agent_id": payload.resource.agent_id,
                        "execution_started_at": started.isoformat(),
                    }
            await writer.finish(metrics, compaction_scope=compaction_scope)
        finally:
            if slot is None:
                release_prepared_run(info, identity.conversation_id, identity.user_id, status)
            else:
                if slot.execution is None:
                    slot.worker = info.thread_future
                slot.cleanup = partial(release_prepared_run, info, identity.conversation_id, identity.user_id, status)


def _commit_terminal(identity, status, slot=None):
    """Finish only after worker cleanup, away from the producer event loop."""
    released = slot is None or slot.cleanup is None or slot.cleanup() is not False
    if not released and status != "stopped":
        status = "failed"
    return finish_execution(identity, status), status


async def _finish_producer(runner, monitor, identity, journal, status, slot=None, *, error_code=None):
    for task in (runner, monitor):
        if not task.done():
            task.cancel()
    await asyncio.gather(runner, monitor, return_exceptions=True)
    if slot is not None:
        slot.cancel_worker()
        if slot.worker is not None and not slot.worker.done():
            await asyncio.gather(asyncio.wrap_future(slot.worker), return_exceptions=True)

    started = False

    def commit():
        nonlocal started
        started = True
        return _commit_terminal(identity, status, slot)

    try:
        while True:
            try:
                finished, status = await run_blocking(
                    "agentos-prepared-finish", commit, lane="run-finalization", owner="runtime",
                )
                break
            except (ThreadCapacityExceeded, ThreadQueueTimedOut):
                if started:
                    raise
                if slot is None or slot.cleanup is None:
                    # No local resources remain. Let lease expiry reconcile the terminal.
                    untrack_execution(identity)
                    raise
                # Retain cleanup ownership until the managed lane admits this worker.
                await asyncio.sleep(0.05)
    except (SQLAlchemyError, RuntimeError, ThreadQueueTimedOut):
        logger.exception("Prepared AgentOS terminal will be reconciled run_id=%s", identity.run_id)
        return False
    if finished:
        try:
            if error_code is None:
                await journal.repair_terminal(status)
            else:
                await journal.repair_terminal(status, error_code=error_code)
        except (RedisError, RuntimeError):
            logger.exception("Prepared AgentOS journal will be reconciled run_id=%s", identity.run_id)
    return finished


async def _produce(payload, actor, identity, journal, slot=None):
    status = "failed"
    error_code = None
    runner = asyncio.create_task(_run_snapshot(payload, actor, identity, journal, slot))
    lease_lost = slot.lease_lost if slot is not None else None
    monitor = asyncio.create_task(_wait_for_stop(identity, lease_lost) if lease_lost is not None else _wait_for_stop(identity))
    try:
        done, _ = await asyncio.wait((runner, monitor), return_when=asyncio.FIRST_COMPLETED)
        if runner in done:
            status = "stopped" if runner.cancelled() else runner.result()
        else:
            monitor.result()
            status = "stopped"
    except asyncio.CancelledError:
        status = "stopped"
        raise
    except (ThreadCapacityExceeded, ThreadQueueTimedOut) as exc:
        error_code = runtime_capacity_code(exc)
        logger.warning("Prepared AgentOS run terminated run_id=%s lane=%s code=%s", identity.run_id, exc.lane, error_code)
    except Exception:
        logger.exception("Prepared AgentOS run failed run_id=%s", identity.run_id)
    finally:
        # Keep joining the owned worker and terminal write during repeated shutdown cancellation.
        async def finalize():
            settled = False
            try:
                settled = await _finish_producer(runner, monitor, identity, journal, status, slot, error_code=error_code)
            finally:
                if slot is not None and slot.ownership is not None and not settled:
                    slot.ownership.coordinator.signal_lost()
            if settled and slot is not None and slot.ownership is not None:
                await release_agentos_sandbox(slot.ownership, slot.worker)

        cleanup = asyncio.create_task(finalize())
        cancelled = False
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                cancelled = True
        cleanup.result()
        if cancelled:
            raise asyncio.CancelledError


async def _start_journal(identity, *, agent_scope=None):
    try:
        quota = {"agent_scope": agent_scope, "agent_limit": RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS} if agent_scope else {}
        await _control_io("agentos-prepared-begin", begin_execution, identity, **quota)
    except PermissionError as exc:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"}) from exc
    except ActiveExecutionError as exc:
        raise HTTPException(status_code=409, detail={"code": "AGENTOS_RUN_ALREADY_ACTIVE"}) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail={"code": "AGENTOS_EXECUTION_STORE_UNAVAILABLE"}) from exc

    track_execution(identity)
    journal = AsyncRunJournal(
        identity.tenant_id, identity.user_id, identity.conversation_id, identity.run_id, retain_for_projection=True,
    )
    try:
        await journal.start()
    except (RedisError, RuntimeError) as exc:
        try:
            await run_blocking("agentos-prepared-reject", finish_execution, identity, "failed",
                               lane="run-finalization", owner="runtime")
        except (SQLAlchemyError, RuntimeError, ThreadQueueTimedOut) as cleanup_error:
            if isinstance(cleanup_error, THREAD_CAPACITY_ERRORS):
                untrack_execution(identity)
            logger.exception("Prepared AgentOS admission cleanup will be reconciled run_id=%s", identity.run_id)
        if isinstance(exc, THREAD_CAPACITY_ERRORS):
            raise
        raise HTTPException(status_code=503, detail={"code": "AGENTOS_EVENT_STORE_UNAVAILABLE"}) from exc
    return journal


async def _admit(payload, actor, *, workbench_skills=()):
    identity = RunIdentity(actor.tenant_id, actor.user_id, payload.conversation_id, payload.run_id)
    key = payload.resource.agent_id
    if payload.workbench_config_version is not None:
        key = f"{actor.tenant_id}:workbench_main"
    slot = _AdmissionSlot(
        agent_run_manager.reserve_agent_capacity(key, RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS),
        workbench_skills=workbench_skills,
    )
    try:
        options = {}
        if NEXENT_RECOVERY_MODE == "fixed_replicas":
            await slot.start_worker(identity.run_id)
            options["agent_scope"] = "workbench_main" if payload.workbench_config_version is not None else f"agent:{key}"
        loop = asyncio.get_running_loop()
        lost = asyncio.Event()
        slot.ownership = await reserve_agentos_sandbox(
            identity.tenant_id, identity.user_id, identity.conversation_id, identity.run_id, kind="CHAT",
            cancel=lambda: loop.call_soon_threadsafe(lost.set),
        )
        if slot.ownership is not None:
            slot.lease_lost = lost
        journal = await _start_journal(identity, **options)
        producer = asyncio.create_task(_produce(payload, actor, identity, journal, slot), name=f"agentos-run:{identity.run_id}")
    except BaseException:
        slot.cancel_worker()
        try:
            if slot.ownership is not None:
                await release_agentos_sandbox(slot.ownership, slot.worker)
        finally:
            slot.release()
        raise
    producer.add_done_callback(slot.release)
    agent_stream_producer_tasks.add(producer)
    producer.add_done_callback(agent_stream_producer_tasks.discard)
    return AgentRunReference(conversation_id=identity.conversation_id, run_id=identity.run_id)


async def start_prepared_run(
    payload: PreparedAgentRun, actor: ServicePrincipal, *, workbench_skills: tuple[ResolvedSkillMount, ...] = (),
) -> AgentRunReference:
    if not runtime_state_service.enabled:
        raise HTTPException(status_code=503, detail={"code": "AGENTOS_EVENT_STORE_UNAVAILABLE"})

    # Settle an admitted run even if the caller drops the acknowledgement.
    admission = asyncio.create_task(_admit(payload, actor, workbench_skills=workbench_skills))
    try:
        return await asyncio.shield(admission)
    except asyncio.CancelledError:
        await asyncio.gather(admission, return_exceptions=True)
        raise


def create_prepared_run_router() -> APIRouter:
    router = APIRouter()

    @router.post(AgentOperation.RUN.value, status_code=202, include_in_schema=False)
    async def submit(request: Request):
        actor = request.scope.get(PRINCIPAL_KEY)
        if actor is None:
            return JSONResponse({"code": "AGENTOS_UNAUTHORIZED"}, status_code=401)
        try:
            payload = PreparedAgentRun.model_validate_json(request.scope[BODY_KEY])
        except ValidationError:
            return JSONResponse({"code": "AGENTOS_INVALID_REQUEST"}, status_code=422)
        try:
            return await start_prepared_run(payload, actor)
        except (AgentRunConcurrencyExceededError, ThreadCapacityExceeded, ThreadQueueTimedOut) as exc:
            return runtime_capacity_response(exc)

    return router
