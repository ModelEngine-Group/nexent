# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Replay a signed Runtime journal into Management-owned assistant history."""

import asyncio
import logging
from dataclasses import dataclass

from contracts.agentos import (
    AgentRunReference,
)
from contracts.conversation import MessageSource
from contracts.errors.exceptions import (
    RuntimeServiceTimeoutError,
    RuntimeServiceUnavailableError,
    RuntimeUpstreamError,
)
from infrastructure.agent_output.prepared_projection import read_assistant_projection
from management.db.conversation.repository import persist_prepared_assistant_projection

from nexent.core.concurrency import run_blocking


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProjectedRun:
    assistant_message_id: int
    status: str
    chunks: int


async def acknowledge_projection(client, reference, user_id, tenant_id):
    """Release extended replay retention after the projection receipt is committed."""
    try:
        async with asyncio.timeout(2):
            await client.acknowledge_projection(reference, user_id, tenant_id)
    except (TimeoutError, RuntimeServiceTimeoutError, RuntimeServiceUnavailableError, RuntimeUpstreamError) as exc:
        logger.warning("Deferred projection journal cleanup run_id=%s error=%s", reference.run_id, type(exc).__name__)


async def resume_assistant_projection(
    resume, reference: AgentRunReference, user_id: str, tenant_id: str, *,
    message_index: int, message_source: MessageSource, assistant_message_id: int | None = None,
    memory_agent_id: int | None = None,
    memory_source_message_id: int | None = None,
) -> ProjectedRun:
    """Commit only a complete projection and let duplicate replays reuse its receipt."""
    output = await read_assistant_projection(resume, reference, user_id, tenant_id)
    projection = output.projection
    target = {"assistant_message_id": assistant_message_id} if assistant_message_id is not None else {}
    if memory_agent_id is not None:
        target["memory_agent_id"] = memory_agent_id
    if memory_source_message_id is not None:
        target["memory_source_message_id"] = memory_source_message_id
    message_id = await run_blocking(
        "persist-prepared-assistant-projection", persist_prepared_assistant_projection,
        lane="control-io", owner="management", projection_run_id=reference.run_id,
        conversation_id=reference.conversation_id, message_index=message_index, message_source=message_source,
        user_id=user_id, tenant_id=tenant_id, message_content=output.answer, terminal_status=output.status,
        message_units=projection.units, search_records=projection.search_records, image_urls=projection.image_urls,
        skill_files=output.skill_files,
        automation_proposals=projection.automation_proposals, history_checkpoints=output.checkpoints, **target,
    )
    return ProjectedRun(message_id, output.status, output.chunks)
