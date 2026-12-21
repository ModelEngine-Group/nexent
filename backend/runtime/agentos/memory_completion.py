# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Deliver recoverable Memory work from committed conversation projections."""

import asyncio
import hashlib
import logging

from dataclasses import dataclass
from datetime import datetime

from contracts.agentos import AgentMemoryStore, AgentMemoryStored, ChatInvocation, ChatMessage, ChatOptions
from contracts.constants.environment import MEMORY_WRITE_TIMEOUT_SECONDS
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.memory.extraction import FaMemoryExtractor
from infrastructure.memory.telemetry import memory_facts, memory_payload, memory_sample, memory_span, memory_text
from infrastructure.memory_io import memory_write_deadline, remaining_time
from infrastructure.rdb import conversation_memory_completion as queue
from infrastructure.rdb.conversation_memory_completion import get_units_by_message
from infrastructure.rdb.memory_store import automatic_memory_allowed, read_memory_model_id
from nexent.core.concurrency import run_blocking
from nexent.memory.length import AGENT_MEMORY_MAX_CHARS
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


def build_memory_service_for_fa_extraction(
    *, agent_version_no: int, source_turn_time: str | None = None, source_turn_id: str | None = None,
) -> MemoryService:
    original_turn = datetime.fromisoformat(source_turn_time) if source_turn_time else None

    async def store(payload):
        actor = ServicePrincipal(payload["user_id"], payload["tenant_id"])
        key = payload["idempotency_key"]
        # Equal text in a different dated turn can refer to a different event.
        if original_turn is not None and source_turn_id is not None:
            key = hashlib.sha256(f"fa-turn:{source_turn_id}:{key}".encode()).hexdigest()
        request = AgentMemoryStore(
            agent_id=int(payload["agent_id"]), agent_version_no=agent_version_no,
            conversation_id=int(payload["conversation_id"]), content=payload["content"],
            idempotency_key=key, embedding=payload.get("embedding"),
            source_turn_time=original_turn,
        )
        deadline = memory_write_deadline()
        receipt = await get_memory_store_service().store(request, actor, deadline=deadline)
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


async def _extract_answer(job, source, span, deadline: float):
    items = job.selected_items
    memory_facts(span, source_message_id=source.message_id, conversation_id=source.conversation_id,
                 turn_time=source.turn_time, reused_selection=items is not None)
    extractor = FaMemoryExtractor(
        tenant_id=source.tenant_id, user_id=source.user_id, agent_id=str(job.agent_id),
        conversation_id=str(source.conversation_id), memory_service=build_memory_service_for_fa_extraction(
            agent_version_no=source.agent_version_no, source_turn_time=source.turn_time,
            source_turn_id=f"message:{job.source_message_id}" if job.source_message_id is not None else f"run:{job.run_id}",
        ),
    )
    async def select_model():
        model_id = await _io(
            "memory-completion-model", read_memory_model_id, source.tenant_id, "llm",
        )
        if model_id:
            extractor.model_client = RuntimeMemoryExtractionModel(int(model_id), source.user_id, source.tenant_id)
        return model_id

    if items is None:
        model_id = await select_model()
        if not model_id:
            memory_facts(span, outcome="no_extraction_model")
            return
        with memory_span("memory.extraction.select", **{"memory.model_id": int(model_id)}) as selection_span:
            memory_payload(selection_span, input_value={"turn_time": source.turn_time,
                           "user_query": memory_text(source.query), "final_answer": memory_text(source.answer)})
            items = list(dict.fromkeys(await extractor.select_items(
                source.answer, source.query, turn_time=source.turn_time, shorten=False,
            )))
            selected = [item for item in items if len(item) <= AGENT_MEMORY_MAX_CHARS]
            memory_facts(selection_span, selected_count=len(selected), oversized_count=len(items) - len(selected))
            memory_payload(selection_span, output_value={"items": memory_sample(selected, memory_text)})
        if not await _io("memory-completion-checkpoint", queue.checkpoint, job, items):
            memory_facts(span, outcome="lease_lost")
            return
    memory_facts(span, selected_count=len(items))
    accepted = [item for item in items if len(item) <= AGENT_MEMORY_MAX_CHARS]
    for item in accepted:
        await extractor.store_item(item)
    oversized = [item for item in items if len(item) > AGENT_MEMORY_MAX_CHARS]
    repaired = []
    if oversized and (extractor.model_client is not None or await select_model()):
        # Leave time to checkpoint the repaired items and attempt their writes.
        cutoff = deadline - 2 * MEMORY_WRITE_TIMEOUT_SECONDS
        repaired = list(dict.fromkeys(await extractor.shorten_items(oversized, deadline=cutoff)))
        repaired = [item for item in repaired if item not in accepted]
        if not await _io("memory-completion-checkpoint", queue.checkpoint, job, accepted + repaired):
            memory_facts(span, outcome="lease_lost")
            return
        for item in repaired:
            await extractor.store_item(item)
    memory_facts(span, outcome="stored" if accepted or repaired else "no_memory",
                 oversized_checkpoint_count=len(oversized), repaired_count=len(repaired))


async def process_memory_job(job):
    with memory_span(f"memory.completion.{job.job_type}", **{
        "nexent.agent_run_id": job.run_id, "memory.agent_id": job.agent_id, "memory.attempt": job.attempts,
    }) as span:
        retry = False
        try:
            deadline = asyncio.get_running_loop().time() + 240
            async with asyncio.timeout_at(deadline):
                source = await _io("memory-completion-source", queue.read_source, job)
                if source is not None and await _io(
                    "memory-completion-switch", automatic_memory_allowed,
                    source.tenant_id, source.user_id, job.agent_id, source.agent_version_no,
                ):
                    if job.job_type == queue.TURN_COMPLETED:
                        async with asyncio.timeout(MEMORY_WRITE_TIMEOUT_SECONDS):
                            await _ingest_turn(job, source)
                        memory_facts(span, outcome="ingested")
                    else:
                        await _extract_answer(job, source, span, deadline)
                else:
                    memory_facts(span, outcome="source_unavailable" if source is None else "disabled")
        except Exception as exc:
            retry = True
            memory_facts(span, outcome="retry", error_type=type(exc).__name__)
            logger.warning("Memory completion failed run_id=%s type=%s attempt=%s error=%s",
                           job.run_id, job.job_type, job.attempts, type(exc).__name__)
        settled = await _io("memory-completion-settle", queue.settle, job, retry=retry)
        memory_facts(span, settled=bool(settled), retry=retry)
        memory_payload(span, input_value={"run_id": job.run_id, "job_type": job.job_type, "attempt": job.attempts},
                       output_value={"settled": bool(settled), "retry": retry})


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
