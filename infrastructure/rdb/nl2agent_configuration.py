# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read and update Creator settings stored on the authorized draft row."""

from contextlib import nullcontext
from functools import partial

from contracts.constants.constants import ASSET_OWNER_TENANT_ID, CAN_EDIT_ALL_USER_ROLES
from contracts.access.roles import has_any_role
from sqlalchemy import func, select

from infrastructure.nl2agent_configuration_fields import (
    ConfigurationError,
    group_ids,
    prepare_direct_patch,
    read_direct_section,
)
from infrastructure.rdb.account_access import (
    get_user_role_by_tenant,
    query_group_ids_by_user_in_tenant,
)
from infrastructure.rdb.account_record import TenantGroupInfo
from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.model_record import ModelRecord
from infrastructure.rdb.nl2agent_collaborators import (
    lock_creator_relation_graph,
    read_creator_collaborators,
    save_creator_collaborators,
)
from infrastructure.rdb.nl2agent_drafts import _owned_editable_draft
from infrastructure.rdb.nl2agent_tags import read_creator_tags, save_creator_tags
from infrastructure.rdb.orm import as_dict


def _models(session, tenant_id):
    model = ModelRecord
    rows = session.execute(select(model.model_id, model.display_name, model.model_name).where(
        model.tenant_id == tenant_id, model.delete_flag == "N",
        model.model_type == "llm", func.lower(model.connect_status) == "available",
    ).order_by(model.create_time.desc()))
    return [{"model_id": key, "name": label or name} for key, label, name in rows]


def _groups(session, tenant_id):
    group = TenantGroupInfo
    rows = session.execute(select(group.group_id, group.group_name).where(
        group.tenant_id == tenant_id, group.delete_flag == "N",
    ).order_by(group.create_time.desc()))
    return [{"group_id": key, "name": name} for key, name in rows]


def _configuration_draft(session, agent_id, tenant_id, user_id, *, for_update):
    row = _owned_editable_draft(session, agent_id, tenant_id, user_id, for_update=for_update)
    if session.scalar(select(AgentInfo.agent_id).where(
        AgentInfo.agent_id == agent_id, AgentInfo.tenant_id.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
        AgentInfo.agent_origin == "SYSTEM", AgentInfo.delete_flag != "Y",
    ).limit(1)) is not None:
        raise ConfigurationError("system_agent_read_only")
    if row.created_by != user_id:
        sessions = lambda: nullcontext(session)
        roles = get_user_role_by_tenant(user_id, tenant_id, session_factory=sessions)
        if not has_any_role(roles, CAN_EDIT_ALL_USER_ROLES):
            groups = query_group_ids_by_user_in_tenant(user_id, tenant_id, session_factory=sessions)
            if not set(groups).intersection(group_ids(row.group_ids)):
                raise ConfigurationError("agent_read_only")
    return row


def _collaboration_scope(session, tenant_id, user_id):
    def sessions():
        return nullcontext(session)

    groups = set(query_group_ids_by_user_in_tenant(user_id, tenant_id, session_factory=sessions))
    roles = get_user_role_by_tenant(user_id, tenant_id, session_factory=sessions)
    return groups, has_any_role(roles, CAN_EDIT_ALL_USER_ROLES)


def read_draft_configuration(agent_id, tenant_id, user_id, section):
    with get_db_session() as session:
        draft = _configuration_draft(session, agent_id, tenant_id, user_id, for_update=False)
        if section == "tags":
            return read_creator_tags(session, tenant_id, agent_id)
        if section == "collaborators":
            return read_creator_collaborators(
                session, tenant_id, user_id, agent_id, *_collaboration_scope(session, tenant_id, user_id),
            )
        return read_direct_section(
            section, as_dict(draft), models=partial(_models, session, tenant_id), groups=partial(_groups, session, tenant_id),
        )


def save_draft_configuration(agent_id, tenant_id, user_id, section, patch):
    with get_db_session() as session:
        if section == "collaborators":
            lock_creator_relation_graph(session, tenant_id)
        row = _configuration_draft(session, agent_id, tenant_id, user_id, for_update=True)
        if section == "tags":
            return save_creator_tags(session, tenant_id, agent_id, user_id, patch)
        if section == "collaborators":
            groups, elevated = _collaboration_scope(session, tenant_id, user_id)
            return save_creator_collaborators(session, tenant_id, user_id, agent_id, groups, elevated, patch)
        changes = prepare_direct_patch(
            section, patch, as_dict(row), models=partial(_models, session, tenant_id), groups=partial(_groups, session, tenant_id),
        )
        for key, value in changes.items():
            setattr(row, key, value)
        row.updated_by = user_id
        row.update_time = func.now()
    return list(changes)
