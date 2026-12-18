# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Model-backed automation decisions using Runtime's tenant-scoped model service."""

import asyncio
import json
import logging

from agentos.protocol import ChatOptions
from contracts.agent.automation import AutomationIntentContext, AutomationPromptContext, AutomationTaskContent
from infrastructure.automation_intent import LLMAutomationIntentStrategy, RuleBasedAutomationIntentStrategy
from infrastructure.automation_prompt_text import _fallback_title, _normalize_task_content, detect_instruction_language
from infrastructure.model_text import remove_think_blocks
from infrastructure.rdb.model_bindings import get_bound_model
from infrastructure.rdb.execution_models import get_model_by_model_id
from nexent.core.agents.prompt.auxiliary import compose_auxiliary_prompt
from nexent.core.concurrency import run_blocking
from runtime.model.chat import invoke_chat_prompt

logger = logging.getLogger(__name__)


def resolve_model_id(model_id: int | None, tenant_id: str) -> int | None:
    if model_id is not None:
        record = get_model_by_model_id(model_id, tenant_id)
        if _is_chat_model(record, tenant_id):
            return model_id
    record = get_bound_model(tenant_id, "llm")
    return record["model_id"] if _is_chat_model(record, tenant_id) else None


def _is_chat_model(record: dict | None, tenant_id: str) -> bool:
    return bool(record and record.get("tenant_id") == tenant_id
                and record.get("delete_flag") == "N" and record.get("model_type") == "llm")


async def _resolve_model(model_id: int | None, tenant_id: str) -> int | None:
    return await run_blocking(
        "automation-model", resolve_model_id, model_id, tenant_id, lane="control-io", owner="runtime",
    )


async def analyze_intent(context: AutomationIntentContext) -> dict:
    fallback = RuleBasedAutomationIntentStrategy()
    try:
        model_id = await _resolve_model(context.model_id, context.tenant_id)
    except Exception as exc:
        logger.warning("Unable to resolve an automation intent model (%s)", type(exc).__name__)
        model_id = None
    if model_id is None:
        return await fallback.analyze(context)
    strategy = LLMAutomationIntentStrategy(model_id, fallback, invoke_chat_prompt=invoke_chat_prompt)
    return await strategy.analyze(context)


async def generate_task_content(context: AutomationPromptContext, *, user_id: str) -> AutomationTaskContent:
    instruction = context.instruction.strip()
    fallback = AutomationTaskContent(title=_fallback_title(instruction), instruction=instruction)
    try:
        model_id = await _resolve_model(None, context.tenant_id)
        if model_id is None:
            return fallback
        prompt = compose_auxiliary_prompt(context.language, "automation_task_content", {"instruction": instruction})
        response = await invoke_chat_prompt(
            model_id=model_id, system_prompt=prompt.system, user_prompt=prompt.user.strip(),
            user_id=user_id, tenant_id=context.tenant_id, options=ChatOptions(temperature=0.2, top_p=0.9),
        )
        return _normalize_task_content(response, fallback, context.instruction)
    except Exception as exc:
        logger.warning("Unable to generate automation task content (%s)", type(exc).__name__)
        return fallback


async def classify_reply(query: str, tenant_id: str, user_id: str, model_id: int | None) -> str | None:
    try:
        model_id = await _resolve_model(model_id, tenant_id)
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
        return remove_think_blocks(response).strip()
    except Exception as exc:
        logger.warning("Unable to classify an automation confirmation reply (%s)", type(exc).__name__)
        return None
