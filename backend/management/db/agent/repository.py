# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging
from typing import List, Optional, Sequence, Tuple
from sqlalchemy import String, and_, cast, func, or_, text, tuple_, update
from sqlalchemy.orm import aliased

from infrastructure.rdb.agent_snapshot_records import read_child_agent_relations, resolve_child_agent_version
from permission.authorization.agent_debug import agent_grant_summary, replace_agent_grant
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.nl2agent_drafts import agent_draft_operation_lock as _shared_agent_draft_operation_lock
from infrastructure.rdb.orm import as_dict, filter_property
from management.db.models import AgentInfo, ToolInstance, AgentRelation, AgentVersion
from infrastructure.rdb.agent_snapshot_records import query_current_version_no
from management.db.tool.repository import query_tool_knowledge_references
from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from contracts.constants.environment import MAX_AGENTS_PER_TENANT
from permission.authorization import grant_storage
from permission.authorization.grants import ResourceType
from contracts.errors.exceptions import AgentNotFoundError, TenantResourceLimitError
from infrastructure.rdb.serialization import convert_list_to_string

logger = logging.getLogger("agent_db")


def agent_draft_operation_lock(agent_id: int, tenant_id: str, operation: str):
    return _shared_agent_draft_operation_lock(agent_id, tenant_id, operation, sessions=get_db_session)


def _enforce_tenant_agent_limit(session, tenant_id: str) -> None:
    """Serialize standard-Agent creation and enforce the tenant quota."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
        {"lock_key": f"tenant-agent-limit:{tenant_id}"},
    )
    agent_count = (
        session.query(AgentInfo.agent_id)
        .filter(
            AgentInfo.tenant_id == tenant_id,
            AgentInfo.version_no == 0,
            AgentInfo.delete_flag == "N",
            or_(
                AgentInfo.agent_origin == "USER",
                AgentInfo.agent_origin.is_(None),
            ),
        )
        .count()
    )
    if agent_count >= MAX_AGENTS_PER_TENANT:
        raise TenantResourceLimitError(
            f"Tenant agent limit reached: maximum {MAX_AGENTS_PER_TENANT} agents per tenant",
            resource="agents",
            scope="tenant",
            limit=MAX_AGENTS_PER_TENANT,
            current_count=agent_count,
        )


def search_agent_id_by_agent_name(agent_name: str, tenant_id: str, version_no: int = 0):
    """
    Search agent id by agent name.
    Default version_no=0 queries the draft version.

    Args:
        agent_name: Agent name
        tenant_id: Tenant ID
        version_no: Version number to filter. Default 0 = draft/editing state
    """
    with get_db_session() as session:
        agent = (
            session.query(AgentInfo)
            .filter(
                AgentInfo.name == agent_name,
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.version_no == version_no,
                AgentInfo.delete_flag != "Y",
            )
            .first()
        )
        if not agent:
            raise AgentNotFoundError("agent not found")
        return agent.agent_id


def find_agent_id_by_agent_name(agent_name: str, tenant_id: str, version_no: int = 0):
    """Return an Agent ID by name, or ``None`` when no Agent exists.

    This non-raising variant is intended for idempotent provisioning flows
    where a missing Agent is an expected branch, not an error condition.
    """
    with get_db_session() as session:
        agent = (
            session.query(AgentInfo)
            .filter(
                AgentInfo.name == agent_name,
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.version_no == version_no,
                AgentInfo.delete_flag != "Y",
            )
            .first()
        )
        return agent.agent_id if agent else None


def search_system_agent(
    tenant_id: str,
    system_key: str,
    version_no: int = 0,
) -> Optional[dict]:
    """Return one active platform-owned Agent for the tenant and key."""
    with get_db_session() as session:
        agent = (
            session.query(AgentInfo)
            .filter(
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.system_key == system_key,
                AgentInfo.agent_origin == "SYSTEM",
                AgentInfo.version_no == version_no,
                AgentInfo.delete_flag != "Y",
            )
            .first()
        )
        return as_dict(agent) if agent else None


def is_system_agent(agent_id: int, tenant_id: str) -> bool:
    """Return whether an Agent identity is owned and protected by the platform."""
    with get_db_session() as session:
        return (
            session.query(AgentInfo.agent_id)
            .filter(
                AgentInfo.agent_id == agent_id,
                or_(AgentInfo.tenant_id == tenant_id, AgentInfo.tenant_id == ASSET_OWNER_TENANT_ID),
                AgentInfo.agent_origin == "SYSTEM",
                AgentInfo.delete_flag != "Y",
            )
            .first()
            is not None
        )


def search_blank_sub_agent_by_main_agent_id(tenant_id: str, version_no: int = 0):
    """
    Search blank sub agent by main agent id.
    Default version_no=0 queries the draft version.

    Args:
        tenant_id: Tenant ID
        version_no: Version number to filter. Default 0 = draft/editing state
    """
    with get_db_session() as session:
        sub_agent = (
            session.query(AgentInfo)
            .filter(
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.version_no == version_no,
                AgentInfo.delete_flag != "Y",
                AgentInfo.enabled == False,
            )
            .first()
        )
        if sub_agent:
            return sub_agent.agent_id
        else:
            return None


def query_sub_agents_id_list(main_agent_id: int, tenant_id: str, version_no: int = 0):
    """
    Query the sub agent id list by main agent id.
    Default version_no=0 queries the draft version.

    Args:
        main_agent_id: Parent agent ID
        tenant_id: Tenant ID
        version_no: Version number to filter. Default 0 = draft/editing state
    """
    with get_db_session() as session:
        query = session.query(AgentRelation).filter(
            AgentRelation.parent_agent_id == main_agent_id,
            AgentRelation.tenant_id == tenant_id,
            AgentRelation.version_no == version_no,
            AgentRelation.delete_flag != "Y",
        )
        relations = query.all()
        return [relation.selected_agent_id for relation in relations]


def query_sub_agent_relations(main_agent_id: int, tenant_id: str, version_no: int = 0) -> List[dict]:
    return read_child_agent_relations(
        main_agent_id, tenant_id, version_no, relation=AgentRelation, sessions=get_db_session, serialize=as_dict,
    )


def resolve_sub_agent_version_no(
    selected_agent_id: int,
    selected_agent_version_no: Optional[int],
    tenant_id: str,
) -> int:
    return resolve_child_agent_version(
        selected_agent_id, selected_agent_version_no, tenant_id, current_version=query_current_version_no,
    )


def clear_agent_new_mark(agent_id: int, tenant_id: str, user_id: str, version_no: int = 0):
    """
    Clear the NEW mark for an agent.
    This clears the NEW mark for ALL versions of the agent, regardless of version_no parameter.

    Args:
        agent_id (int): Agent ID
        tenant_id (str): Tenant ID
        user_id (str): User ID (for audit purposes)
        version_no: Version number (kept for API compatibility, but always clears all versions)
    """
    with get_db_session() as session:
        # Clear NEW mark for ALL versions of this agent
        result = session.execute(
            update(AgentInfo)
            .where(AgentInfo.agent_id == agent_id, AgentInfo.tenant_id == tenant_id, AgentInfo.delete_flag == "N")
            .values(is_new=False, updated_by=user_id)
        )
        # return number of rows affected
        return result.rowcount


def mark_agents_as_new(agent_ids: list[int], tenant_id: str, user_id: str, version_no: int = 0):
    """
    Mark a list of agents as new.
    This marks ALL versions of the specified agents as new, regardless of version_no parameter.

    Args:
        agent_ids: List of Agent IDs
        tenant_id: Tenant ID
        user_id: User ID
        version_no: Version number (kept for API compatibility, but always marks all versions)
    """
    if not agent_ids:
        return
    with get_db_session() as session:
        session.execute(
            update(AgentInfo)
            .where(AgentInfo.agent_id.in_(agent_ids), AgentInfo.tenant_id == tenant_id, AgentInfo.delete_flag == "N")
            .values(is_new=True, updated_by=user_id)
        )


def create_agent(agent_info, tenant_id: str, user_id: str, *, grant_items=None):
    """
    Create a new agent in the database (draft version, version_no=0).
    :param agent_info: Dictionary containing agent information
    :param tenant_id:
    :param user_id:
    :param grant_items: Optional ``(group_id, action)`` pairs saved as the Agent's
        grants in the same transaction; ``None`` leaves the Agent without grants
    :return: Created agent object
    """
    info_with_metadata = dict(agent_info)
    if info_with_metadata.get("max_steps") is None:
        info_with_metadata["max_steps"] = 15
    if info_with_metadata.get("provide_run_summary") is None:
        info_with_metadata["provide_run_summary"] = False
    info_with_metadata.setdefault("is_main_agent", True)
    info_with_metadata.setdefault("verification_config", None)
    info_with_metadata.setdefault("context_policy", None)
    info_with_metadata.setdefault("model_params_override", None)
    info_with_metadata.setdefault("is_a2a", False)
    info_with_metadata.setdefault("enable_protocol_repair_retry", False)
    info_with_metadata.update(
        {
            "tenant_id": tenant_id,
            "version_no": 0,  # Default to draft version
            "created_by": user_id,
            "updated_by": user_id,
            "is_new": True,  # Mark new agents as new
        }
    )
    with get_db_session() as session:
        # System Agents are provisioned separately and are excluded by the
        # quota query above; ordinary Agent creation is serialized per tenant.
        if info_with_metadata.get("agent_origin", "USER") != "SYSTEM":
            _enforce_tenant_agent_limit(session, tenant_id)
        new_agent = AgentInfo(**filter_property(info_with_metadata, AgentInfo))
        new_agent.delete_flag = "N"
        # The group columns are only a summary; access comes from the grant rows.
        if grant_items is not None:
            new_agent.group_ids, new_agent.ingroup_permission = agent_grant_summary(grant_items)
        session.add(new_agent)
        session.flush()
        if grant_items is not None:
            replace_agent_grant(
                session, agent_id=new_agent.agent_id, tenant_id=tenant_id, actor_id=user_id, items=grant_items,
            )

        # Directly extract agent_id and return as dict
        result = {
            "agent_id": new_agent.agent_id,
            "tenant_id": new_agent.tenant_id,
            "name": new_agent.name,
            "system_key": getattr(new_agent, "system_key", None),
            "agent_origin": getattr(new_agent, "agent_origin", "USER"),
            "system_revision": getattr(new_agent, "system_revision", None),
            "display_name": new_agent.display_name,
            "description": new_agent.description,
            "author": new_agent.author,
            "max_steps": new_agent.max_steps,
            "prompt": new_agent.prompt,
            "parent_agent_id": new_agent.parent_agent_id,
            "enabled": new_agent.enabled,
            "is_main_agent": new_agent.is_main_agent,
            "provide_run_summary": new_agent.provide_run_summary,
            "allow_chat_metadata": bool(new_agent.allow_chat_metadata),
            "allow_mcp_header_passthrough": bool(
                getattr(new_agent, "allow_mcp_header_passthrough", False)
            ),
            "enable_memory": getattr(new_agent, "enable_memory", True),
            "enable_protocol_repair_retry": new_agent.enable_protocol_repair_retry,
            "business_description": new_agent.business_description,
            "business_logic_model_id": new_agent.business_logic_model_id,
            "business_logic_model_name": new_agent.business_logic_model_name,
            "group_ids": new_agent.group_ids,
            "is_new": new_agent.is_new,
            "enable_context_manager": new_agent.enable_context_manager,
            "is_a2a": getattr(new_agent, "is_a2a", False),
            "requested_output_tokens": new_agent.requested_output_tokens,
            "verification_config": new_agent.verification_config,
            "context_policy": getattr(new_agent, "context_policy", None),
            "model_params_override": getattr(new_agent, "model_params_override", None),
            "greeting_message": new_agent.greeting_message,
            "example_questions": new_agent.example_questions,
            "current_version_no": new_agent.current_version_no,
            "version_no": new_agent.version_no,
            "created_by": new_agent.created_by,
            "updated_by": new_agent.updated_by,
            "delete_flag": new_agent.delete_flag,
        }
        return result


def update_system_agent_revision(
    *,
    agent_id: int,
    tenant_id: str,
    system_revision: str,
    user_id: str,
) -> None:
    """Record the applied release revision on the protected system draft."""
    with get_db_session() as session:
        agent = (
            session.query(AgentInfo)
            .filter(
                AgentInfo.agent_id == agent_id,
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.version_no == 0,
                AgentInfo.agent_origin == "SYSTEM",
                AgentInfo.delete_flag != "Y",
            )
            .first()
        )
        if not agent:
            raise ValueError("System Agent draft not found")
        agent.system_revision = system_revision
        agent.updated_by = user_id


def update_agent(
    agent_id,
    agent_info,
    user_id,
    version_no: int = 0,
    allow_system: bool = False,
    *,
    grant_items=None,
):
    """
    Update an existing agent in the database.
    Default version_no=0 updates the draft version.

    Args:
        agent_id: ID of the agent to update
        agent_info: Dictionary containing updated agent information
        tenant_id: Tenant ID
        user_id: Optional user ID
        version_no: Version number to filter. Default 0 = draft/editing state
        grant_items: Optional ``(group_id, action)`` pairs that replace the
            Agent's grants in the same transaction; ``None`` leaves them untouched
    Returns:
        Updated agent object
    """
    with get_db_session() as session:
        # update ag_tenant_agent_t
        query = session.query(AgentInfo).filter(
            AgentInfo.agent_id == agent_id, AgentInfo.version_no == version_no, AgentInfo.delete_flag != "Y"
        )
        if grant_items is not None:
            # Lock the row before the grant lock, the order every Agent grant writer keeps.
            query = query.with_for_update()
        agent = query.first()
        if not agent:
            raise ValueError("ag_tenant_agent_t Agent not found")
        if getattr(agent, "agent_origin", "USER") == "SYSTEM" and not allow_system:
            raise ValueError("System Agent is managed by the platform")

        agent_data = dict(agent_info.__dict__)
        fields_set = getattr(agent_info, "model_fields_set", None)
        if fields_set is not None and "requested_output_tokens" not in fields_set:
            agent_data.pop("requested_output_tokens", None)

        for key, value in filter_property(agent_data, AgentInfo).items():
            if value is None and key != "requested_output_tokens":
                continue
            if key == "group_ids":
                value = convert_list_to_string(value)
            setattr(agent, key, value)
        agent.updated_by = user_id
        if grant_items is not None:
            agent.group_ids, agent.ingroup_permission = replace_agent_grant(
                session, agent_id=agent_id, tenant_id=agent.tenant_id, actor_id=user_id, items=grant_items,
            )


def update_agent_icon(agent_id: int, tenant_id: str, icon_url: str, user_id: str) -> None:
    """Update the icon URL on every active version of an agent."""
    with get_db_session() as session:
        result = session.execute(
            update(AgentInfo)
            .where(
                AgentInfo.agent_id == agent_id,
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.delete_flag == "N",
            )
            .values(icon_url=icon_url, updated_by=user_id)
        )
        if result.rowcount == 0:
            raise ValueError("ag_tenant_agent_t Agent not found")


def update_agent_display_name(agent_id: int, tenant_id: str, display_name: str, user_id: str) -> None:
    """Update the display name on every active version of an agent."""
    with get_db_session() as session:
        result = session.execute(
            update(AgentInfo)
            .where(
                AgentInfo.agent_id == agent_id,
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.delete_flag == "N",
            )
            .values(display_name=display_name, updated_by=user_id)
        )
        if result.rowcount == 0:
            raise ValueError("ag_tenant_agent_t Agent not found")


def query_agent_records_for_nl2agent(agent_id: int, tenant_id: str) -> list[dict]:
    """Return all tenant-owned records for NL2Agent draft validation.

    Deleted rows are intentionally included so the service can return a stable
    deleted-draft error without weakening the tenant boundary.
    """
    with get_db_session() as session:
        records = (
            session.query(AgentInfo)
            .filter(
                AgentInfo.agent_id == agent_id,
                AgentInfo.tenant_id == tenant_id,
            )
            .order_by(AgentInfo.version_no.asc())
            .all()
        )
        return [as_dict(record) for record in records]


def update_agent_draft_fields(
    agent_id: int,
    tenant_id: str,
    fields: dict,
    *,
    expected_fields: dict | None = None,
    grant_items=None,
) -> int:
    """Update only explicit AgentInfo draft fields within one tenant.

    ``grant_items`` also replaces the Agent's grants in the same transaction,
    but only once the row matched; the group columns then hold the summary.
    """
    if not fields:
        return 0

    values = filter_property(fields, AgentInfo)
    if grant_items is not None:
        values.update(zip(("group_ids", "ingroup_permission"), agent_grant_summary(grant_items)))
    with get_db_session() as session:
        result = session.execute(
            update(AgentInfo)
            .where(
                AgentInfo.agent_id == agent_id,
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.version_no == 0,
                AgentInfo.delete_flag != "Y",
                *(getattr(AgentInfo, key) == value for key, value in (expected_fields or {}).items()),
            )
            .values(**values)
        )
        if result.rowcount == 1 and grant_items is not None:
            # The row lock is held first, the same order every Agent grant writer keeps.
            replace_agent_grant(
                session, agent_id=agent_id, tenant_id=tenant_id,
                actor_id=fields.get("updated_by") or "", items=grant_items,
            )
        return result.rowcount


def delete_agent_by_id(agent_id, tenant_id: str, user_id: str, *, protect_published_references: bool = False):
    """
    Delete an agent in the database (all versions).
    :param agent_id: ID of the agent to delete
    :param tenant_id: Tenant ID for filtering, mandatory
    :param user_id: Optional user ID for filtering
    :return: None
    """
    from sqlalchemy import update as sqlalchemy_update
    from management.db.agent.version import lock_agent_versions, reject_collaborator_references

    with get_db_session() as session:
        if protect_published_references:
            lock_agent_versions(session, agent_id, tenant_id, 0)
            lock_agent_versions(session, agent_id, tenant_id, None)
            reject_collaborator_references(session, agent_id, tenant_id, user_id)
        # Soft delete all agent versions (version_no >= 0)
        session.execute(
            sqlalchemy_update(AgentInfo)
            .where(AgentInfo.agent_id == agent_id, AgentInfo.tenant_id == tenant_id)
            .values(delete_flag="Y", updated_by=user_id)
        )
        # The Agent's grants end with it.
        grant_storage.delete(
            session, tenant_id=tenant_id, resource_type=ResourceType.AGENT, resource_id=str(agent_id),
            actor_id=user_id,
        )
        # Soft delete all tool instances (all versions)
        session.execute(
            sqlalchemy_update(ToolInstance)
            .where(ToolInstance.agent_id == agent_id, ToolInstance.tenant_id == tenant_id)
            .values(delete_flag="Y", updated_by=user_id)
        )


def query_all_agent_info_by_tenant_id(tenant_id: str, version_no: int = 0):
    """
    Query all agent info by tenant id.
    Default version_no=0 queries all draft versions.

    Args:
        tenant_id: Tenant ID
        version_no: Version number to filter. Default 0 = draft/editing state
    """
    with get_db_session() as session:
        agents = (
            session.query(AgentInfo)
            .filter(AgentInfo.tenant_id == tenant_id, AgentInfo.version_no == version_no, AgentInfo.delete_flag != "Y")
            .order_by(AgentInfo.create_time.desc())
            .all()
        )
        return [as_dict(agent) for agent in agents]


def query_agent_list_candidates_by_tenant_id(
    tenant_id: str, *, include_description: bool = False, include_disabled: bool = False,
) -> list[dict]:
    """Load list candidates, optionally including disabled Agents for inventory reads."""
    columns = [
        AgentInfo.agent_id,
        AgentInfo.tenant_id,
        AgentInfo.name,
        AgentInfo.display_name,
        AgentInfo.created_by,
        AgentInfo.create_time,
        AgentInfo.group_ids,
        AgentInfo.ingroup_permission,
        AgentInfo.current_version_no,
    ]
    if include_disabled:
        columns.append(AgentInfo.enabled)
    if include_description:
        columns.append(AgentInfo.description)
    conditions = [
        AgentInfo.tenant_id == tenant_id,
        AgentInfo.version_no == 0,
        AgentInfo.delete_flag != "Y",
    ]
    if not include_disabled:
        conditions.append(AgentInfo.enabled.is_(True))
    conditions.extend([
        or_(AgentInfo.agent_origin.is_(None), AgentInfo.agent_origin != "SYSTEM"),
        or_(AgentInfo.system_key.is_(None), AgentInfo.system_key == ""),
    ])
    with get_db_session() as session:
        rows = (
            session.query(*columns)
            .filter(*conditions)
            .order_by(AgentInfo.create_time.desc(), AgentInfo.agent_id.desc())
            .all()
        )
        return [dict(row._mapping) for row in rows]


def query_agent_info_by_ids(tenant_id: str, agent_ids: list[int]) -> list[dict]:
    """Load complete draft records for one already-authorized agent page."""
    if not agent_ids:
        return []
    with get_db_session() as session:
        agents = (
            session.query(AgentInfo)
            .filter(
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.version_no == 0,
                AgentInfo.delete_flag != "Y",
                AgentInfo.agent_id.in_(agent_ids),
            )
            .all()
        )
        return [as_dict(agent) for agent in agents]


def query_published_discovery_candidates(tenant_id: str) -> list[dict]:
    """Read visibility and version pointers without loading draft configuration.

    ``tenant_id`` and ``created_by`` travel with every row: the Agent grant
    resolver reads the grants of a row under the tenant it names.
    """
    with get_db_session() as session:
        rows = (
            session.query(
                AgentInfo.agent_id, AgentInfo.tenant_id, AgentInfo.created_by, AgentInfo.group_ids,
                AgentInfo.enabled, AgentInfo.current_version_no,
            )
            .filter(
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.version_no == 0,
                AgentInfo.delete_flag != "Y",
                AgentInfo.enabled.is_(True),
                AgentInfo.current_version_no > 0,
                or_(AgentInfo.agent_origin.is_(None), AgentInfo.agent_origin != "SYSTEM"),
                or_(AgentInfo.system_key.is_(None), AgentInfo.system_key == ""),
            )
            .order_by(AgentInfo.create_time.desc(), AgentInfo.agent_id.desc())
            .all()
        )
        return [dict(row._mapping) for row in rows]


def batch_search_agent_display_names(agent_ids: List[int], tenant_id: str) -> dict:
    """
    Batch query agent display names by agent IDs.
    Returns a dict mapping agent_id -> display_name (falls back to name).

    Args:
        agent_ids: List of agent IDs to query
        tenant_id: Tenant ID
    """
    if not agent_ids:
        return {}
    with get_db_session() as session:
        agents = (
            session.query(AgentInfo.agent_id, AgentInfo.display_name, AgentInfo.name)
            .filter(
                AgentInfo.agent_id.in_(agent_ids),
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.version_no == 0,
                AgentInfo.delete_flag != "Y",
            )
            .all()
        )
        return {a.agent_id: (a.display_name or a.name) for a in agents}


def batch_get_agent_version_main_flags(
    agent_versions: Sequence[Tuple[int, int]],
) -> dict:
    """
    Batch query the main-agent flag for specific agent versions.

    Returns a dict mapping ``(agent_id, version_no)`` -> is_main_agent.  The
    repository listing freezes the published version number, so callers must
    resolve the flag on that version row instead of the editable draft
    (``version_no = 0``), which can change independently of the published copy.

    Agent IDs are globally unique, so no tenant filter is applied; this lets the
    lookup resolve both caller-tenant listings and official listings published
    under the system tenant.

    Args:
        agent_versions: (agent_id, version_no) pairs to resolve
    """
    unique_pairs = {
        (int(agent_id), int(version_no))
        for agent_id, version_no in agent_versions
        if agent_id is not None and version_no is not None
    }
    if not unique_pairs:
        return {}
    with get_db_session() as session:
        agents = (
            session.query(
                AgentInfo.agent_id,
                AgentInfo.version_no,
                AgentInfo.is_main_agent,
            )
            .filter(
                tuple_(AgentInfo.agent_id, AgentInfo.version_no).in_(
                    list(unique_pairs)
                ),
                AgentInfo.delete_flag != "Y",
            )
            .all()
        )
        return {
            (agent.agent_id, agent.version_no): agent.is_main_agent
            for agent in agents
        }


def _ensure_system_relation_mutation_allowed(
    parent_agent_id: int,
    tenant_id: str,
    allow_system: bool,
) -> None:
    """Reject ordinary relation writes targeting a platform Agent."""
    if not allow_system and is_system_agent(parent_agent_id, tenant_id) is True:
        raise ValueError("System Agent is managed by the platform")


def insert_related_agent(
    parent_agent_id: int,
    child_agent_id: int,
    tenant_id: str,
    user_id: str,
    version_no: int = 0,
    selected_agent_version_no: Optional[int] = None,
    allow_system: bool = False,
) -> bool:
    """
    Insert a related agent.
    Default version_no=0 creates the draft version.

    Args:
        parent_agent_id: Parent agent ID
        child_agent_id: Child agent ID
        tenant_id: Tenant ID
        user_id: User ID
        version_no: Parent agent version number. Default 0 = draft/editing state
        selected_agent_version_no: Pinned child version. None selects its current published version.
    """
    _ensure_system_relation_mutation_allowed(parent_agent_id, tenant_id, allow_system)
    from management.db.agent.version import lock_agent_versions, require_collaborator_snapshots
    from infrastructure.rdb.agent_snapshot_records import query_current_version_no

    try:
        relation_info = {
            "parent_agent_id": parent_agent_id,
            "selected_agent_id": child_agent_id,
            "tenant_id": tenant_id,
            "version_no": version_no,
            "selected_agent_version_no": selected_agent_version_no,
            "created_by": user_id,
            "updated_by": user_id,
        }
        with get_db_session() as session:
            if not lock_agent_versions(session, parent_agent_id, tenant_id, version_no):
                return False
            if selected_agent_version_no is None:
                relation_info["selected_agent_version_no"] = query_current_version_no(
                    child_agent_id, tenant_id, db_session=session,
                )
            require_collaborator_snapshots(session, tenant_id, [relation_info])
            new_relation = AgentRelation(**filter_property(relation_info, AgentRelation))
            session.add(new_relation)
            session.flush()
            return True
    except Exception as e:
        logger.error(f"Failed to insert related agent: {str(e)}")
        return False


def delete_related_agent(
    parent_agent_id: int,
    child_agent_id: int,
    tenant_id: str,
    user_id: str,
    version_no: int = 0,
    allow_system: bool = False,
) -> bool:
    """
    Delete a related agent.
    Default version_no=0 deletes the draft version.

    Args:
        parent_agent_id: Parent agent ID
        child_agent_id: Child agent ID
        tenant_id: Tenant ID
        user_id: User ID
        version_no: Version number to filter. Default 0 = draft/editing state
    """
    _ensure_system_relation_mutation_allowed(parent_agent_id, tenant_id, allow_system)
    try:
        with get_db_session() as session:
            session.query(AgentRelation).filter(
                AgentRelation.parent_agent_id == parent_agent_id,
                AgentRelation.selected_agent_id == child_agent_id,
                AgentRelation.tenant_id == tenant_id,
                AgentRelation.version_no == version_no,
            ).update({AgentRelation.delete_flag: "Y", "updated_by": user_id})
            return True
    except Exception as e:
        logger.error(f"Failed to delete related agent: {str(e)}")
        return False


def _parse_related_agents(related_agents: Optional[List[dict]]) -> tuple:
    """Extract agent_id set and version_map from related_agents list."""
    new_related_ids: set = set()
    version_map: dict = {}
    if not related_agents:
        return new_related_ids, version_map
    for rel in related_agents:
        agent_id = rel.get("agent_id")
        if agent_id is None:
            continue
        new_related_ids.add(agent_id)
        version_no_val = rel.get("version_no")
        if version_no_val is not None:
            version_map[agent_id] = version_no_val
    return new_related_ids, version_map


def _add_new_relations(session, parent_agent_id, tenant_id, user_id, version_no, ids_to_add, version_map):
    """Insert new agent relations into the database."""
    for child_agent_id in ids_to_add:
        relation_info = {
            "parent_agent_id": parent_agent_id,
            "selected_agent_id": child_agent_id,
            "tenant_id": tenant_id,
            "version_no": version_no,
            "created_by": user_id,
            "updated_by": user_id,
        }
        if child_agent_id in version_map:
            relation_info["selected_agent_version_no"] = version_map[child_agent_id]
        new_relation = AgentRelation(**filter_property(relation_info, AgentRelation))
        session.add(new_relation)


def _update_existing_relations(current_relations, ids_to_update, version_map, user_id):
    """Update version_no for existing relations."""
    if not ids_to_update or not version_map:
        return
    for rel in current_relations:
        if rel.selected_agent_id not in ids_to_update:
            continue
        new_version_no = version_map.get(rel.selected_agent_id)
        if new_version_no is not None:
            rel.selected_agent_version_no = new_version_no
            rel.updated_by = user_id


def update_related_agents(
    parent_agent_id: int,
    tenant_id: str,
    user_id: str,
    related_agents: Optional[List[dict]] = None,
    version_no: int = 0,
    allow_system: bool = False,
    *,
    expected_relations: dict[int, int | None] | None = None,
    require_current_targets: bool = False,
):
    """
    Update related agents for a parent agent by replacing all existing relations.
    Default version_no=0 updates the draft version.

    This function handles both creation and deletion of relations in a single transaction.
    related_agents is the single source of truth: each item has 'agent_id' and optional 'version_no'.

    Args:
        parent_agent_id: ID of the parent agent
        tenant_id: Tenant ID
        user_id: User ID for audit trail
        related_agents: List of dicts with 'agent_id' and optional 'version_no' keys
        version_no: Version number to filter. Default 0 = draft/editing state
    """
    _ensure_system_relation_mutation_allowed(parent_agent_id, tenant_id, allow_system)
    from contracts.errors.exceptions import AgentRelationConflict, AgentRelationValidationError
    from infrastructure.rdb.agent_snapshot_records import query_current_version_no
    from management.db.agent.version import require_collaborator_snapshots

    new_related_ids, version_map = _parse_related_agents(related_agents)

    with get_db_session() as session:
        parent = session.query(AgentInfo.agent_id).filter(
            AgentInfo.agent_id == parent_agent_id,
            AgentInfo.tenant_id == tenant_id,
            AgentInfo.version_no == version_no,
            AgentInfo.delete_flag != "Y",
        ).with_for_update().first()
        current_relations = (
            session.query(AgentRelation)
            .filter(
                AgentRelation.parent_agent_id == parent_agent_id,
                AgentRelation.tenant_id == tenant_id,
                AgentRelation.version_no == version_no,
                AgentRelation.delete_flag != "Y",
            )
            .all()
        )

        persisted = {rel.selected_agent_id: rel.selected_agent_version_no for rel in current_relations}
        current_related_ids = set(persisted)
        if expected_relations is not None:
            if parent is None:
                return False
            if expected_relations != persisted:
                if {child_id: version_map.get(child_id) for child_id in new_related_ids} == persisted:
                    return True
                return False
        else:
            # ID-only requests preserve stored pins and resolve newly selected or unpinned children.
            for child_id in sorted(new_related_ids - version_map.keys()):
                target = persisted.get(child_id)
                if target is None:
                    target = query_current_version_no(child_id, tenant_id, db_session=session)
                    if not target or target <= 0:
                        raise AgentRelationValidationError(f"Sub-agent {child_id} has no published version")
                version_map[child_id] = target

        changed = {
            child_id: version_map.get(child_id)
            for child_id in new_related_ids
            if child_id not in persisted or version_map.get(child_id) != persisted[child_id]
        }
        if parent is None and changed:
            raise AgentRelationValidationError("Parent Agent version is unavailable")
        if require_current_targets:
            for child_id, target in sorted(changed.items()):
                child = session.query(AgentInfo).filter(
                    AgentInfo.agent_id == child_id,
                    AgentInfo.tenant_id.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
                    AgentInfo.version_no == 0,
                    AgentInfo.delete_flag == "N",
                ).with_for_update(read=True).first()
                if child is None or not target or child.current_version_no != target:
                    raise AgentRelationConflict("collaborator_version_changed", [{"agent_id": child_id}])
        try:
            require_collaborator_snapshots(session, tenant_id, [
                {"selected_agent_id": child_id, "selected_agent_version_no": target}
                for child_id, target in changed.items()
            ])
        except ValueError as exc:
            if require_current_targets:
                raise AgentRelationConflict("collaborator_version_changed") from exc
            raise AgentRelationValidationError(str(exc)) from exc

        ids_to_delete = current_related_ids - new_related_ids
        ids_to_add = new_related_ids - current_related_ids
        ids_to_update = current_related_ids & new_related_ids

        if ids_to_delete:
            session.query(AgentRelation).filter(
                AgentRelation.parent_agent_id == parent_agent_id,
                AgentRelation.selected_agent_id.in_(ids_to_delete),
                AgentRelation.tenant_id == tenant_id,
                AgentRelation.version_no == version_no,
            ).update({AgentRelation.delete_flag: "Y", "updated_by": user_id}, synchronize_session=False)

        _add_new_relations(session, parent_agent_id, tenant_id, user_id, version_no, ids_to_add, version_map)

        _update_existing_relations(current_relations, ids_to_update, version_map, user_id)
    if expected_relations is not None:
        return True


def delete_agent_relationship(
    agent_id: int,
    tenant_id: str,
    user_id: str,
    version_no: int = 0,
    allow_system: bool = False,
):
    """
    Delete all relationships for an agent.
    Default version_no=0 deletes the draft version.

    Args:
        agent_id: Agent ID
        tenant_id: Tenant ID
        user_id: User ID
        version_no: Version number to filter. Default 0 = draft/editing state
    """
    _ensure_system_relation_mutation_allowed(agent_id, tenant_id, allow_system)
    with get_db_session() as session:
        session.query(AgentRelation).filter(
            AgentRelation.parent_agent_id == agent_id,
            AgentRelation.tenant_id == tenant_id,
            AgentRelation.version_no == version_no,
        ).update({AgentRelation.delete_flag: "Y", "updated_by": user_id})
        session.query(AgentRelation).filter(
            AgentRelation.selected_agent_id == agent_id,
            AgentRelation.tenant_id == tenant_id,
            AgentRelation.version_no == version_no
        ).update(
            {AgentRelation.delete_flag: 'Y', 'updated_by': user_id})


def query_knowledge_binding_agents(
    *, tenant_id: str, index_names: Sequence[str] = (), kds_ids: Sequence[str] = (),
) -> list[dict]:
    """Return the names of bound agents whose draft and referenced version exist."""
    with get_db_session() as session:
        bindings = []
        for param_name, ids in (("index_names", index_names), ("kds_list", kds_ids)):
            if ids:
                bindings.extend(query_tool_knowledge_references(session, param_name, set(ids)))
        if not bindings:
            return []

        snapshot = aliased(AgentInfo)
        display_name = func.coalesce(
            func.nullif(AgentInfo.display_name, ""), func.nullif(AgentInfo.name, ""),
            cast(AgentInfo.agent_id, String),
        ).label("display_name")
        rows = (
            session.query(AgentInfo.agent_id, display_name)
            .join(snapshot, and_(
                snapshot.agent_id == AgentInfo.agent_id,
                tuple_(snapshot.agent_id, snapshot.version_no).in_(
                    [(row["agent_id"], row["version_no"]) for row in bindings]
                ),
                snapshot.delete_flag != "Y",
            ))
            .outerjoin(AgentVersion, and_(
                AgentVersion.agent_id == snapshot.agent_id,
                AgentVersion.version_no == snapshot.version_no,
                AgentVersion.delete_flag != "Y",
            ))
            .filter(
                AgentInfo.tenant_id.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
                AgentInfo.version_no == 0,
                AgentInfo.delete_flag != "Y",
                or_(snapshot.version_no == 0, AgentVersion.id.isnot(None)),
            )
            .distinct()
            .order_by(display_name, AgentInfo.agent_id)
            .all()
        )
        return [dict(row._mapping) for row in rows]
