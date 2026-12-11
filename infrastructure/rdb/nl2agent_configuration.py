# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read and update Creator settings stored on the authorized draft row."""

from contextlib import nullcontext
from functools import partial

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from sqlalchemy import func, select

from infrastructure.agent_debug_access import read_agent_grant_items, replace_agent_grant
from infrastructure.nl2agent_configuration_fields import (
    ConfigurationError,
    prepare_direct_patch,
    permission_grant_items,
    read_direct_section,
)
from infrastructure.rdb.account_access import get_user_role_by_tenant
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
    # ``_owned_editable_draft`` already required an editing grant.
    return row


def _collaboration_scope(session, tenant_id, user_id):
    """Return the caller's role in the tenant, the only input of grant resolution."""
    return get_user_role_by_tenant(user_id, tenant_id, session_factory=lambda: nullcontext(session))


def read_draft_configuration(agent_id, tenant_id, user_id, section):
    with get_db_session() as session:
        draft = _configuration_draft(session, agent_id, tenant_id, user_id, for_update=False)
        if section == "tags":
            return read_creator_tags(session, tenant_id, agent_id)
        if section == "collaborators":
            return read_creator_collaborators(
                session, tenant_id, user_id, agent_id, _collaboration_scope(session, tenant_id, user_id),
            )
        return read_direct_section(
            section, as_dict(draft), models=partial(_models, session, tenant_id), groups=partial(_groups, session, tenant_id),
            grants=partial(read_agent_grant_items, session, tenant_id=tenant_id, agent_id=agent_id),
        )


def save_draft_configuration(agent_id, tenant_id, user_id, section, patch):
    with get_db_session() as session:
        if section == "collaborators":
            lock_creator_relation_graph(session, tenant_id)
        row = _configuration_draft(session, agent_id, tenant_id, user_id, for_update=True)
        if section == "tags":
            return save_creator_tags(session, tenant_id, agent_id, user_id, patch)
        if section == "collaborators":
            return save_creator_collaborators(
                session, tenant_id, user_id, agent_id, _collaboration_scope(session, tenant_id, user_id), patch,
            )
        groups = partial(_groups, session, tenant_id)
        grant_items = permission_grant_items(patch, groups=groups) if section == "permissions" else None
        changes = prepare_direct_patch(section, patch, as_dict(row), models=partial(_models, session, tenant_id), groups=groups)
        for key, value in changes.items():
            setattr(row, key, value)
        row.updated_by = user_id
        row.update_time = func.now()
        if grant_items is not None:
            # The draft row is locked, so the grants are replaced on the same lock order.
            row.group_ids, row.ingroup_permission = replace_agent_grant(
                session, agent_id=agent_id, tenant_id=tenant_id, actor_id=user_id, items=grant_items,
            )
    # Report the row fields that changed and ``grant`` when the grants were replaced.
    return [*changes, *(["grant"] if grant_items is not None else [])]
