# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read and update tags on an already authorized Creator draft."""

from contracts.constants.constants import (
    ACTIVE_DELETE_FLAG,
    ACTIVE_STATUS,
    DEFAULT_RESOURCE_LIBRARY_CODE,
)
from sqlalchemy import select

from infrastructure.nl2agent_configuration_fields import ConfigurationError
from infrastructure.rdb.tag_assignments import (
    TagAssignmentRecords,
    _assignment_data,
    replace_assignments,
)
from infrastructure.rdb.tag_records import TagDefinition, TagValue

_RESOURCE_TYPE = "agent"


def read_creator_tags(session, tenant_id, agent_id):
    binding = TagAssignmentRecords._get_active_resource_binding(
        session, tenant_id, _RESOURCE_TYPE, DEFAULT_RESOURCE_LIBRARY_CODE, for_update=False,
    )
    rows = session.execute(
        select(TagValue.value_id, TagValue.display_value, TagDefinition.definition_name)
        .join(
            TagDefinition,
            (TagValue.tenant_id == TagDefinition.tenant_id) & (TagValue.definition_id == TagDefinition.definition_id),
        )
        .where(
            TagDefinition.tenant_id == tenant_id, TagDefinition.bucket_id == binding.bucket_id,
            TagDefinition.status == ACTIVE_STATUS, TagDefinition.delete_flag == ACTIVE_DELETE_FLAG,
            TagValue.status == ACTIVE_STATUS, TagValue.delete_flag == ACTIVE_DELETE_FLAG,
        )
        .order_by(TagDefinition.sort_order, TagDefinition.definition_id, TagValue.sort_order, TagValue.value_id)
    )
    assignments = TagAssignmentRecords._assignment_rows(session, tenant_id, _RESOURCE_TYPE, str(agent_id)).all()
    return {
        "options": [{"value_id": key, "name": label, "definition": group} for key, label, group in rows],
        "assignments": [_assignment_data(definition, value) for _, definition, value in assignments],
    }


def save_creator_tags(session, tenant_id, agent_id, user_id, patch):
    add, remove = patch.get("add", []), patch.get("remove", [])
    if (not add and not remove) or set(add).intersection(remove):
        raise ConfigurationError("invalid_tag_changes")
    replace_assignments(
        session, tenant_id, _RESOURCE_TYPE, str(agent_id), DEFAULT_RESOURCE_LIBRARY_CODE,
        add, user_id, remove_value_ids=remove,
    )
    return ["tags"]
