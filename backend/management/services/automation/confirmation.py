# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Confirm owned automation proposals in response to an adjacent invitation."""

from infrastructure.rdb import automation_proposal_store
import asyncio
import json
import logging

from agentos.protocol import ChatOptions
from infrastructure.automation_chat_confirmation import (
    ChatConfirmation, confirm_from_chat as confirm_chat_reply,
    route_chat_confirmation as resolve_chat_reply,
)
from management.services.model.runtime_api import invoke_chat_prompt
from infrastructure.rdb.conversation_admission_state import previous_automation_invitation
from management.services.automation.intent.service import resolve_automation_model_id
from infrastructure.automation_prompt_text import detect_instruction_language
from management.services.automation.service import agent_automation_facade
from infrastructure.model_text import remove_think_blocks
from nexent.core.agents.prompt.auxiliary import compose_auxiliary_prompt
from nexent.core.concurrency import run_blocking

logger = logging.getLogger(__name__)


async def _scoped_proposals(conversation_id, tenant_id, user_id):
    return await run_blocking(
        "automation-confirmation-proposals", automation_proposal_store.list_confirmation_proposals,
        conversation_id, tenant_id, user_id, lane="control-io", owner="management",
    )


async def _previous_invitation(conversation_id, tenant_id, user_id, before_index):
    if before_index is None or before_index <= 0:
        return None
    return await run_blocking(
        "automation-previous-invitation", previous_automation_invitation,
        conversation_id, tenant_id, user_id, before_index, lane="control-io", owner="management",
    )


async def _classify_reply(query, tenant_id, user_id, model_id):
    try:
        model_id = await run_blocking(
            "automation-confirmation-model", resolve_automation_model_id, model_id, tenant_id,
            lane="control-io", owner="management",
        )
        if model_id is None:
            return None
        prompt = compose_auxiliary_prompt(
            detect_instruction_language(query), "automation_confirmation",
            {"reply": json.dumps(query, ensure_ascii=False)},
        )
        response = await asyncio.wait_for(invoke_chat_prompt(
            model_id=model_id, system_prompt=prompt.system, user_prompt=prompt.user,
            user_id=user_id, tenant_id=tenant_id, options=ChatOptions(temperature=0, max_output_tokens=64),
        ), timeout=8)
    except Exception as exc:
        logger.warning("Unable to classify an automation confirmation reply (%s)", type(exc).__name__)
        return None
    return remove_think_blocks(response).strip()


async def route_chat_confirmation(
    query: str, conversation_id: int, tenant_id: str, user_id: str, before_index: int, model_id: int | None,
) -> ChatConfirmation | None:
    return await resolve_chat_reply(
        query, conversation_id, tenant_id, user_id, before_index, model_id,
        previous_invitation=_previous_invitation, classify_reply=_classify_reply,
    )


async def confirm_from_chat(context) -> dict:
    return await confirm_chat_reply(
        context, scoped_proposals=_scoped_proposals, previous_invitation=_previous_invitation,
        confirm_proposal=agent_automation_facade.confirm_proposal,
    )
