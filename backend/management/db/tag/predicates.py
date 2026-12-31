# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Match repository tags without treating tenant-local IDs as global labels."""

from sqlalchemy import and_, select, tuple_

from contracts.constants.constants import ACTIVE_DELETE_FLAG, ACTIVE_STATUS, DEFAULT_RESOURCE_LIBRARY_CODE
from contracts.system.tag import TagAssignmentFilter
from management.db.models import TagBucket, TagDefinition, TagValue


def _active_resource_values(*columns):
    return (
        select(*columns)
        .select_from(TagValue)
        .join(
            TagDefinition,
            and_(
                TagDefinition.tenant_id == TagValue.tenant_id,
                TagDefinition.definition_id == TagValue.definition_id,
            ),
        )
        .join(
            TagBucket,
            and_(
                TagBucket.tenant_id == TagDefinition.tenant_id,
                TagBucket.bucket_id == TagDefinition.bucket_id,
            ),
        )
        .where(
            TagBucket.bucket_key == DEFAULT_RESOURCE_LIBRARY_CODE,
            TagBucket.delete_flag == ACTIVE_DELETE_FLAG,
            TagBucket.status == ACTIVE_STATUS,
            TagDefinition.delete_flag == ACTIVE_DELETE_FLAG,
            TagDefinition.status == ACTIVE_STATUS,
            TagValue.delete_flag == ACTIVE_DELETE_FLAG,
            TagValue.status == ACTIVE_STATUS,
        )
        .correlate(None)
    )


def assignment_tag_filter(assignment, predicate: TagAssignmentFilter, predicate_tenant_id: str | None):
    """Resolve selected IDs in the viewer's library, keeping assignments scoped to their publisher."""
    if predicate_tenant_id is None:
        return and_(
            assignment.definition_id == predicate.definition_id,
            assignment.value_id.in_(predicate.value_ids),
        )

    # Single and multi-select values share meaning. A standalone tag must
    # never match an ordinary value with the same internal placeholder.
    identity = (
        TagDefinition.normalized_name,
        TagDefinition.selection_mode == "no_value",
        TagValue.normalized_value,
    )
    selected = _active_resource_values(*identity).where(
        TagValue.tenant_id == predicate_tenant_id,
        TagDefinition.definition_id == predicate.definition_id,
        TagValue.value_id.in_(predicate.value_ids),
    )
    compatible = _active_resource_values(
        TagValue.tenant_id, TagValue.definition_id, TagValue.value_id,
    ).where(tuple_(*identity).in_(selected))
    return and_(
        assignment.status == ACTIVE_STATUS,
        tuple_(assignment.tenant_id, assignment.definition_id, assignment.value_id).in_(compatible),
    )
