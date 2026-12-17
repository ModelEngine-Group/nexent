# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Annotation schema mutation rules and per-run statistics."""

from collections import Counter

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from management.db.evaluation.annotation import (
    count_annotations_for_schema,
    delete_annotation_schema,
    get_annotation_values,
    update_annotation_schema,
)
from management.db.evaluation.runs import count_active_runs_using_schema


def _check_schema_not_in_use(schema_id: int, tenant_id: str) -> None:
    n = count_active_runs_using_schema(schema_id, tenant_id)
    if n > 0:
        raise AppException(ErrorCode.AGENT_EVALUATION_ANNOTATION_SCHEMA_IN_USE)


def update_schema(schema_id: int, tenant_id: str, *, name, description, options):
    _check_schema_not_in_use(schema_id, tenant_id)
    kwargs = {
        k: v
        for k, v in {
            "name": name,
            "description": description,
            "options": options,
        }.items()
        if v is not None
    }
    data = update_annotation_schema(schema_id=schema_id, tenant_id=tenant_id, **kwargs)
    if not data:
        raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND, "Schema not found")
    return data


def delete_schema(schema_id: int, tenant_id: str) -> None:
    _check_schema_not_in_use(schema_id, tenant_id)
    # Block deletion if annotations reference this schema
    ann_count = count_annotations_for_schema(schema_id, tenant_id)
    if ann_count > 0:
        raise AppException(ErrorCode.AGENT_EVALUATION_ANNOTATION_SCHEMA_IN_USE)
    ok = delete_annotation_schema(schema_id=schema_id, tenant_id=tenant_id)
    if not ok:
        raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND, "Schema not found")


def annotation_stats(tenant_id: str, agent_evaluation_id: int, schema_id: int):
    values = get_annotation_values(
        tenant_id=tenant_id,
        agent_evaluation_id=agent_evaluation_id,
        schema_id=schema_id,
    )
    counter = Counter(values)
    total = sum(counter.values())
    data = [
        {"value": k, "count": v, "ratio": round(v / total, 2) if total else 0} for k, v in counter.most_common()
    ]
    return data
