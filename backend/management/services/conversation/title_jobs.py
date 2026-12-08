# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Generate persistent first-message titles using the existing Runtime model call."""

import asyncio
import logging

from sqlalchemy.exc import SQLAlchemyError

from infrastructure.rdb.conversation_title_jobs import (
    TITLE_DEFAULTS,
    TITLE_MAX_ATTEMPTS,
    claim_conversation_titles,
    settle_conversation_title,
)
from management.services.conversation.service import call_llm_for_title
from nexent.core.concurrency import run_blocking


logger = logging.getLogger(__name__)


async def _generate_title(job):
    title = ""
    if job.attempt <= TITLE_MAX_ATTEMPTS:
        try:
            async with asyncio.timeout(40):
                title = await call_llm_for_title(job.question, job.tenant_id, job.language, user_id=job.user_id)
        except Exception as exc:
            logger.warning("Conversation title failed conversation_id=%s attempt=%s error=%s",
                           job.conversation_id, job.attempt, type(exc).__name__)
    title = title.replace("\x00", "").strip()
    if not title or title in TITLE_DEFAULTS:
        if job.attempt < TITLE_MAX_ATTEMPTS:
            await run_blocking("retry-conversation-title", settle_conversation_title, job, retry=True,
                               lane="control-io", owner=__name__)
            return
        title = " ".join(job.question.split())[:40]
    await run_blocking("settle-conversation-title", settle_conversation_title, job, title=title,
                       lane="control-io", owner=__name__)


async def generate_pending_conversation_titles():
    while True:
        try:
            jobs = await run_blocking("claim-conversation-titles", claim_conversation_titles, 4,
                                      lane="control-io", owner=__name__)
            await asyncio.gather(*(_generate_title(job) for job in jobs))
        except (RuntimeError, SQLAlchemyError) as exc:
            logger.warning("Conversation title queue unavailable error=%s", type(exc).__name__)
        await asyncio.sleep(1)
