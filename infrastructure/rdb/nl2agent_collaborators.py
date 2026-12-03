# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve and persist Creator collaboration relations against the tenant's draft graph."""

from collections import defaultdict, deque

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from sqlalchemy import func, select, text

from infrastructure.nl2agent_configuration_fields import ConfigurationError, group_ids
from infrastructure.rdb.agent_record import AgentInfo, AgentRelation, AgentVersion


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


def _visible_candidates(session, tenant_id, user_id, agent_id, groups, elevated):
    return [
        row for row in session.scalars(select(AgentInfo).where(
            AgentInfo.agent_id != agent_id, AgentInfo.tenant_id == tenant_id,
            AgentInfo.version_no == 0, AgentInfo.delete_flag != "Y",
            AgentInfo.agent_origin.is_distinct_from("SYSTEM"),
        ).order_by(AgentInfo.create_time.desc()))
        if elevated or row.created_by == user_id or (
            row.ingroup_permission in {"READ_ONLY", "EDIT"} and groups.intersection(group_ids(row.group_ids))
        )
    ]


def read_creator_collaborators(session, tenant_id, user_id, agent_id, groups, elevated):
    candidates = _visible_candidates(session, tenant_id, user_id, agent_id, groups, elevated)
    versions = defaultdict(list)
    if candidates:
        for key, version in session.execute(select(AgentVersion.agent_id, AgentVersion.version_no).where(
            AgentVersion.agent_id.in_([row.agent_id for row in candidates]), AgentVersion.tenant_id == tenant_id,
            AgentVersion.version_no != 0, AgentVersion.delete_flag == "N",
        ).order_by(AgentVersion.version_no.desc())):
            versions[key].append(version)

    return {
        "related_agents": [
            {"agent_id": row.selected_agent_id, "version_no": row.selected_agent_version_no}
            for row in _relations(session, tenant_id, agent_id)
        ],
        "options": [
            {"agent_id": row.agent_id, "name": row.display_name or row.name, "versions": [0, *versions[row.agent_id]]}
            for row in candidates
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


def save_creator_collaborators(session, tenant_id, user_id, agent_id, groups, elevated, patch):
    additions = {row["agent_id"]: row.get("version_no") for row in patch.get("add", [])}
    removals = set(patch.get("remove", []))
    if (not additions and not removals) or len(additions) != len(patch.get("add", [])) or additions.keys() & removals:
        raise ConfigurationError("invalid_collaborators")
    visible = {row.agent_id for row in _visible_candidates(session, tenant_id, user_id, agent_id, groups, elevated)}
    if not additions.keys() <= visible:
        raise ConfigurationError("invalid_collaborators")

    rows = _relations(session, tenant_id, agent_id)
    current = {row.selected_agent_id: row.selected_agent_version_no for row in rows}
    desired = {key: pin for key, pin in current.items() if key not in removals}
    for key, pin in additions.items():
        desired[key] = current.get(key) if pin is None else pin
    _validate_graph(session, tenant_id, agent_id, desired)

    for row in rows:
        child_id = row.selected_agent_id
        if child_id in removals:
            row.delete_flag = "Y"
        elif row.selected_agent_version_no != desired[child_id]:
            row.selected_agent_version_no = desired[child_id]
        else:
            continue
        row.updated_by = user_id
        row.update_time = func.now()
    for child_id in desired.keys() - current.keys():
        session.add(AgentRelation(
            tenant_id=tenant_id, parent_agent_id=agent_id, selected_agent_id=child_id,
            selected_agent_version_no=desired[child_id], version_no=0, created_by=user_id, updated_by=user_id,
        ))
    return ["related_agents"]
