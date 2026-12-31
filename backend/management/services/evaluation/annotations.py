# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Annotation schema mutation rules and per-run statistics."""

from collections import Counter
from dataclasses import dataclass

from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from management.db.evaluation.annotation import (
    batch_upsert_annotations,
    create_annotation_schema,
    delete_annotations_by_evaluation_schema,
    list_annotation_schemas,
    list_annotations_by_evaluation_id,
    count_annotations_for_schema,
    delete_annotation_schema,
    get_annotation_values,
    update_annotation_schema,
)
from management.db.evaluation.runs import count_active_runs_using_schema


@dataclass(frozen=True)
class TenantAnnotations:
    tenant_id: str

    def schemas(self):
        return list_annotation_schemas(tenant_id=self.tenant_id)

    def create_schema(self, user_id: str, payload):
        return create_annotation_schema(
            tenant_id=self.tenant_id,
            user_id=user_id,
            name=payload.name,
            description=payload.description,
            annotation_type=payload.annotation_type,
            options=payload.options,
        )

    def annotations(self, evaluation_id: int):
        return list_annotations_by_evaluation_id(tenant_id=self.tenant_id, agent_evaluation_id=evaluation_id)

    def save_annotations(self, user_id: str, payload):
        batch_upsert_annotations(tenant_id=self.tenant_id, user_id=user_id, annotations=payload.annotations)

    def clear_schema(self, evaluation_id: int, schema_id: int):
        deleted = delete_annotations_by_evaluation_schema(
            tenant_id=self.tenant_id, agent_evaluation_id=evaluation_id, schema_id=schema_id,
        )
        return {"deleted": deleted}

    def _check_schema_not_in_use(self, schema_id: int) -> None:
        n = count_active_runs_using_schema(schema_id, self.tenant_id)
        if n > 0:
            raise AppException(ErrorCode.AGENT_EVALUATION_ANNOTATION_SCHEMA_IN_USE)

    def update_schema(self, schema_id: int, *, name, description, options):
        self._check_schema_not_in_use(schema_id)
        kwargs = {
            k: v
            for k, v in {
                "name": name,
                "description": description,
                "options": options,
            }.items()
            if v is not None
        }
        data = update_annotation_schema(schema_id=schema_id, tenant_id=self.tenant_id, **kwargs)
        if not data:
            raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND, "Schema not found")
        return data

    def delete_schema(self, schema_id: int) -> None:
        self._check_schema_not_in_use(schema_id)
        # Block deletion if annotations reference this schema
        ann_count = count_annotations_for_schema(schema_id, self.tenant_id)
        if ann_count > 0:
            raise AppException(ErrorCode.AGENT_EVALUATION_ANNOTATION_SCHEMA_IN_USE)
        ok = delete_annotation_schema(schema_id=schema_id, tenant_id=self.tenant_id)
        if not ok:
            raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND, "Schema not found")

    def annotation_stats(self, agent_evaluation_id: int, schema_id: int):
        values = get_annotation_values(
            tenant_id=self.tenant_id,
            agent_evaluation_id=agent_evaluation_id,
            schema_id=schema_id,
        )
        # Blank values (legacy rows persisted before "clear = delete") must
        # not count as annotated in the stats. The value column is a string,
        # so only string values can be blank.
        values = [v for v in values if isinstance(v, str) and v.strip()]
        counter = Counter(values)
        total = sum(counter.values())
        data = [
            {"value": k, "count": v, "ratio": round(v / total, 2) if total else 0} for k, v in counter.most_common()
        ]
        return data
