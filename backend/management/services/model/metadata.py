# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read credential-free model bindings without contacting the execution service."""

import asyncio
from datetime import datetime
from time import monotonic
from uuid import uuid4

from contracts.agentos import ModelCatalogEntry, ModelCatalogPage, ModelListQuery, ModelReference
from contracts.errors.exceptions import RuntimeServiceTimeoutError
from contracts.model_names import get_model_name_from_config
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.model_metadata import read_management_metadata
from nexent.core.concurrency import run_blocking
from nexent.storage.errors import DeadlineExceeded, NotFound, ScopeDenied
from nexent.storage.models import OperationContext


async def _read(query, user_id, tenant_id):
    actor = ServicePrincipal(user_id, tenant_id)
    context = OperationContext("management-model-" + uuid4().hex, monotonic() + 10)
    try:
        async with asyncio.timeout(context.remaining()):
            return await run_blocking("model-metadata", read_management_metadata, query, actor,
                                      context=context, lane="control-io", owner="management.model")
    except (TimeoutError, DeadlineExceeded) as exc:
        raise RuntimeServiceTimeoutError("Model metadata lookup timed out") from exc


def _entry(row, tenant_id):
    if row.get("tenant_id") != tenant_id or row.get("delete_flag") != "N":
        raise ScopeDenied()
    dimensions = row.get("max_tokens")
    if row.get("model_type") not in {"embedding", "multi_embedding"} or type(dimensions) is not int or dimensions <= 0:
        dimensions = None
    return ModelCatalogEntry(
        model_id=row["model_id"], model_type=row.get("model_type") or "",
        model_name=row.get("model_name"), display_name=row.get("display_name"),
        revision=row.get("update_time") or row.get("create_time") or "legacy",
        profile_version=row.get("capability_profile_version"), embedding_dimensions=dimensions,
        qualified_name=get_model_name_from_config(row) or None,
    )


async def get_model(model_id, user_id, tenant_id):
    key = ModelReference(model_id=model_id).model_id
    row = await _read(key, user_id, tenant_id)
    if not row:
        raise NotFound()
    if row.get("model_id") != key:
        raise ScopeDenied()
    result = _entry(row, tenant_id)
    # Match the timestamp normalization used by the invocation record port.
    if result.revision != "legacy":
        result = result.model_copy(update={"revision": datetime.fromisoformat(result.revision).isoformat()})
    return result


async def list_models(query: ModelListQuery, user_id, tenant_id):
    page = await _read(query, user_id, tenant_id)
    entries = [_entry(row, tenant_id) for row in page.items]
    if query.model_type and any(entry.model_type != query.model_type for entry in entries):
        raise ScopeDenied()
    return ModelCatalogPage(models=entries, next_cursor=page.next_cursor)
