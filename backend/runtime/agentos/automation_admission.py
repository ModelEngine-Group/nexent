# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Admit manual automation runs with Runtime's execution state and database."""

import asyncio

from anyio import CancelScope
from contracts.agentos import CompatibilityStop
from contracts.automation_ingress import (
    AutomationManualAdmission,
    AutomationPreparedSource,
)
from contracts.errors.exceptions import (
    AgentNotFoundError,
    AutomationCapabilityBindingInvalidError,
    AutomationCapabilityNotReadyError,
    AutomationNotFoundError,
    ForbiddenError,
    RunModelControlsError,
    RuntimeServiceTimeoutError,
    RuntimeServiceUnavailableError,
    RuntimeUpstreamError,
    SnapshotCompilationError,
    ValidationError,
    WorkbenchError,
)
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from nexent.core.concurrency import (
    ThreadCapacityExceeded,
    ThreadQueueTimedOut,
    run_blocking,
)
from runtime.agentos.automation_capabilities import resolve_agent_capabilities
from runtime.agentos.automation_snapshot import compile_manual_automation_turn
from runtime.agentos.memory_preparation import prepare_snapshot_memory
from runtime.agentos.resume import find_active
from sqlalchemy.exc import SQLAlchemyError

from backend.http.server.automation import public_automation_run
from infrastructure.agent_model_config import validate_selected_record
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.automation_capabilities import check_capability_bindings
from infrastructure.automation_execution import (
    automation_task_revision,
    finish_legacy_run,
)
from infrastructure.system_configuration.runtime import get_config_snapshot
from infrastructure.rdb import automation_execution as store
from infrastructure.rdb.automation_agent_identity import bound_agent_deleted
from infrastructure.rdb.automation_messages import (
    bind_manual_automation_projection,
    create_run_message,
)
from infrastructure.rdb.conversation_admission_state import read_automation_conversation
from infrastructure.rdb.model_records import get_model_by_model_id


async def prepare_manual_admission(task_id: int, actor: ServicePrincipal) -> AutomationManualAdmission:
    task = await run_blocking(
        "manual-automation-task", store.get_task, task_id, actor.tenant_id, actor.user_id,
        lane="control-io", owner="runtime",
    )
    if task is None:
        raise AutomationNotFoundError("Automation task not found.")

    conversation_busy = inspection_failed = False
    try:
        active = await find_active(CompatibilityStop(conversation_id=task["conversation_id"]), actor)
        conversation_busy = active.run_id is not None
    except (HTTPException, ThreadCapacityExceeded, ThreadQueueTimedOut):
        inspection_failed = True

    with CancelScope(shield=True):
        task, run = await run_blocking(
            "manual-automation-admission", store.create_manual_run, task,
            conversation_busy=conversation_busy, inspection_failed=inspection_failed,
            lane="control-io", owner="runtime",
        )
    if run["status"] != "RUNNING":
        return AutomationManualAdmission(run=jsonable_encoder(public_automation_run(run)))

    default_timeout = float(
        get_config_snapshot().get("AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS")
    )
    timeout = max(1.0, float(task.get("timeout_seconds") or default_timeout))
    loop = asyncio.get_running_loop()
    expires_at = loop.time() + timeout
    deadline = asyncio.timeout_at(expires_at)
    try:
        async with deadline:
            if await _agent_was_deleted(task, actor):
                return await _finish_preparation(
                    run, task, "FAILED", "AUTOMATION_AGENT_DELETED", "The agent bound to this task has been deleted.",
                )
            source = await _prepare_source(task, run, actor)
            prepared = await run_blocking(
                "manual-automation-snapshot", compile_manual_automation_turn, task_id, run["run_id"], source, actor,
                lane="control-io", owner="runtime",
            )
            if prepared is None:
                current = await run_blocking(
                    "manual-automation-status", store.get_run, run["run_id"], actor.tenant_id, actor.user_id,
                    lane="control-io", owner="runtime",
                )
                return AutomationManualAdmission(run=jsonable_encoder(public_automation_run(current or run)))
            snapshot = prepared.snapshot
            if (snapshot.run_id, snapshot.conversation_id) != (run["runtime_run_id"], run["conversation_id"]):
                raise RuntimeServiceUnavailableError("Automation snapshot does not match the admitted run")
            snapshot = await prepare_snapshot_memory(snapshot, actor)
            current, bound = await run_blocking(
                "manual-automation-projection", bind_manual_automation_projection,
                task_id, run["run_id"], source, actor.user_id, actor.tenant_id,
                runtime_run_id=snapshot.run_id, assistant_message_index=prepared.assistant_message_index,
                workbench_version=snapshot.workbench_config_version,
                memory_agent_id=snapshot.resource.agent_id if snapshot.memory_enabled else None,
                lane="control-io", owner="runtime",
            )
            return AutomationManualAdmission(
                run=jsonable_encoder(public_automation_run(current)), snapshot=snapshot if bound else None,
                remaining_seconds=max(0.0, expires_at - loop.time()) if bound else 0.0,
            )
    except AutomationNotFoundError:
        return await _finish_preparation(
            run, task, "FAILED", "AUTOMATION_CONVERSATION_UNAVAILABLE",
            "The conversation bound to this task is unavailable.",
        )
    except RunModelControlsError as exc:
        if exc.code not in {"model_not_available", "model_unavailable", "model_type_invalid"}:
            return await _finish_preparation(run, task, "FAILED", "AUTOMATION_RUN_FAILED", str(exc))
        return await _finish_preparation(
            run, task, "FAILED", "AUTOMATION_MODEL_UNAVAILABLE",
            "No usable model is selected in the source conversation. Select a model and try again.",
        )
    except (AgentNotFoundError, AutomationCapabilityNotReadyError):
        if await _agent_was_deleted(task, actor):
            return await _finish_preparation(
                run, task, "FAILED", "AUTOMATION_AGENT_DELETED", "The agent bound to this task has been deleted.",
            )
        return await _finish_preparation(
            run, task, "FAILED", "AUTOMATION_CAPABILITY_UNAVAILABLE", "Required automation capability is unavailable.",
        )
    except TimeoutError:
        if not deadline.expired():
            raise
        return await _finish_preparation(
            run, task, "TIMEOUT", "AUTOMATION_RUN_TIMEOUT", f"Automation run exceeded {timeout} seconds.",
        )
    except WorkbenchError as exc:
        return await _finish_preparation(run, task, "FAILED", exc.code, f"Workbench execution setup failed: {exc.code}.")
    except (ValueError, AutomationCapabilityBindingInvalidError, ForbiddenError, SnapshotCompilationError, ValidationError):
        return await _finish_preparation(
            run, task, "FAILED", "AUTOMATION_RUN_FAILED", "Automation resources changed during preparation.",
        )
    except (asyncio.CancelledError, RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError,
            SQLAlchemyError, ThreadCapacityExceeded, ThreadQueueTimedOut):
        with CancelScope(shield=True):
            await _finish_preparation(
                run, task, "FAILED", "AUTOMATION_RUN_FAILED", "Automation resources could not be prepared.",
            )
        raise


async def _agent_was_deleted(task, actor):
    return await run_blocking(
        "automation-agent-deletion", bound_agent_deleted, task["agent_id"], actor.tenant_id,
        lane="control-io", owner="runtime",
    )


async def _prepare_source(task: dict, run: dict, actor: ServicePrincipal) -> AutomationPreparedSource:
    conversation = await run_blocking(
        "automation-conversation", read_automation_conversation, run["conversation_id"], actor.tenant_id, actor.user_id,
        lane="control-io", owner="runtime",
    )
    if conversation is None:
        raise AutomationNotFoundError("Automation conversation not found.")
    model_id = conversation.get("selected_model_id")
    if model_id is None:
        raise RunModelControlsError("model_not_available")
    model = await run_blocking(
        "automation-model", get_model_by_model_id, model_id, actor.tenant_id, lane="control-io", owner="runtime",
    )
    validate_selected_record(model)
    instruction = task["instruction"]
    resolution = await resolve_agent_capabilities(
        task["agent_id"], actor.tenant_id, actor.user_id, instruction, task.get("agent_version_no") or 0,
    )
    if not check_capability_bindings(resolution, task.get("capability_bindings") or [])["available"]:
        raise AutomationCapabilityNotReadyError("Required automation capability is unavailable.")
    revision = automation_task_revision(task)
    with CancelScope(shield=True):
        message_id = await run_blocking(
            "automation-source-message", create_run_message, run["run_id"], {
                "conversation_id": run["conversation_id"], "role": "user", "content": instruction.strip(),
            },
            actor.user_id, actor.tenant_id, expected_task_revision=revision, lane="control-io", owner="runtime",
        )
    return AutomationPreparedSource(model_id=model_id, message_id=message_id, task_revision=revision)


async def _finish_preparation(run, task, status, code, message) -> AutomationManualAdmission:
    final, _ = await run_blocking(
        "manual-automation-preparation-finished", finish_legacy_run, run, task, status,
        {"error_code": code, "error_message": message}, lane="control-io", owner="runtime",
    )
    return AutomationManualAdmission(run=jsonable_encoder(public_automation_run(final)))
