# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Share assignment validation and transaction rules across service boundaries."""

from collections import defaultdict
from typing import Any

from contracts.constants.constants import (
    ACTIVE_DELETE_FLAG,
    ACTIVE_STATUS,
    RESOURCE_ASSIGNMENT_LIMIT,
)
from contracts.errors.exceptions import TagManagementConflictError, ValidationError
from sqlalchemy import and_

from infrastructure.rdb.tag_records import (
    ResourceTagAssignment,
    TagBucket,
    TagBucketResourceType,
    TagDefinition,
    TagValue,
)


def _assignment_data(
    definition: TagDefinition,
    value: TagValue,
) -> dict[str, Any]:
    return {
        "definition_id": definition.definition_id,
        "definition_key": definition.definition_key,
        "definition_name": definition.definition_name,
        "selection_mode": definition.selection_mode,
        "value_id": value.value_id,
        "display_value": value.display_value,
        "value_status": value.status,
    }


class TagAssignmentRecords:
    """Operate on a caller-supplied and authorized transaction."""

    @staticmethod
    def _get_active_resource_binding(
        session,
        tenant_id: str,
        resource_type: str,
        library_code: str,
        *,
        for_update: bool,
    ):
        """Lock the immutable binding to serialize replacements for its resources."""

        query = (
            session.query(TagBucketResourceType)
            .join(
                TagBucket,
                and_(
                    TagBucket.tenant_id == TagBucketResourceType.tenant_id,
                    TagBucket.bucket_id == TagBucketResourceType.bucket_id,
                ),
            )
            .filter(
                TagBucketResourceType.tenant_id == tenant_id,
                TagBucketResourceType.resource_type == resource_type,
                TagBucketResourceType.status == ACTIVE_STATUS,
                TagBucketResourceType.delete_flag == ACTIVE_DELETE_FLAG,
                TagBucket.bucket_key == library_code,
                TagBucket.status == ACTIVE_STATUS,
                TagBucket.delete_flag == ACTIVE_DELETE_FLAG,
            )
        )
        if for_update:
            query = query.with_for_update()
        binding = query.one_or_none()
        if binding is None:
            raise ValidationError("Resource type is not bound to an active tag library")
        return binding

    @staticmethod
    def _assignment_rows(session, tenant_id: str, resource_type: str, resource_id: str | list[str]):
        return (
            session.query(ResourceTagAssignment, TagDefinition, TagValue)
            .join(
                TagDefinition,
                and_(
                    TagDefinition.tenant_id == ResourceTagAssignment.tenant_id,
                    TagDefinition.definition_id == ResourceTagAssignment.definition_id,
                ),
            )
            .join(
                TagValue,
                and_(
                    TagValue.tenant_id == ResourceTagAssignment.tenant_id,
                    TagValue.definition_id == ResourceTagAssignment.definition_id,
                    TagValue.value_id == ResourceTagAssignment.value_id,
                ),
            )
            .filter(
                ResourceTagAssignment.tenant_id == tenant_id,
                ResourceTagAssignment.resource_type == resource_type,
                (
                    ResourceTagAssignment.resource_id.in_(resource_id)
                    if isinstance(resource_id, list)
                    else ResourceTagAssignment.resource_id == resource_id
                ),
                ResourceTagAssignment.delete_flag == ACTIVE_DELETE_FLAG,
            )
            .order_by(
                TagDefinition.sort_order,
                TagDefinition.definition_id,
                TagValue.sort_order,
                TagValue.value_id,
            )
        )

    @staticmethod
    def _load_assignable_values(session, tenant_id: str, bucket_id: int, value_ids: list[int]):
        if not value_ids:
            return []
        return (
            session.query(TagValue, TagDefinition)
            .join(
                TagDefinition,
                and_(
                    TagDefinition.tenant_id == TagValue.tenant_id,
                    TagDefinition.definition_id == TagValue.definition_id,
                ),
            )
            .filter(
                TagValue.tenant_id == tenant_id,
                TagValue.value_id.in_(value_ids),
                TagValue.status == ACTIVE_STATUS,
                TagValue.delete_flag == ACTIVE_DELETE_FLAG,
                TagDefinition.bucket_id == bucket_id,
                TagDefinition.status == ACTIVE_STATUS,
                TagDefinition.delete_flag == ACTIVE_DELETE_FLAG,
            )
            .with_for_update()
            .all()
        )

    @staticmethod
    def _validate_replacement_values(value_ids: list[int], value_rows) -> None:
        """Validate controlled values before the replacement deletes prior rows."""

        if len(value_ids) > RESOURCE_ASSIGNMENT_LIMIT:
            raise TagManagementConflictError(
                "Resource tag assignment capacity exceeded",
                {
                    "limit": RESOURCE_ASSIGNMENT_LIMIT,
                    "current_count": len(value_ids),
                    "scope": "assignment",
                },
            )
        if len(value_rows) != len(value_ids):
            raise ValidationError("Each assigned tag value must be active and belong to the resource library")

        values_per_definition: dict[int, int] = defaultdict(int)
        for _, definition in value_rows:
            values_per_definition[definition.definition_id] += 1
        if any(
            definition.selection_mode == "single_select" and values_per_definition[definition.definition_id] > 1
            for _, definition in value_rows
        ):
            raise ValidationError("A single-select tag definition accepts only one assigned value")


def replace_assignments(
    session, tenant_id, resource_type, resource_id, library_code, value_ids, actor_id,
    *, remove_value_ids=None, operations=TagAssignmentRecords,
):
    value_ids = list(dict.fromkeys(value_ids))
    binding = operations._get_active_resource_binding(
        session, tenant_id, resource_type, library_code, for_update=True
    )
    existing_assignments = (
        session.query(ResourceTagAssignment)
        .filter(
            ResourceTagAssignment.tenant_id == tenant_id,
            ResourceTagAssignment.resource_type == resource_type,
            ResourceTagAssignment.resource_id == resource_id,
            ResourceTagAssignment.delete_flag == ACTIVE_DELETE_FLAG,
        )
        .with_for_update()
        .all()
    )
    if remove_value_ids is not None:
        removed = set(remove_value_ids)
        value_ids = list(dict.fromkeys([
            *(assignment.value_id for assignment in existing_assignments if assignment.value_id not in removed),
            *value_ids,
        ]))
    value_rows = operations._load_assignable_values(session, tenant_id, binding.bucket_id, value_ids)
    operations._validate_replacement_values(value_ids, value_rows)

    existing_by_value_id = {assignment.value_id: assignment for assignment in existing_assignments}
    target_value_ids = {value.value_id for value, _ in value_rows}

    for value_id, assignment in existing_by_value_id.items():
        if value_id not in target_value_ids:
            session.delete(assignment)

    # Flush deletes first: the unit of work emits INSERTs before
    # DELETEs, so the capacity trigger would fire on a full replace.
    if any(value_id not in target_value_ids for value_id in existing_by_value_id):
        session.flush()

    assignments = [
        ResourceTagAssignment(
            tenant_id=tenant_id,
            resource_type=resource_type,
            resource_id=resource_id,
            definition_id=definition.definition_id,
            value_id=value.value_id,
            status=ACTIVE_STATUS,
            created_by=actor_id,
            updated_by=actor_id,
            delete_flag=ACTIVE_DELETE_FLAG,
        )
        for value, definition in value_rows
        if value.value_id not in existing_by_value_id
    ]
    if assignments:
        session.add_all(assignments)
    if any(value_id not in target_value_ids for value_id in existing_by_value_id) or assignments:
        session.flush()
    return [_assignment_data(definition, value) for value, definition in value_rows]
