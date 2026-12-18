# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run an A2A snapshot locally and convert Runtime events to A2A responses."""

import json
import logging
from contextlib import aclosing, asynccontextmanager
from datetime import datetime, timezone

from fastapi import HTTPException

from agentos.northbound.a2a import NorthboundA2ATask
from contracts.integration.a2a import answer_artifact
from agent_execution.output.a2a import (
    A2AOutput,
    a2a_agent_adapter as adapter,
)
from agent_execution.output.agentos_events import iter_sse_frames, present_ephemeral_stream
from infrastructure.rdb.a2a_task_records import load_task_view, store_task_result
from nexent.core.concurrency import run_blocking
from runtime.agentos.conversation.ingress import sign_outputs
from runtime.agentos.lifecycle.ephemeral import open_ephemeral_run

logger = logging.getLogger(__name__)


class A2AExecutionError(Exception):
    """Safe error text for inclusion in an A2A response."""


def _timestamp():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@asynccontextmanager
async def _run_events(request, prepared, actor):
    snapshot = prepared.snapshot
    if snapshot is None:
        raise A2AExecutionError(prepared.error or "Agent resources could not be prepared for AgentOS")
    run = await open_ephemeral_run(request, snapshot, actor, watch_disconnect=False)
    if run.status_code != 200:
        error = json.loads(run.body)
        raise A2AExecutionError(error.get("message", "Agent Runtime rejected the run"))
    async with run.consume():
        projected = present_ephemeral_stream(run, actor.user_id, snapshot.run_id, sign_outputs=sign_outputs)
        async with aclosing(_decode_events(projected)) as events:
            yield events


async def _decode_events(response):
    async with aclosing(iter_sse_frames(response)) as frames:
        async for frame in frames:
            if frame.startswith(b"data: "):
                event = json.loads(frame[6:])
                if isinstance(event, dict):
                    yield event


async def get_task(task: NorthboundA2ATask, actor):
    result = await run_blocking(
        "a2a-task-view", load_task_view, task.task_id, task.endpoint_id, actor.tenant_id, actor.user_id,
        lane="control-io", owner="runtime",
    )
    if result is None:
        raise HTTPException(status_code=404, detail={"code": "A2A_TASK_NOT_FOUND"})
    return result


async def _project(actor, endpoint_id, prepared, text, *, failed=False):
    found = await run_blocking(
        "a2a-task-result", store_task_result, prepared.task_id, endpoint_id, actor.tenant_id, actor.user_id,
        text, failed=failed, lane="control-io", owner="runtime",
    )
    if not found:
        raise HTTPException(status_code=404, detail={"code": "A2A_TASK_NOT_FOUND"})


async def _report_failure(actor, endpoint_id, prepared, exc):
    message = str(exc) if isinstance(exc, A2AExecutionError) else "Agent execution failed"
    logger.warning("Inbound A2A execution failed for endpoint %s: %s", endpoint_id, type(exc).__name__)
    try:
        await _project(actor, endpoint_id, prepared, message, failed=True)
    except Exception:
        logger.exception("Failed to record inbound A2A execution failure")
    return message


async def send_message(request, endpoint_id, prepared, actor):
    try:
        output = A2AOutput()
        async with _run_events(request, prepared, actor) as events:
            async for event in events:
                output.observe(event)
        final_answer = output.finish()
        await _project(actor, endpoint_id, prepared, final_answer)
    except Exception as exc:
        message = await _report_failure(actor, endpoint_id, prepared, exc)
        return adapter.build_a2a_message_response(
            role="ROLE_AGENT", text=f"Error: {message}", context_id=prepared.context_id, task_id=prepared.task_id,
        )

    if prepared.is_complex:
        return adapter.build_a2a_task_response(
            task_id=prepared.task_id, status="TASK_STATE_COMPLETED",
            artifacts=[answer_artifact(final_answer)] if final_answer else None,
            context_id=prepared.context_id, timestamp=_timestamp(),
        )
    return adapter.build_a2a_message_response(
        role="ROLE_AGENT", text=final_answer,
        context_id=prepared.context_id, task_id=prepared.task_id,
    )


async def stream_message(request, endpoint_id, prepared, actor):
    task_id, context_id = prepared.task_id, prepared.context_id
    yield adapter.build_a2a_task_response(task_id, "TASK_STATE_WORKING", context_id=context_id)
    output = A2AOutput()
    try:
        async with _run_events(request, prepared, actor) as events:
            async for event in events:
                update = output.update(event, task_id, context_id)
                if update is not None:
                    yield update
        await _project(actor, endpoint_id, prepared, output.finish())
    except Exception as exc:
        message = await _report_failure(actor, endpoint_id, prepared, exc)
        status_message = adapter.build_a2a_message_response(
            text=message, context_id=context_id, task_id=task_id,
        )["message"]
        yield adapter.build_a2a_task_event(
            task_id, "taskStatusUpdate",
            {"status": {"state": "TASK_STATE_FAILED", "message": status_message}}, context_id,
        )
        return

    yield adapter.build_a2a_task_event(
        task_id, "taskStatusUpdate",
        {"status": {"state": "TASK_STATE_COMPLETED", "timestamp": _timestamp()}}, context_id,
    )
