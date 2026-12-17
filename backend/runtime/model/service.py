# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Runtime's tenant-scoped model lookup and invocation."""

import asyncio
import logging
import time
from datetime import datetime
from time import monotonic
from uuid import uuid4

from agentos.protocol import (
    ChatInvocation,
    EmbeddingInvocation,
    ModelCatalogEntry,
    ModelCatalogPage,
    ModelInvocation,
    ModelMetadata,
    ModelResult,
)
from contracts.constants.constants import (
    DEFAULT_EXPECTED_CHUNK_SIZE,
    DEFAULT_MAXIMUM_CHUNK_SIZE,
)
from contracts.model_names import get_model_name_from_config
from fastapi.encoders import jsonable_encoder
from nexent.core.concurrency import run_blocking
from nexent.core.gateway.modality.embedding.embedding_adapter import EmbeddingRequest
from nexent.core.gateway.modality.llm.llm_adapter import LLMRequest
from nexent.core.gateway.modality.rerank.rerank_adapter import RerankRequest
from nexent.monitor import set_monitoring_context, set_monitoring_operation
from nexent.storage.errors import DeadlineExceeded
from nexent.storage.models import OperationContext

from agent_execution.preparation.model_config import normalize_model_revision
from infrastructure.agentos_identity import ServicePrincipal

logger = logging.getLogger(__name__)
MODEL_CATALOG_SECONDS = 10


class ModelAccessError(Exception):
    def __init__(self, status: int, code: str):
        self.status = status
        self.code = code


_MODEL_TYPES = {
    "chat": {"llm", "chat"},
    "embedding": {"embedding", "multi_embedding"},
    "rerank": {"rerank"},
}


def _configured_embedding_dimensions(record):
    dimensions = record.get('max_tokens')
    if record.get('model_type') in _MODEL_TYPES['embedding'] and type(dimensions) is int and dimensions > 0:
        return dimensions
    return None


class ModelService:
    def __init__(self, load_record, build_adapter, *, list_records=None):
        self.load_record = load_record
        self.build_adapter = build_adapter
        self.list_records = list_records

    async def _load(self, model_id: int, actor: ServicePrincipal) -> tuple[dict, ModelMetadata]:
        context = OperationContext('model-lookup-'+uuid4().hex, monotonic()+MODEL_CATALOG_SECONDS)
        try:
            async with asyncio.timeout(context.remaining()):
                record = await run_blocking('agentos-model-lookup',self.load_record,model_id,actor,context=context,
                    lane='control-io',owner='runtime.model')
        except (TimeoutError, DeadlineExceeded) as error:
            logger.warning('agentos_model_lookup_timeout model_id=%s phase=records operation_id=%s threshold_seconds=%s exception_type=%s',
                model_id,context.operation_id,MODEL_CATALOG_SECONDS,type(error).__name__)
            raise ModelAccessError(504,'MODEL_TIMEOUT') from error
        if not record or record.get("tenant_id") != actor.tenant_id or record.get("delete_flag") != "N":
            raise ModelAccessError(404, "MODEL_NOT_FOUND")
        if record.get('model_type') in _MODEL_TYPES['embedding']:
            if record.get('expected_chunk_size') is None: record['expected_chunk_size'] = DEFAULT_EXPECTED_CHUNK_SIZE
            if record.get('maximum_chunk_size') is None: record['maximum_chunk_size'] = DEFAULT_MAXIMUM_CHUNK_SIZE
        revision = record.get("update_time") or record.get("create_time")
        if isinstance(revision, datetime):
            revision = revision.isoformat()
        return record, ModelMetadata(
            model_id=model_id,
            model_type=record.get("model_type") or "",
            display_name=record.get("display_name"),
            model_name=record.get("model_name"),
            revision=revision or "legacy",
            profile_version=record.get("capability_profile_version"),
            embedding_dimensions=_configured_embedding_dimensions(record),
            qualified_name=get_model_name_from_config(record) or None,
        )

    async def get(self, model_id: int, actor: ServicePrincipal) -> ModelMetadata:
        _, metadata = await self._load(model_id, actor)
        return metadata

    async def list(self, query, actor: ServicePrincipal):
        if self.list_records is None:
            raise ModelAccessError(422, "MODEL_OPERATION_UNSUPPORTED")
        context = OperationContext("model-catalog-" + uuid4().hex, monotonic() + MODEL_CATALOG_SECONDS)
        try:
            async with asyncio.timeout(context.remaining()):
                page = await run_blocking("agentos-model-catalog", self.list_records, query, actor, context=context,
                                          lane="control-io", owner="runtime.model")
                result = []
                for row in page.items:
                    if (row.get("tenant_id") != actor.tenant_id or row.get("delete_flag") != "N"
                                or query.model_type is not None and row.get("model_type") != query.model_type):
                        raise ModelAccessError(403, "MODEL_FORBIDDEN")
                    revision = row.get("update_time") or row.get("create_time") or "legacy"
                    result.append(ModelCatalogEntry(model_id=row["model_id"], model_type=row.get("model_type") or "",
                                                    display_name=row.get("display_name"), revision=(
                                                        revision.isoformat() if isinstance(revision, datetime) else revision),
                                                    model_name=row.get("model_name"),
                                                    profile_version=row.get("capability_profile_version"),
                                                    embedding_dimensions=_configured_embedding_dimensions(row), qualified_name=(
                                                        f"{row['model_repo']}/{row['model_name']}" if row.get("model_repo")
                                                        else row.get("model_name"))))
                return ModelCatalogPage(models=result, next_cursor=page.next_cursor)
        except (TimeoutError, DeadlineExceeded) as error:
            logger.warning("agentos_model_catalog_timeout phase=records threshold_seconds=%s exception_type=%s",
                           MODEL_CATALOG_SECONDS, type(error).__name__)
            raise ModelAccessError(504, "MODEL_TIMEOUT") from error

    async def embedding_dimensions(self, binding, actor: ServicePrincipal) -> int:
        _, metadata = await self._load(binding.model_id, actor)
        if normalize_model_revision(binding.revision) != normalize_model_revision(metadata.revision):
            raise ModelAccessError(409, "MODEL_REVISION_MISMATCH")
        if metadata.model_type not in _MODEL_TYPES["embedding"]:
            raise ModelAccessError(422, "MODEL_OPERATION_UNSUPPORTED")
        dimensions = metadata.embedding_dimensions
        if dimensions is None:
            raise ModelAccessError(409, "MODEL_EMBEDDING_DIMENSIONS_MISSING")
        return dimensions

    async def invoke(self, payload: ModelInvocation, actor: ServicePrincipal) -> ModelResult:
        memory_deadline = (time.monotonic() + payload.memory_timeout_seconds
                           if isinstance(payload, EmbeddingInvocation) and payload.memory_timeout_seconds is not None
                           else None)
        record, metadata = await self._load(payload.model_id, actor)
        if payload.expected_revision is not None and (
            normalize_model_revision(payload.expected_revision) != normalize_model_revision(metadata.revision)
        ):
            raise ModelAccessError(409, "MODEL_REVISION_MISMATCH")
        if metadata.model_type not in _MODEL_TYPES[payload.operation]:
            raise ModelAccessError(422, "MODEL_OPERATION_UNSUPPORTED")

        set_monitoring_context(user_id=actor.user_id, tenant_id=actor.tenant_id)
        set_monitoring_operation(f"agentos_model_{payload.operation}", display_name=metadata.display_name)
        if isinstance(payload, ChatInvocation):
            options = payload.options.model_dump(exclude_none=True) if payload.options else {}
            adapter = self.build_adapter(record, "llm", "llm", actor.tenant_id, stream=False, **options)
            output = await adapter.invoke(LLMRequest([message.model_dump() for message in payload.input]))
            output = {"content": output.content}
        elif isinstance(payload, EmbeddingInvocation):
            modality = metadata.model_type
            if payload.input_type == "image" and modality != "multi_embedding":
                raise ModelAccessError(422, "MODEL_OPERATION_UNSUPPORTED")
            slot = "multiEmbedding" if modality == "multi_embedding" else "embedding"
            adapter = self.build_adapter(record, modality, slot, actor.tenant_id)
            if payload.memory_timeout_seconds is None:
                inputs = [{"image": value} for value in payload.input] if payload.input_type == "image" else payload.input
                output = await adapter.invoke(EmbeddingRequest(inputs, worker_lane="model-embedding"))
            else:
                if len(payload.input) != 1:
                    raise ModelAccessError(422, "MEMORY_EMBEDDING_REQUIRES_SINGLE_INPUT")
                from nexent.memory.embedding_model import EmbeddingModelInfo
                from runtime.model.memory_embedding import compute_runtime_embedding

                model = EmbeddingModelInfo(
                    model_name=record["model_name"], dimension=int(record["max_tokens"]), base_url="", api_key="",
                    model_id=payload.model_id, revision=metadata.revision,
                )
                vector = await compute_runtime_embedding(
                    payload.input[0], model, tenant_id=actor.tenant_id, client=adapter,
                    deadline=memory_deadline,
                )
                output = [vector] if vector is not None else None
        else:
            adapter = self.build_adapter(record, "rerank", "rerank", actor.tenant_id)
            options = payload.options
            output = await adapter.invoke(
                RerankRequest(payload.input.query, payload.input.documents, options.top_n if options else None)
            )
        return ModelResult(revision=metadata.revision, output=jsonable_encoder(output))
