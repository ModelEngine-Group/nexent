# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Store Agent Memory inside Runtime through the signed AgentOS boundary."""

import asyncio
import logging
import math
from functools import cache, partial

from agentos.protocol import (
    BODY_KEY,
    PRINCIPAL_KEY,
    AgentMemoryReceipt,
    AgentMemoryStore,
    EmbeddingInvocation,
    MemoryOperation,
)
from contracts.constants import environment
from fastapi import APIRouter, Request
from nexent.core.concurrency import run_blocking
from nexent.memory.embedding_model import EmbeddingModelInfo
from nexent.memory.length import AgentMemoryLengthError, validate_agent_memory_length
from pydantic import ValidationError
from runtime.model.inference import ModelService
from starlette.responses import JSONResponse

from contracts.model.selection import model_record_revision
from agentos.identity import ServicePrincipal
from plugins.memory.telemetry import memory_facts, memory_payload, memory_span, memory_text
from plugins.memory.io import (
    memory_write_deadline,
    remaining_time,
    run_memory_io,
)
from nexent.core.model_service.adapters.factory import get_adapter_from_config
from infrastructure.rdb.memory_store import (
    MemoryStoreConflictError,
    MemoryStoreScopeError,
    find_existing_memory,
    mirror_current_memory,
    read_memory_embedding_model_id,
    write_agent_memory,
)
from infrastructure.rdb.model_invocation import read_invocation_model
from infrastructure.rdb.execution_models import get_model_by_model_id
from infrastructure.vdb.client import create_elasticsearch_core
from infrastructure.vdb.memory_index import MemoryIndexService

logger = logging.getLogger(__name__)


def _load_embedding(tenant_id: str) -> EmbeddingModelInfo | None:
    model_id = read_memory_embedding_model_id(tenant_id)
    if model_id is None:
        return None
    record = get_model_by_model_id(model_id, tenant_id)
    if not record or record.get("model_type") not in {"embedding", "multi_embedding"} or not record.get("model_name"):
        return None
    try:
        dimension = int(record["max_tokens"])
    except (KeyError, TypeError, ValueError):
        return None
    if dimension <= 0:
        return None
    return EmbeddingModelInfo(
        model_id=model_id, revision=model_record_revision(record), dimension=dimension,
        model_name=record["model_name"], model_repo=record.get("model_repo"), base_url="", api_key="",
    )



class AgentMemoryStoreService:
    def __init__(self, model_service, index_service: MemoryIndexService):
        self.model_service = model_service
        self.index_service = index_service

    async def embed_text(self, content, model, actor, deadline):
        try:
            result = await self.model_service.invoke(EmbeddingInvocation(
                model_id=model.model_id, expected_revision=model.revision, input=[content],
                memory_timeout_seconds=max(0.001, remaining_time(deadline) - 0.1),
            ), actor)
            output = result.output
            if (isinstance(output, list) and len(output) == 1 and isinstance(output[0], list)
                    and len(output[0]) == model.dimension
                    and all(type(value) in (int, float) and math.isfinite(value) for value in output[0])):
                return output[0]
        except Exception as exc:  # noqa: BLE001 -- Preserve the existing optional memory-index failure boundary.
            logger.warning("Memory embedding failed tenant=%s model_id=%s error_type=%s",
                           actor.tenant_id, model.model_id, type(exc).__name__)
        return None

    async def store(
        self, payload: AgentMemoryStore, actor: ServicePrincipal, *, deadline: float | None = None,
    ) -> AgentMemoryReceipt:
        validate_agent_memory_length(payload.content)
        limit = memory_write_deadline()
        deadline = min(deadline, limit) if deadline is not None else limit
        with memory_span("memory.store", **{"memory.agent_id": payload.agent_id}) as span:
            memory_facts(span, conversation_id=payload.conversation_id)
            memory_payload(span, input_value={"agent_id": payload.agent_id, "conversation_id": payload.conversation_id,
                           "content": memory_text(payload.content)})
            async with asyncio.timeout(remaining_time(deadline)):
                receipt = await self._store(payload, actor, deadline)
            memory_facts(span, record_id=receipt.memory_id, outcome=receipt.event, indexed=receipt.indexed)
            memory_payload(span, output_value={"id": receipt.memory_id, "event": receipt.event,
                           "indexed": receipt.indexed})
            return receipt

    async def _store(self, payload, actor, deadline):
        async def control(label, fn, *args, store_deadline=None, io_deadline=None):
            callback = partial(fn, *args, deadline=store_deadline) if store_deadline is not None else partial(fn, *args)
            return await run_memory_io(
                label, callback, deadline=deadline if io_deadline is None else io_deadline, lane="memory-write",
            )

        scope = (actor.tenant_id, actor.user_id, payload.agent_id, payload.conversation_id, payload.idempotency_key)
        existing = await control("memory-find-existing", partial(find_existing_memory, agent_version_no=payload.agent_version_no), *scope, payload.content)
        if existing is not None:
            return AgentMemoryReceipt(memory_id=existing, event="UNCHANGED")

        model = await control("memory-load-embedding", _load_embedding, actor.tenant_id)
        if model is None:
            raise MemoryStoreModelError("MEMORY_EMBEDDING_NOT_CONFIGURED")
        if payload.embedding is not None and len(payload.embedding) != model.dimension:
            raise MemoryStoreModelError("MEMORY_EMBEDDING_DIMENSION_MISMATCH")

        embedding = (
            payload.embedding if payload.embedding is not None
            else await self.embed_text(payload.content, model, actor, deadline)
        )
        index_name = model.get_index_name()
        memory_id, event = await control("memory-write-record", partial(
            write_agent_memory, agent_version_no=payload.agent_version_no,
            source_turn_time=payload.source_turn_time.isoformat() if payload.source_turn_time else None,
        ), *scope, payload.content, index_name, store_deadline=deadline)
        indexed = False
        # Leave time to return the committed SQL receipt before the outer deadline.
        index_deadline = deadline - 0.05
        if event != "UNCHANGED" and remaining_time(index_deadline) > 0:
            publish = partial(
                self.index_service.index_record, embedding=embedding, embedding_model_info=model, refresh=False,
            )
            try:
                mirrored = await control(
                    "memory-index-record", mirror_current_memory, actor.tenant_id, payload.idempotency_key,
                    memory_id, payload.content, index_name, publish,
                    store_deadline=index_deadline, io_deadline=index_deadline,
                )
                indexed = bool(mirrored and embedding is not None)
            except Exception as exc:  # noqa: BLE001 -- Preserve the existing optional memory-index failure boundary.
                logger.warning("Memory index sync failed memory_id=%s error_type=%s", memory_id, type(exc).__name__)
        return AgentMemoryReceipt(memory_id=memory_id, event=event, indexed=indexed)


class MemoryStoreModelError(ValueError):
    """The Memory store cannot use the selected embedding model or supplied vector."""


def _build_memory_store_service(model_service, index_service=None):
    if index_service is None:
        index_service = MemoryIndexService(create_core=lambda: create_elasticsearch_core(
            host=environment.ES_HOST, api_key=environment.ES_API_KEY,
        ))
    return AgentMemoryStoreService(model_service, index_service)


@cache
def get_memory_store_service() -> AgentMemoryStoreService:
    return _build_memory_store_service(ModelService(read_invocation_model, get_adapter_from_config))


def create_memory_store_router(model_service=None, index_service=None) -> APIRouter:
    service = get_memory_store_service() if model_service is None else _build_memory_store_service(
        model_service, index_service,
    )
    router = APIRouter()

    @router.post(MemoryOperation.STORE.value, include_in_schema=False)
    async def store_memory(request: Request):
        actor = request.scope.get(PRINCIPAL_KEY)
        if actor is None:
            return JSONResponse({"code": "AGENTOS_UNAUTHORIZED"}, status_code=401)
        try:
            payload = AgentMemoryStore.model_validate_json(request.scope[BODY_KEY])
        except ValidationError:
            return JSONResponse({"code": "AGENTOS_INVALID_REQUEST"}, status_code=422)
        try:
            return await service.store(payload, actor)
        except AgentMemoryLengthError as exc:
            return JSONResponse({"code": "MEMORY_CONTENT_TOO_LONG", "detail": str(exc)}, status_code=422)
        except MemoryStoreScopeError:
            return JSONResponse({"code": "MEMORY_SCOPE_NOT_FOUND"}, status_code=404)
        except MemoryStoreConflictError:
            return JSONResponse({"code": "MEMORY_IDEMPOTENCY_CONFLICT"}, status_code=409)
        except MemoryStoreModelError as exc:
            return JSONResponse({"code": str(exc)}, status_code=422)

    return router
