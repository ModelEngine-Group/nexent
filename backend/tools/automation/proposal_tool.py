# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Translate a trusted automation turn into a proposal and its tool response."""

import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional

from contracts.agent.automation import AutomationProposalCreateRequest
from contracts.errors.exceptions import AgentAutomationError, AutomationConversationAlreadyBoundError, AutomationScheduleInvalidError
from tools.automation.prompt_text import PROPOSAL_CONFIRMATION_QUESTIONS, detect_instruction_language, schedule_error_message
from nexent.core.agents.prompt.user_context import CURRENT_TIME_MARKER

logger = logging.getLogger("agent_automation.tool_adapter")
DEFAULT_AUTOMATION_TIMEZONE = "Asia/Shanghai"


@dataclass(frozen=True)
class AutomationToolRuntimeContext:
    tenant_id: str
    user_id: str
    conversation_id: int
    agent_id: int
    user_message: str
    source_message_id: Optional[int] = None
    agent_version_no: Optional[int] = None
    model_id: Optional[int] = None
    tool_params: Optional[Dict[str, Any]] = None
    timezone: str = DEFAULT_AUTOMATION_TIMEZONE
    has_attachments: bool = False
    confirm_from_chat: bool = False
    confirmation_proposal_id: int | None = None
    confirmation_action: str | None = None
    confirmation_before_index: int | None = None


def read_proposal_context(turn, read_source) -> AutomationToolRuntimeContext | None:
    source = read_source(turn)
    if source is None:
        return None
    source = dict(source)
    if source.get("confirm_from_chat"):
        source["confirmation_before_index"] = turn.message_index - 1
    return AutomationToolRuntimeContext(
        tenant_id=turn.tenant_id, user_id=turn.user_id,
        conversation_id=turn.reference.conversation_id, **source,
    )


async def propose_from_tool(context: AutomationToolRuntimeContext, create_proposal) -> dict:
    # The model argument is intentionally not forwarded to extraction. The
    # persisted current user message is the authoritative business input.
    user_message = CURRENT_TIME_MARKER.sub("", str(context.user_message or ""), count=1)
    language = detect_instruction_language(user_message)
    if context.source_message_id is None:
        message = (
            "本轮消息尚未完成持久化，无法安全创建定时任务提案。请稍后重试。"
            if language == "zh"
            else "This message is not persisted yet, so a scheduled-task proposal "
            "cannot be created safely. Try again later."
        )
        return {
            "status": "error",
            "error_code": "AUTOMATION_SOURCE_MESSAGE_UNAVAILABLE",
            "user_message": message,
        }
    if context.has_attachments:
        message = (
            "当前版本不能把本轮临时附件作为定时任务的长期输入。"
            "请改为描述稳定的数据来源后再创建。"
            if language == "zh"
            else "This version cannot use a temporary attachment as recurring task input. "
            "Describe a stable data source and try again."
        )
        return {
            "status": "needs_clarification",
            "missing_fields": ["data_source"],
            "user_message": message,
        }

    request = AutomationProposalCreateRequest(
        conversation_id=context.conversation_id,
        agent_id=context.agent_id,
        message=user_message,
        timezone=context.timezone or DEFAULT_AUTOMATION_TIMEZONE,
        agent_version_no=context.agent_version_no,
        model_id=context.model_id,
        tool_params=context.tool_params,
    )
    try:
        proposal = await create_proposal(
            request,
            context.tenant_id,
            context.user_id,
            persist_conversation_exchange=False,
            source_message_id=context.source_message_id,
            force_llm=True,
        )
    except AutomationScheduleInvalidError as exc:
        question = exc.details.get("clarification_question") or schedule_error_message(
            exc.details, language == "zh", confirming=False,
        )
        return {
            "status": "needs_clarification",
            "missing_fields": exc.details.get("missing_fields") or [],
            "user_message": question,
        }
    except AutomationConversationAlreadyBoundError:
        message = (
            "当前会话已经绑定了一个有效的定时任务。"
            "如需创建另一个任务，请新建会话并重新描述。"
            if language == "zh"
            else "This conversation already has an active scheduled task. "
            "Start a new conversation to create another one."
        )
        return {"status": "conflict", "user_message": message}
    except AgentAutomationError as exc:
        logger.warning(
            "AgentLoop automation proposal failed: code=%s details=%s",
            exc.error_code,
            exc.details,
        )
        return {
            "status": "error",
            "error_code": exc.error_code,
            "user_message": exc.message,
        }

    if proposal.get("proposal_id") is None:
        message = (
            "这条消息没有包含需要未来或周期执行的任务。"
            "请补充明确的执行时间或周期。"
            if language == "zh"
            else "This message does not describe a future or recurring task. "
            "Add a specific execution time or recurrence."
        )
        return {"status": "not_automation", "user_message": message}

    message = (
        "定时任务提案已生成，请核对任务内容和执行时间后确认创建。"
        if language == "zh"
        else "The scheduled-task proposal is ready. Review its task and schedule, then confirm it."
    )
    if proposal.get("executable"):
        message = PROPOSAL_CONFIRMATION_QUESTIONS[language]
    return {
        "status": "proposal_ready",
        "proposal": proposal,
        "user_message": message,
    }
