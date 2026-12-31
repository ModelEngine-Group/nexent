# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Acknowledge a durable first turn before preparing its Agent and model."""

import asyncio
import json
import logging
import re
from contextlib import aclosing

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import StreamingResponse

from contracts.agent.requests import AgentRequest
from agentos.protocol import MAX_REQUEST_BYTES, AgentResume
from contracts.constants.constants import DEFAULT_EN_TITLE, DEFAULT_ZH_TITLE, SAFE_AGENT_STREAM_ERROR_MESSAGE
from contracts.constants.environment import NEXENT_AGENT_CORE
from contracts.errors.exceptions import (
    AGENT_QUEUE_TIMEOUT_MESSAGE, AGENT_THREAD_POOL_TERMINATION_MESSAGES, LEGACY_THREAD_POOL_ERROR_CODES,
    THREAD_POOL_QUEUE_TIMEOUT,
)
from runtime.agentos.prepared.knowledge_tree import resolve_root_version
from web.server.agentos_events import present_public_resume
from infrastructure.rdb.agent_admission import AdmissionRequestConflict, AdmissionScopeError
from infrastructure.rdb.first_conversation_submission import (
    enqueue_first_turn, fail_queued_turn, read_submission, take_queued_turns,
)
from infrastructure.rdb.workbench_skill_records import read_published_workbench_main
from infrastructure.workbench_credentials import conversation_mount_scope, open_workbench_config
from nexent.core.concurrency import run_blocking
from nexent.core.models.capacity_resolver import ProviderCapabilityUnknown
from nexent.monitor import AgentRunMetadata
from nexent.monitor.run_timing import RunTiming
from runtime.agentos.lifecycle.capacity import THREAD_CAPACITY_ERRORS, runtime_capacity_code
from runtime.agentos.conversation.ingress import admit_staged_conversation, project_conversation, sign_outputs
from runtime.agentos.conversation.preparation import _stage_claimed, first_turn_error_code, initial_model_preferences
from runtime.agentos.conversation.title import generate_first_title
from runtime.agentos.lifecycle.commands import resume_run
from runtime.execution.trajectory import record_preparation_failure

logger = logging.getLogger(__name__)
FIRST_KEY = re.compile(r"first-[0-9a-f]{32}")
QUEUE_POLL_SECONDS = 0.5
_title_tasks: set[asyncio.Task[None]] = set()


def is_first_key(value):
    return bool(value and FIRST_KEY.fullmatch(value))


async def _io(name, fn, *args):
    return await run_blocking(name, fn, *args, lane="control-io", owner="runtime")


def _first_turn_settings(request, actor):
    if request.entrypoint == "workbench":
        root = read_published_workbench_main()
        if root is None:
            raise HTTPException(status_code=404, detail={"code": "WORKBENCH_MAIN_UNAVAILABLE"})
        agent_id, version = root["agent_id"], None
    else:
        if not request.agent_id:
            raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_REQUEST"})
        agent_id = request.agent_id
        version = resolve_root_version(agent_id, actor.tenant_id, request.version_no, is_debug=False)
    model_id, preferences = initial_model_preferences(request, actor.tenant_id, version)
    return agent_id, model_id, preferences


async def first_submission_status(actor, key):
    try:
        receipt = await _io("first-conversation-status", read_submission, actor, key)
    except AdmissionScopeError:
        receipt = None
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail={"code": "AGENTOS_ADMISSION_UNAVAILABLE"}) from exc
    if receipt is None:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_SUBMISSION_NOT_FOUND"})
    return receipt


def _sse(kind, content, *, code=None, retryable=False):
    frame = {"type": kind, "content": content}
    if code is not None:
        frame["code"] = code
    if retryable:
        frame["retryable"] = True
    return f"data: {json.dumps(frame, ensure_ascii=False)}\n\n"


async def _first_events(receipt, actor, key):
    conversation_id = receipt["conversation_id"]
    yield _sse("conversation_created", {"conversation_id": conversation_id, "title_managed": True})
    try:
        while receipt["status"] == "queued":
            await asyncio.sleep(QUEUE_POLL_SECONDS)
            receipt = await first_submission_status(actor, key)
        if receipt["status"] == "stopped":
            yield 'event: stream_status\ndata: {"status":"stopped"}\n\n'
            return
        if receipt["status"] != "admitted":
            code = receipt.get("error_code")
            code = LEGACY_THREAD_POOL_ERROR_CODES.get(code, code)
            message = AGENT_THREAD_POOL_TERMINATION_MESSAGES.get(code, SAFE_AGENT_STREAM_ERROR_MESSAGE)
            yield _sse("error", message, code=code)
            return
        cursor = AgentResume(conversation_id=conversation_id, run_id=receipt["run_id"])
        upstream = await resume_run(cursor, actor)

        async def project():
            return await project_conversation(cursor, actor)

        response = present_public_resume(
            upstream, cursor, actor.user_id, on_terminal=project, sign_outputs=sign_outputs,
            agent_core=NEXENT_AGENT_CORE, opening_events=receipt.get("opening_events", ()),
        )
        if response.status_code != 200:
            yield _sse("error", SAFE_AGENT_STREAM_ERROR_MESSAGE)
            return
        async with aclosing(response.body_iterator) as frames:
            async for frame in frames:
                yield frame
    except THREAD_CAPACITY_ERRORS as exc:
        code = runtime_capacity_code(exc)
        message = (AGENT_QUEUE_TIMEOUT_MESSAGE if code == THREAD_POOL_QUEUE_TIMEOUT
                   else "The thread pool is at capacity. Please reconnect shortly.")
        yield _sse("error", message, code=code, retryable=True)
    except (HTTPException, RuntimeError, SQLAlchemyError):
        logger.warning("Could not attach first conversation stream conversation_id=%s", conversation_id)
        yield _sse("error", SAFE_AGENT_STREAM_ERROR_MESSAGE)


async def open_first_conversation(payload, request, actor):
    if request.conversation_id is not None or request.clarification_response is not None or request.entrypoint == "automation":
        raise HTTPException(status_code=422, detail={"code": "AGENTOS_INVALID_FIRST_TURN"})
    if len(payload.model_dump_json().encode()) > MAX_REQUEST_BYTES:
        raise HTTPException(status_code=413, detail={"code": "AGENTOS_REQUEST_TOO_LARGE"})
    try:
        agent_id, model_id, preferences = await _io("first-conversation-agent", _first_turn_settings, request, actor)
        title = DEFAULT_EN_TITLE if payload.language == "en" else DEFAULT_ZH_TITLE
        receipt, question = await _io(
            "first-conversation-enqueue", enqueue_first_turn, payload, request, actor, agent_id, title,
            model_id, preferences,
        )
    except AdmissionScopeError as exc:
        raise HTTPException(status_code=404, detail={"code": "AGENTOS_RUN_NOT_FOUND"}) from exc
    except AdmissionRequestConflict as exc:
        raise HTTPException(status_code=409, detail={"code": "AGENTOS_IDEMPOTENCY_CONFLICT"}) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail={"code": "AGENTOS_ADMISSION_UNAVAILABLE"}) from exc
    if question and question.strip():
        # The title belongs to the conversation, even if the browser closes its stream.
        task = asyncio.create_task(generate_first_title(receipt["conversation_id"], question, payload.language, actor))
        _title_tasks.add(task)
        task.add_done_callback(_title_tasks.discard)
    headers = {
        "conversation_id": str(receipt["conversation_id"]), "run_id": receipt["run_id"],
        "X-AgentOS-Run-ID": receipt["run_id"], "Cache-Control": "no-store", "X-Accel-Buffering": "no",
        "X-Conversation-Title-Managed": "true",
    }
    if receipt["user_message_id"] is not None:
        headers.update({"X-User-Message-Id": str(receipt["user_message_id"]), "X-User-Message-Index": "0"})
    return StreamingResponse(_first_events(receipt, actor, payload.idempotency_key),
                             media_type="text/event-stream", headers=headers)


async def _prepare_job(job):
    timing = RunTiming(run_id=job.reference.run_id)
    timing.start()
    request = None
    try:
        queued_request = job.payload.request
        if queued_request.get("workbench") is not None:
            scope = conversation_mount_scope(job.actor.user_id, job.reference.conversation_id)
            queued_request = {**queued_request, "workbench": open_workbench_config(queued_request["workbench"], scope)}
        request = AgentRequest.model_validate(queued_request)
        prepared = await _stage_claimed(job.payload, request, job.actor, first_job=job)
        await admit_staged_conversation(prepared, job.actor)
    except Exception as exc:
        timing.finish()
        if isinstance(exc, ProviderCapabilityUnknown):
            error_code = "model_capacity_not_configured"
        elif isinstance(exc, THREAD_CAPACITY_ERRORS):
            error_code = runtime_capacity_code(exc)
        else:
            error_code = first_turn_error_code(exc)
        logger.warning("First conversation preparation failed run_id=%s error=%s status=%s",
                       job.reference.run_id, type(exc).__name__, getattr(exc, "status_code", None),
                       exc_info=True)
        if error_code in AGENT_THREAD_POOL_TERMINATION_MESSAGES:
            persisted = await run_blocking(
                "first-conversation-failure", fail_queued_turn, job, error_code,
                lane="run-finalization", owner="runtime",
            )
        else:
            persisted = await _io("first-conversation-failure", fail_queued_turn, job, error_code)
        if persisted:
            # Older queued records have no resolved root ID. Only native requests
            # had their requested Agent and explicit version authorized at enqueue.
            native = request is not None and request.entrypoint != "workbench"
            metadata = AgentRunMetadata(
                tenant_id=job.actor.tenant_id, user_id=job.actor.user_id, conversation_id=job.reference.conversation_id,
                agent_id=job.agent_id or (request.agent_id if native else None),
                agent_version_no=request.version_no if native else None, query=request.query if request else None,
                language=job.payload.language, is_debug=False,
                extra_metadata={
                    "agentos_run_id": job.reference.run_id, "core_type": NEXENT_AGENT_CORE,
                    "trajectory_source_message_id": str(job.source.message_id),
                },
            )
            trace_code = error_code
            if isinstance(exc, HTTPException) and isinstance(exc.detail, dict):
                trace_code = exc.detail.get("code")
            await record_preparation_failure(metadata, timing, "first_turn", trace_code, failure=exc)


async def recover_first_turns():
    while True:
        try:
            jobs = await _io("first-conversation-claim", take_queued_turns, 4)
            await asyncio.gather(*(_prepare_job(job) for job in jobs))
        except Exception as exc:
            logger.warning("Could not recover first conversation turns error=%s", type(exc).__name__)
        await asyncio.sleep(QUEUE_POLL_SECONDS)
