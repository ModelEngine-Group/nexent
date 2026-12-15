# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Name a new conversation from its first user message."""

import asyncio
import logging

from contracts.agentos import ChatOptions
from contracts.constants.constants import DEFAULT_EN_TITLE, DEFAULT_ZH_TITLE
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.model_text import remove_think_blocks
from infrastructure.rdb.conversation_state import save_first_conversation_title
from infrastructure.rdb.model_bindings import get_bound_model
from nexent.core.agents.prompt.auxiliary import compose_auxiliary_prompt
from nexent.core.concurrency import run_blocking
from runtime.model.chat import invoke_chat_prompt


logger = logging.getLogger(__name__)


async def generate_first_title(conversation_id: int, question: str, language: str, actor: ServicePrincipal) -> None:
    title = ""
    try:
        async with asyncio.timeout(40):
            model = await run_blocking(
                "first-title-model", get_bound_model, actor.tenant_id, "llm", lane="control-io", owner="runtime",
            )
            if model:
                prompt = compose_auxiliary_prompt(language, "chat_title", {"question": question})
                content = await invoke_chat_prompt(
                    model_id=model["model_id"], system_prompt=prompt.system, user_prompt=prompt.user,
                    user_id=actor.user_id, tenant_id=actor.tenant_id,
                    options=ChatOptions(temperature=0.7, top_p=0.95),
                )
                title = remove_think_blocks(content).replace("\x00", "").strip()
    except Exception as exc:
        logger.warning("Title generation failed conversation_id=%s error=%s", conversation_id, type(exc).__name__)

    if not title or title in (DEFAULT_ZH_TITLE, DEFAULT_EN_TITLE):
        title = " ".join(question.replace("\x00", "").split())[:40]
    if title:
        try:
            await run_blocking(
                "first-title-save", save_first_conversation_title, conversation_id, title,
                actor.user_id, actor.tenant_id, lane="control-io", owner="runtime",
            )
        except Exception as exc:
            logger.warning("Title save failed conversation_id=%s error=%s", conversation_id, type(exc).__name__)
