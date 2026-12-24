# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Create or recover a durable automation proposal using authorized service inputs."""

from datetime import timedelta

from sqlalchemy.exc import IntegrityError

from contracts.agent.automation import (
    AutomationIntentContext, AutomationPromptContext, AutomationProposalCreateRequest,
    AutomationProposalStatus, AutomationTaskContent,
)
from contracts.errors.exceptions import AutomationConversationAlreadyBoundError, AutomationScheduleInvalidError
from tools.automation.prompt_text import detect_instruction_language


def _proposal_response_from_row(proposal: dict) -> dict:
    proposed_task = proposal.get("proposed_task") or {}
    public_task = {
        key: value for key, value in proposed_task.items() if not key.startswith("_")
    }
    resolution = proposal.get("capability_resolution") or {}
    return {
        "proposal_id": proposal["proposal_id"],
        "conversation_id": proposal["conversation_id"],
        "expires_at": proposal["expires_at"].isoformat() if proposal.get("expires_at") else None,
        "confidence": 1.0,
        "executable": bool(resolution.get("executable", True)),
        "task": public_task,
        "capability_resolution": resolution,
        "intent_analysis_source": "existing",
        "task_content_source": "existing",
    }


async def _inline_io(_name, function, *args):
    return function(*args)


async def create_proposal(
    request: AutomationProposalCreateRequest, tenant_id: str, user_id: str, *, store, tasks,
    source_message_id: int | None, force_llm: bool, analyze, generate_content, resolve_capabilities,
    prepare_conversation, validate_schedule, clock, persist_exchange=None, read=_inline_io,
) -> dict:
    if source_message_id is not None:
        existing = await read(
            "automation-proposal-source", store.get_proposal_by_source_message,
            source_message_id,
            tenant_id,
            user_id,
        )
        if existing:
            return _proposal_response_from_row(existing)
    try:
        parsed = await analyze(AutomationIntentContext(
            tenant_id=tenant_id,
            user_id=user_id,
            message=request.message,
            timezone=request.timezone,
            model_id=request.model_id,
            force_llm=force_llm,
        ))
    except ValueError as exc:
        raise AutomationScheduleInvalidError(
            f"无法解析任务执行时间：{exc}",
            details={"reason": "SCHEDULE_PARSE_FAILED", "input": request.message, "timezone": request.timezone},
        ) from exc
    if not parsed.get("is_automation_intent"):
        return {
            "proposal_id": None,
            "conversation_id": request.conversation_id,
            "confidence": parsed.get("confidence", 0),
            "executable": False,
            "task": None,
            "capability_resolution": None,
            "intent_analysis_source": parsed.get("analysis_source", "rule"),
            "task_content_source": parsed.get("task_content_source"),
        }
    if parsed.get("schedule_error") or not parsed.get("schedule_trigger"):
        raise AutomationScheduleInvalidError(
            parsed.get("schedule_error") or "Unable to determine the automation schedule.",
            details={
                "reason": "SCHEDULE_PARSE_FAILED",
                "input": request.message,
                "timezone": request.timezone,
                "missing_fields": parsed.get("missing_fields") or [],
                "clarification_question": parsed.get("clarification_question"),
            },
        )
    validate_schedule(parsed["schedule_trigger"])

    if parsed.get("task_content_generated"):
        task_content = AutomationTaskContent(
            title=parsed["title"],
            instruction=parsed["instruction"],
        )
    else:
        task_content = await generate_content(AutomationPromptContext(
            tenant_id=tenant_id,
            instruction=parsed["instruction"],
            language=detect_instruction_language(parsed["instruction"]),
        ))

    conversation_id = await read("automation-proposal-conversation", prepare_conversation, request, task_content.title, user_id)
    if await read("automation-proposal-task", tasks.get_task_by_conversation, conversation_id, user_id):
        raise AutomationConversationAlreadyBoundError("Conversation already has an active automation task.")

    resolution = await resolve_capabilities(
        agent_id=request.agent_id,
        tenant_id=tenant_id,
        user_id=user_id,
        instruction=task_content.instruction,
        version_no=request.agent_version_no or 0,
    )
    agent_name = (
        resolution.agent_snapshot.get("display_name")
        or resolution.agent_snapshot.get("name")
        or f"Agent #{request.agent_id}"
    )
    proposed_task = {
        "title": task_content.title,
        "instruction": task_content.instruction,
        "original_instruction": parsed["instruction"],
        "agent_id": request.agent_id,
        "agent_name": agent_name,
        "agent_version_no": request.agent_version_no,
        "model_id": request.model_id,
        "tool_params": request.tool_params,
        "schedule_trigger": parsed["schedule_trigger"].model_dump(mode="json"),
    }
    proposal_values = {
        "tenant_id": tenant_id,
        "user_id": user_id,
        "conversation_id": conversation_id,
        "agent_id": request.agent_id,
        "source_message_id": source_message_id,
        "proposed_task": proposed_task,
        "capability_resolution": resolution.model_dump(mode="json"),
        "status": AutomationProposalStatus.PENDING.value,
        "expires_at": clock() + timedelta(hours=24),
    }
    try:
        proposal = await read("automation-proposal-insert", store.create_proposal, proposal_values, user_id)
    except IntegrityError:
        if source_message_id is not None:
            existing = await read(
                "automation-proposal-source", store.get_proposal_by_source_message,
                source_message_id,
                tenant_id,
                user_id,
            )
            if existing:
                return _proposal_response_from_row(existing)
        raise
    response = {
        "proposal_id": proposal["proposal_id"],
        "conversation_id": conversation_id,
        "expires_at": proposal_values["expires_at"].isoformat(),
        "confidence": parsed["confidence"],
        "executable": resolution.executable,
        "task": proposed_task,
        "capability_resolution": resolution.model_dump(mode="json"),
        "intent_analysis_source": parsed.get("analysis_source", "rule"),
        "task_content_source": parsed.get("task_content_source", "rule"),
    }
    if persist_exchange is not None:
        persist_exchange(request, response, proposed_task, tenant_id, user_id)
    return response
