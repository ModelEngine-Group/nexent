# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Deliver recoverable Memory work from committed conversation projections."""

import asyncio
import logging

from dataclasses import dataclass

from contracts.agentos import AgentMemoryStore, AgentMemoryStored, ChatInvocation, ChatMessage, ChatOptions
from contracts.constants.environment import MEMORY_WRITE_TIMEOUT_SECONDS
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.memory.extraction import FaMemoryExtractor
from infrastructure.memory_io import memory_write_deadline, remaining_time
from infrastructure.rdb import conversation_memory_completion as queue
from infrastructure.rdb.conversation_memory_completion import get_units_by_message
from infrastructure.rdb.memory_store import automatic_memory_allowed, read_memory_model_id
from nexent.core.concurrency import run_blocking
from nexent.memory.models import MemoryIngestUnit
from nexent.memory.service import MemoryService
from runtime.agentos.memory import get_memory_store_service
from runtime.agentos.memory_delivery import ingestion_service, notify_memory_stored

logger = logging.getLogger(__name__)


async def _io(name, fn, *args, **kwargs):
    return await run_blocking(name, fn, *args, lane="control-io", owner="runtime.memory", **kwargs)


@dataclass(frozen=True)
class RuntimeMemoryExtractionModel:
    model_id: int
    user_id: str
    tenant_id: str

    async def chat(self, messages: list[dict]) -> str:
        response = await get_memory_store_service().model_service.invoke(
            ChatInvocation(
                model_id=self.model_id, input=[ChatMessage.model_validate(message) for message in messages],
                options=ChatOptions(temperature=0.1, top_p=0.9),
            ),
            ServicePrincipal(self.user_id, self.tenant_id),
        )
        content = response.output.get("content") if isinstance(response.output, dict) else None
        return content if isinstance(content, str) else ""


def build_memory_service_for_fa_extraction(*, agent_version_no: int) -> MemoryService:
    async def store(payload):
        actor = ServicePrincipal(payload["user_id"], payload["tenant_id"])
        request = AgentMemoryStore(
            agent_id=int(payload["agent_id"]), agent_version_no=agent_version_no,
            conversation_id=int(payload["conversation_id"]), content=payload["content"],
            idempotency_key=payload["idempotency_key"], embedding=payload.get("embedding"),
        )
        deadline = memory_write_deadline()
        receipt = await get_memory_store_service().store(request, actor, deadline=deadline)
        if receipt.memory_id is None:
            return receipt.model_dump()
        try:
            async with asyncio.timeout(max(0.001, remaining_time(deadline) - 0.01)):
                await notify_memory_stored(AgentMemoryStored(
                    memory_id=receipt.memory_id, agent_id=request.agent_id,
                    agent_version_no=request.agent_version_no, conversation_id=request.conversation_id,
                ), actor)
        except TimeoutError:
            logger.warning("External Memory delivery exceeded write budget memory_id=%s", receipt.memory_id)
        return receipt.model_dump()

    return MemoryService(backend_store=store)


async def _ingest_turn(job, source):
    units = await _io("memory-completion-units", get_units_by_message, source.message_id)
    events = [
        MemoryIngestUnit(
            event_id=str(unit["unit_id"]), event_type=queue.TURN_COMPLETED, unit_type=unit["unit_type"],
            unit_content=unit["unit_content"], unit_index=unit["unit_index"],
        )
        for unit in units if unit["unit_type"] != queue.FINAL_ANSWER
    ]
    if not events:
        return
    results = await ingestion_service().send_ingest_all_enabled(
        tenant_id=source.tenant_id, user_id=source.user_id, agent_id=str(job.agent_id),
        conversation_id=str(source.conversation_id), event_type=queue.TURN_COMPLETED,
        event_id=str(source.message_id), units=events,
    )
    if any(result.status == "error" for result in results):
        raise RuntimeError("An external Memory provider failed to ingest the completed turn")


async def _extract_answer(job, source):
    items = job.selected_items
    extractor = FaMemoryExtractor(
        tenant_id=source.tenant_id, user_id=source.user_id, agent_id=str(job.agent_id),
        conversation_id=str(source.conversation_id), memory_service=build_memory_service_for_fa_extraction(
            agent_version_no=source.agent_version_no,
        ),
    )
    if items is None:
        model_id = await _io(
            "memory-completion-model", read_memory_model_id, source.tenant_id, "llm",
        )
        if not model_id:
            return
        extractor.model_client = RuntimeMemoryExtractionModel(int(model_id), source.user_id, source.tenant_id)
        items = list(dict.fromkeys(await extractor.select_items(source.answer, source.query)))
        if not await _io("memory-completion-checkpoint", queue.checkpoint, job, items):
            return
    for item in items:
        await extractor.store_item(item)


async def process_memory_job(job):
    retry = False
    try:
        async with asyncio.timeout(240):
            source = await _io("memory-completion-source", queue.read_source, job)
            if source is not None and await _io(
                "memory-completion-switch", automatic_memory_allowed,
                source.tenant_id, source.user_id, job.agent_id, source.agent_version_no,
            ):
                if job.job_type == queue.TURN_COMPLETED:
                    async with asyncio.timeout(MEMORY_WRITE_TIMEOUT_SECONDS):
                        await _ingest_turn(job, source)
                else:
                    await _extract_answer(job, source)
    except Exception as exc:
        retry = True
        logger.warning("Memory completion failed run_id=%s type=%s attempt=%s error=%s",
                       job.run_id, job.job_type, job.attempts, type(exc).__name__)
    await _io("memory-completion-settle", queue.settle, job, retry=retry)


async def recover_memory_jobs():
    while True:
        try:
            job = await _io("memory-completion-claim", queue.claim)
            if job is not None:
                await process_memory_job(job)
                continue
        except Exception as exc:
            logger.warning("Unable to recover Memory completion jobs error=%s", type(exc).__name__)
        await asyncio.sleep(3)
