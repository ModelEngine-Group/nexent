# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve model records and catalog capabilities."""

import logging

from contracts.model.requests import ModelConnectStatusEnum
from contracts.model.requests import ModelDescriptor
from infrastructure.rdb.model_records import get_model_by_model_id

logger = logging.getLogger(__name__)


def resolve_model_record(
    model_id: int, tenant_id: str | None = None, cache: dict | None = None
):
    """Cache lookups only within the caller's tenant-scoped request."""
    if cache is None:
        return (
            get_model_by_model_id(model_id, tenant_id)
            if tenant_id is not None
            else get_model_by_model_id(model_id)
        )
    if model_id not in cache:
        cache[model_id] = get_model_by_model_id(model_id, tenant_id)
    return cache[model_id]


def is_model_available(model: dict | None) -> bool:
    """Normalize catalog connection status consistently across consumers."""
    return bool(model) and (
        ModelConnectStatusEnum.get_value(model.get("connect_status"))
        == ModelConnectStatusEnum.AVAILABLE.value
    )


def is_model_configured(model: dict | None) -> bool:
    """Allow explicit LLM choices independently of a cached connectivity probe."""
    return bool(model) and model.get("delete_flag") != "Y" and model.get(
        "model_type", "llm"
    ) in {"llm", "chat"}


def get_model_descriptor(model_id: int | None, tenant_id: str) -> ModelDescriptor:
    """Resolve display name and capabilities in one best-effort catalog query."""
    if model_id is not None:
        try:
            record = resolve_model_record(model_id, tenant_id)
            if record:
                return ModelDescriptor(
                    record.get("display_name", ""),
                    record.get("model_type") == "multi_embedding",
                )
        except Exception as exc:
            logger.warning("Failed to resolve model %s: %s", model_id, exc)
    return ModelDescriptor()
