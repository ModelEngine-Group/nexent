# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Prepare and project old background requests at their Management owner."""

from infrastructure.rdb import automation_execution
import asyncio
import logging

from contracts.errors.exceptions import AgentBackgroundError
from pydantic import ValidationError

from contracts.agent.requests import AgentRequest
from agentos.protocol import AgentRunReference, AgentStop, BackgroundRun, TrackedBackgroundResult, PreparedTokenOrigin
from agentos.errors import RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError
from agentos.identity import ServicePrincipal
from infrastructure.rdb.agent_admission import AdmissionScopeError
from infrastructure.rdb.conversation_state import conversation_belongs_to
from management.db.automation import repository as runs
from management.db.conversation import prepared_turn as turns
from nexent.core.agents.prompt.user_context import strip_current_time_prefix
from management.services.agent.background.standard import run_background as run_compatible_background
from management.services.agent.preparation.evaluation_snapshot import prepare_conversation_snapshot
from management.services.automation.conversation import automation_conversation_adapter
from nexent.core.concurrency import run_blocking

logger = logging.getLogger(__name__)


async def _io(task, function, *args, **kwargs):
    return await run_blocking(task, function, *args, lane="control-io", owner="management", **kwargs)


async def _project(client, reference, record):
    from management.services.automation.runner import AgentAutomationRunner

    projected = await AgentAutomationRunner()._project_prepared_run(client, reference, record)
    if projected.status != "completed":
        raise AgentBackgroundError("AGENTOS_BACKGROUND_NOT_COMPLETED", status_code=409)
    return TrackedBackgroundResult(
        **reference.model_dump(), assistant_message_id=projected.assistant_message_id, chunks=projected.chunks,
    )


async def _legacy_background(client, payload, actor):
    prepared = await run_compatible_background(client, payload, actor)
    if prepared is not None:
        return prepared
    raise AgentBackgroundError("AGENTOS_INVALID_BACKGROUND_SOURCE", status_code=422)


async def dispatch_background(payload: BackgroundRun, actor: ServicePrincipal) -> TrackedBackgroundResult:
    from management.services.agent.runtime.client import _agentos_client

    try:
        request = AgentRequest.model_validate(payload.request)
    except ValidationError as exc:
        raise AgentBackgroundError("AGENTOS_INVALID_AGENT_REQUEST", status_code=422) from exc
    conversation_id = request.conversation_id
    if request.is_debug or type(conversation_id) is not int or conversation_id <= 0:
        raise AgentBackgroundError("AGENTOS_INVALID_AGENT_REQUEST", status_code=422)
    if not await _io(
        "background-owner", conversation_belongs_to, conversation_id, user_id=actor.user_id, tenant_id=actor.tenant_id,
    ):
        raise AgentBackgroundError("AGENTOS_RUN_NOT_FOUND", status_code=404)
    reference = AgentRunReference(run_id=payload.run_id, conversation_id=conversation_id)
    client = _agentos_client()
    try:
        record = await _io(
            "background-source-run", runs.get_run_by_runtime_id, payload.run_id, actor.tenant_id, actor.user_id,
            conversation_id=conversation_id,
        )
        if record is not None and record["status"] not in {"RUNNING", "SUCCEEDED"}:
            raise AgentBackgroundError("AGENTOS_BACKGROUND_NOT_COMPLETED", status_code=409)
        if record is None:
            return await _legacy_background(client, payload, actor)
        missing_source = record.get("user_message_id") is None or record.get("generated_prompt") is None
        if missing_source and record["status"] != "RUNNING":
            return await _legacy_background(client, payload, actor)
        prompt = strip_current_time_prefix(request.query)
        if (record["conversation_id"], record["runtime_run_id"]) != (conversation_id, payload.run_id) or (
            record.get("generated_prompt") is not None and record["generated_prompt"] != prompt
        ):
            raise AgentBackgroundError("AGENTOS_BACKGROUND_SOURCE_MISMATCH", status_code=409)
        try:
            if record.get("user_message_id") is None:
                source = await _io(
                    "background-source-head", turns.read_saved_user_turn_head,
                    conversation_id, actor.user_id, actor.tenant_id, prompt, request.minio_files,
                )
            else:
                source = await _io(
                    "background-source-message", turns.read_saved_user_turn_by_id,
                    conversation_id, actor.user_id, actor.tenant_id, record["user_message_id"], prompt, request.minio_files,
                )
        except AdmissionScopeError as exc:
            raise AgentBackgroundError("AGENTOS_RUN_NOT_FOUND", status_code=404) from exc
        except turns.PreparedTurnConflict as exc:
            if missing_source:
                return await _legacy_background(client, payload, actor)
            raise AgentBackgroundError("AGENTOS_BACKGROUND_SOURCE_MISMATCH", status_code=409) from exc
        if source.message_source != "AUTOMATION":
            if missing_source:
                return await _legacy_background(client, payload, actor)
            raise AgentBackgroundError("AGENTOS_INVALID_BACKGROUND_SOURCE", status_code=422)
        if record.get("user_message_id") is None:
            try:
                recovered = await _io(
                    "background-source-history", automation_conversation_adapter.load_run_prompt,
                    conversation_id, source.message_id, prompt, actor.user_id, actor.tenant_id,
                )
            except AdmissionScopeError as exc:
                raise AgentBackgroundError("AGENTOS_RUN_NOT_FOUND", status_code=404) from exc
            except turns.PreparedTurnConflict:
                return await _legacy_background(client, payload, actor)
            if (
                recovered["user_message_id"] != source.message_id
                or recovered["assistant_message_index"] != source.message_index + 1
                or [item.model_dump(mode="json") for item in recovered["history"]]
                != [item.model_dump(mode="json") for item in request.history or []]
            ):
                return await _legacy_background(client, payload, actor)
        if missing_source:
            pinned = await _io("background-pin-old-source", automation_execution.update_run, record["run_id"], {
                "generated_prompt": prompt, "user_message_id": source.message_id,
            }, actor.user_id, expected_statuses=["RUNNING"], tenant_id=actor.tenant_id, expected_source={
                "generated_prompt": record.get("generated_prompt"), "user_message_id": record.get("user_message_id"),
            })
            if pinned is None:
                raise AgentBackgroundError("AGENTOS_BACKGROUND_NOT_COMPLETED", status_code=409)
            record.update(pinned)
        if record["status"] == "SUCCEEDED" and record.get("assistant_message_id") is not None:
            return TrackedBackgroundResult(**reference.model_dump(), assistant_message_id=record["assistant_message_id"], chunks=0)
        if record["status"] != "RUNNING":
            raise AgentBackgroundError("AGENTOS_BACKGROUND_NOT_COMPLETED", status_code=409)
        if record.get("projection_message_index") is not None:
            return await _project(client, reference, record)

        request.enable_automation_tool = False
        task_id = record.get("task_id")
        snapshot = await prepare_conversation_snapshot(
            request, reference, actor.user_id, actor.tenant_id, current_user_message_id=source.message_id,
            automation_execution=True,
            token_origin=PreparedTokenOrigin(source="scheduled_task", source_id=str(task_id) if task_id is not None else None),
        )
        if snapshot is None:
            return await _legacy_background(client, payload, actor)
        pending = await _io("background-record-projection", automation_execution.update_run, record["run_id"], {
            "projection_message_index": source.message_index + 1,
            "projection_memory_agent_id": snapshot.resource.agent_id if snapshot.memory_enabled else None,
        }, actor.user_id, expected_statuses=["RUNNING"], tenant_id=actor.tenant_id)
        if pending is None:
            raise AgentBackgroundError("AGENTOS_BACKGROUND_NOT_COMPLETED", status_code=409)
        record.update(pending)
        admitted = await client.start_prepared_run(snapshot, actor.user_id, actor.tenant_id)
        if admitted != reference:
            raise RuntimeServiceUnavailableError("AgentOS returned a different background run")
        return await _project(client, reference, record)
    except asyncio.CancelledError:
        try:
            await asyncio.wait_for(client.stop_run(
                AgentStop(**reference.model_dump(), prevent_start=True), actor.user_id, actor.tenant_id,
            ), timeout=3)
        except (TimeoutError, RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError):
            logger.warning("Background disconnect cancellation deferred run_id=%s", payload.run_id)
        raise
