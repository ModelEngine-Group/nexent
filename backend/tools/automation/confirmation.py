# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Validate and confirm automation proposals using service-local dependencies."""

from datetime import datetime, timezone

from pydantic import ValidationError

from contracts.agent.requests import WorkbenchSessionConfig
from contracts.agent.automation import (
    AutomationProposalConfirmRequest, AutomationProposalStatus, AutomationSource, AutomationTaskCreateRequest,
    AutomationTaskStatus, CapabilityResolution, ScheduleTrigger,
)
from contracts.errors.exceptions import AutomationCapabilityNotReadyError, AutomationNotFoundError
from infrastructure.rdb.workbench_mounts import WORKBENCH_EXECUTION_KEY, workbench_execution_config
from infrastructure.system_configuration.runtime import get_config_snapshot
from infrastructure.workbench_credentials import conversation_mount_scope, open_workbench_config, protect_workbench_config


def _as_utc(value: datetime | str) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def parse_trigger(raw: dict | ScheduleTrigger) -> ScheduleTrigger:
    return raw if isinstance(raw, ScheduleTrigger) else ScheduleTrigger.model_validate(raw)


async def _inline_io(_name, function, *args):
    return function(*args)


async def confirm_proposal(
    proposal_id: int, request: AutomationProposalConfirmRequest, tenant_id: str, user_id: str,
    *, store, tasks, enrich_task, update_card, resolve_capabilities, create_task, clock, read=_inline_io,
) -> dict:
    proposal = await read("automation-confirmation-proposal", store.get_proposal, proposal_id, tenant_id, user_id)
    if proposal and proposal["status"] == AutomationProposalStatus.ACCEPTED.value:
        confirmed_task_id = proposal.get("confirmed_task_id")
        if confirmed_task_id:
            existing_task = await read("automation-confirmation-task", tasks.get_task, confirmed_task_id, tenant_id, user_id)
            if existing_task is not None:
                task = await read("automation-confirmation-enrich", enrich_task, existing_task, tenant_id, user_id)
                await read("automation-confirmation-card", update_card, proposal, task, user_id)
                return task
    if proposal and proposal["status"] == AutomationProposalStatus.EXPIRED.value:
        raise AutomationNotFoundError.expired_proposal()
    if not proposal or proposal["status"] != AutomationProposalStatus.PENDING.value:
        raise AutomationNotFoundError("Automation proposal does not exist or is not pending.")
    expires_at = proposal.get("expires_at")
    if expires_at and _as_utc(expires_at) <= clock():
        await read(
            "automation-proposal-expire", store.update_proposal_status,
            proposal_id,
            tenant_id,
            user_id,
            AutomationProposalStatus.EXPIRED.value,
        )
        raise AutomationNotFoundError.expired_proposal()

    proposed_task = proposal["proposed_task"]
    trigger = parse_trigger(proposed_task["schedule_trigger"])
    trigger.ensure_future_once(clock())
    instruction = request.instruction or proposed_task["instruction"]
    resolution = await resolve_capabilities(
        agent_id=proposal["agent_id"],
        tenant_id=tenant_id,
        user_id=user_id,
        instruction=instruction,
        version_no=proposed_task.get("agent_version_no") or 0,
    )
    if not resolution.executable:
        raise AutomationCapabilityNotReadyError(
            "Required automation capabilities are not ready.",
            details=resolution.model_dump(mode="json"),
        )

    create_request = AutomationTaskCreateRequest(
        title=proposed_task["title"],
        agent_id=proposal["agent_id"],
        instruction=instruction,
        original_instruction=proposed_task.get("original_instruction") or instruction,
        schedule_trigger=trigger,
        conversation_id=proposal["conversation_id"],
        agent_version_no=proposed_task.get("agent_version_no"),
        model_id=proposed_task.get("model_id"),
        tool_params=proposed_task.get("tool_params"),
        capability_bindings=resolution.matched_capabilities,
    )
    task = await create_task(create_request, tenant_id, user_id, confirming_proposal=proposal)
    await read("automation-confirmation-card", update_card, proposal, task, user_id)
    return task


def build_task_record(
    request: AutomationTaskCreateRequest, tenant_id: str, user_id: str, conversation: dict,
    resolution: CapabilityResolution, bindings: list[dict], next_fire_at: datetime | None,
) -> dict:
    trigger = request.schedule_trigger
    default_timeout = int(
        get_config_snapshot().get("AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS")
    )
    runtime_snapshot = {
        **resolution.agent_snapshot,
        "display_name": (
            resolution.agent_snapshot.get("display_name")
            or resolution.agent_snapshot.get("name")
            or f"Agent #{request.agent_id}"
        ),
        "model_id": request.model_id,
        "tool_params": request.tool_params,
        "original_instruction": request.original_instruction or request.instruction,
    }
    workbench = workbench_execution_config(
        None, conversation.get("workbench_config"), conversation.get("workbench_config_version"),
    )
    if workbench is not None:
        scope = conversation_mount_scope(user_id, request.conversation_id)
        try:
            config = WorkbenchSessionConfig.model_validate(open_workbench_config(workbench["config"], scope))
            protected = protect_workbench_config(config.model_dump(mode="json"), scope, previous=workbench["config"])
        except (ValidationError, ValueError) as exc:
            raise AutomationCapabilityNotReadyError(
                "The configuration saved for this Workbench conversation is invalid.",
            ) from exc
        runtime_snapshot[WORKBENCH_EXECUTION_KEY] = {
            **workbench, "config": protected,
        }
    task_data = {
        "tenant_id": tenant_id,
        "user_id": user_id,
        "conversation_id": request.conversation_id,
        "agent_id": request.agent_id,
        "agent_version_no": request.agent_version_no,
        "title": request.title,
        "instruction": request.instruction,
        "status": AutomationTaskStatus.ACTIVE.value,
        "source": AutomationSource.CHAT_INTENT.value,
        "schedule_mode": trigger.mode.value,
        "schedule_rule_type": trigger.rule_type.value,
        "schedule_expr": trigger.cron_expr or str(trigger.interval_seconds or trigger.start_at),
        "schedule_config": trigger.model_dump(mode="json"),
        "capability_requirements": resolution.model_dump(mode="json"),
        "capability_bindings": bindings,
        "runtime_snapshot": runtime_snapshot,
        "timezone": trigger.timezone,
        "next_fire_at": next_fire_at,
        "fire_count": 0,
        "consecutive_failures": 0,
        "timeout_seconds": request.timeout_seconds or default_timeout,
        "overlap_policy": "SKIP",
        "misfire_policy": "SKIP" if trigger.mode.value == "RECURRING" else "RUN_ONCE",
    }
    return task_data


def confirmed_card_payload(proposal: dict, task: dict) -> dict:
    proposed_task = proposal["proposed_task"]
    public_task = {key: value for key, value in proposed_task.items() if not key.startswith("_")}
    public_task["agent_name"] = (
        task.get("agent_name") or proposed_task.get("agent_name") or f"Agent #{proposal['agent_id']}"
    )
    return {
        "proposal_id": proposal["proposal_id"],
        "executable": True,
        "task": public_task,
        "capability_resolution": proposal["capability_resolution"],
        "confirmed_task_id": task["task_id"],
    }
