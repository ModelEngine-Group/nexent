# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve and persist Creator collaboration relations against the tenant's draft graph."""

from collections import deque

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from sqlalchemy import func, select, text

from permission.authorization.agent_debug import resolve_agent_grants
from tools.nl2agent.configuration_fields import ConfigurationError
from infrastructure.rdb.agent_record import AgentInfo, AgentRelation
from infrastructure.rdb.orm import as_dict


def lock_creator_relation_graph(session, tenant_id):
    """Serialize graph validation and draft relation writes within this tenant."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"creator-agent-relations:{tenant_id}"},
    )


def _relations(session, tenant_id, agent_id, version_no=0):
    return list(session.scalars(select(AgentRelation).where(
        AgentRelation.parent_agent_id == agent_id, AgentRelation.tenant_id == tenant_id,
        AgentRelation.version_no == version_no, AgentRelation.delete_flag != "Y",
    )))


def _visible_candidates(session, tenant_id, user_id, agent_id, role):
    """Return the tenant's other non-built-in drafts the caller may see, by grant."""
    rows = list(session.scalars(select(AgentInfo).where(
        AgentInfo.agent_id != agent_id, AgentInfo.tenant_id == tenant_id,
        AgentInfo.version_no == 0, AgentInfo.delete_flag != "Y",
        AgentInfo.agent_origin.is_distinct_from("SYSTEM"),
    ).order_by(AgentInfo.create_time.desc())))
    grants = resolve_agent_grants([as_dict(row) for row in rows], user_id=user_id, user_role=role, session=session)
    return [row for row in rows if grants.get(row.agent_id) is not None]


def read_creator_collaborators(session, tenant_id, user_id, agent_id, role):
    candidates = _visible_candidates(session, tenant_id, user_id, agent_id, role)
    return {
        "related_agents": [
            {"agent_id": row.selected_agent_id, "version_no": row.selected_agent_version_no}
            for row in _relations(session, tenant_id, agent_id)
        ],
        "options": [
            {"agent_id": row.agent_id, "name": row.display_name or row.name, "versions": [row.current_version_no]}
            for row in candidates if (row.current_version_no or 0) > 0
        ],
    }


def _validate_graph(session, tenant_id, parent_id, links):
    owner_ids = (tenant_id, ASSET_OWNER_TENANT_ID)
    _missing = object()
    effective = {}

    def resolve(agent_id, pin):
        key = (agent_id, pin)
        if key not in effective:
            record = session.execute(select(AgentInfo.current_version_no).where(
                AgentInfo.agent_id == agent_id, AgentInfo.tenant_id.in_(owner_ids),
                AgentInfo.version_no == (pin or 0), AgentInfo.delete_flag != "Y",
            )).first()
            if record is None:
                effective[key] = _missing
            elif pin is not None:
                effective[key] = pin
            else:
                effective[key] = resolve(agent_id, record[0]) if record[0] else 0
        return effective[key]

    for child_id, pin in links.items():
        if resolve(child_id, pin) is _missing:
            raise ConfigurationError("invalid_configuration")
    queue = deque(links.items())
    seen = set()
    while queue:
        child_id, pin = queue.popleft()
        if child_id == parent_id:
            raise ConfigurationError("invalid_configuration")
        version = resolve(child_id, pin)
        identity = (child_id, version)
        if version is _missing or identity in seen:
            continue
        seen.add(identity)
        queue.extend(
            (row.selected_agent_id, row.selected_agent_version_no)
            for row in _relations(session, tenant_id, child_id, version)
        )


def save_creator_collaborators(session, tenant_id, user_id, agent_id, role, patch):
    additions = {row["agent_id"]: row.get("version_no") for row in patch.get("add", [])}
    removals = set(patch.get("remove", []))
    if (not additions and not removals) or len(additions) != len(patch.get("add", [])) or additions.keys() & removals:
        raise ConfigurationError("invalid_collaborators")
    if additions:
        visible = {row.agent_id: row.current_version_no
                   for row in _visible_candidates(session, tenant_id, user_id, agent_id, role)}
        if not additions.keys() <= visible.keys():
            raise ConfigurationError("invalid_collaborators")

    rows = _relations(session, tenant_id, agent_id)
    current = {row.selected_agent_id: row.selected_agent_version_no for row in rows}
    new_pins = {}
    for key, pin in sorted(additions.items()):
        if key in current:
            if pin is not None and (pin <= 0 or pin != current[key]):
                raise ConfigurationError("invalid_collaborators")
            continue
        version = visible[key]
        if (version or 0) <= 0 or pin not in (None, version):
            raise ConfigurationError("invalid_collaborators")
        locked_version = session.scalar(select(AgentInfo.current_version_no).where(
            AgentInfo.agent_id == key, AgentInfo.tenant_id == tenant_id,
            AgentInfo.version_no == 0, AgentInfo.delete_flag == "N",
        ).with_for_update(read=True))
        if locked_version != version:
            raise ConfigurationError("configuration_changed")
        snapshot = session.scalar(select(AgentInfo.agent_id).where(
            AgentInfo.agent_id == key, AgentInfo.tenant_id == tenant_id,
            AgentInfo.version_no == version, AgentInfo.delete_flag == "N",
        ).with_for_update(read=True))
        if snapshot is None:
            raise ConfigurationError("configuration_changed")
        new_pins[key] = version
    _validate_graph(session, tenant_id, agent_id, new_pins)

    for row in rows:
        if row.selected_agent_id in removals:
            row.delete_flag = "Y"
            row.updated_by = user_id
            row.update_time = func.now()
    for child_id, version in new_pins.items():
        session.add(AgentRelation(
            tenant_id=tenant_id, parent_agent_id=agent_id, selected_agent_id=child_id,
            selected_agent_version_no=version, version_no=0, created_by=user_id, updated_by=user_id,
        ))
    return ["related_agents"]
