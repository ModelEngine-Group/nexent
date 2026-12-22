# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contracts.constants.constants import SOURCE_TYPE_NORMAL, SOURCE_TYPE_ROLLBACK, STATUS_ARCHIVED, STATUS_DISABLED, STATUS_RELEASED
import logging
from typing import Dict, List, Optional, Tuple
from sqlalchemy import and_, or_, select, insert, update, delete, func, tuple_
from sqlalchemy.orm import aliased

from infrastructure.rdb.agent_snapshot_records import query_current_version_no as query_current_version_no
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.orm import as_dict
from management.db.models import AgentInfo, ToolInstance, AgentRelation, AgentVersion, SkillInstance
from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from contracts.errors.exceptions import AgentRelationConflict

logger = logging.getLogger("agent_version_db")


def lock_agent_versions(session, agent_id: int, tenant_id: str, version_no: int | None):
    """Serialize publication and deletion using the owned AgentInfo rows."""
    query = session.query(AgentInfo).filter(
        AgentInfo.agent_id == agent_id,
        AgentInfo.tenant_id == tenant_id,
        AgentInfo.delete_flag == "N",
    )
    if version_no is not None:
        query = query.filter(AgentInfo.version_no == version_no)
    return query.order_by(AgentInfo.version_no).with_for_update().all()


def require_collaborator_snapshots(session, tenant_id: str, relations: list[dict]):
    """Keep selected snapshots available until the relationship transaction commits."""
    targets = sorted({(row["selected_agent_id"], row.get("selected_agent_version_no") or 0)
                      for row in relations})
    for agent_id, version_no in targets:
        if version_no <= 0:
            raise ValueError(f"Sub-agent {agent_id} has no pinned published version")
        snapshot = session.query(AgentInfo).filter(
            AgentInfo.agent_id == agent_id,
            AgentInfo.tenant_id.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
            AgentInfo.version_no == version_no,
            AgentInfo.delete_flag == "N",
        ).with_for_update(read=True).first()
        if snapshot is None:
            raise ValueError(f"Sub-agent {agent_id} version {version_no} is unavailable")


def pin_unversioned_draft_collaborators(session, agent_id, tenant_id, user_id, relations):
    """Resolve legacy NULL bindings under the caller's parent draft lock."""
    for relation in relations:
        if relation.get("selected_agent_version_no") is not None:
            continue
        child_id = relation["selected_agent_id"]
        target = query_current_version_no(child_id, tenant_id, db_session=session)
        if not target or target <= 0:
            raise ValueError(f"Sub-agent {child_id} has no published version")
        session.query(AgentRelation).filter(
            AgentRelation.parent_agent_id == agent_id,
            AgentRelation.tenant_id == tenant_id,
            AgentRelation.version_no == 0,
            AgentRelation.selected_agent_id == child_id,
            AgentRelation.selected_agent_version_no.is_(None),
            AgentRelation.delete_flag == "N",
        ).update({"selected_agent_version_no": target, "updated_by": user_id})
        relation["selected_agent_version_no"] = target


def reject_collaborator_references(
    session, agent_id: int, tenant_id: str, user_id: str, version_no: int | None = None,
):
    parent = aliased(AgentInfo)
    query = session.query(parent).join(AgentRelation, and_(
        parent.agent_id == AgentRelation.parent_agent_id,
        parent.tenant_id == AgentRelation.tenant_id,
        parent.version_no == AgentRelation.version_no,
    )).filter(
        AgentRelation.selected_agent_id == agent_id,
        AgentRelation.delete_flag == "N",
        or_(parent.version_no > 0, AgentRelation.selected_agent_version_no > 0),
        parent.delete_flag == "N",
    )
    if tenant_id != ASSET_OWNER_TENANT_ID:
        query = query.filter(parent.tenant_id == tenant_id)
    if version_no is not None:
        query = query.filter(AgentRelation.selected_agent_version_no == version_no)
    else:
        query = query.filter(parent.agent_id != agent_id)
    parents = query.order_by(parent.agent_id, parent.version_no).all()
    if parents:
        references = [
            {"agent_id": row.agent_id, "version_no": row.version_no,
             "display_name": row.display_name}
            for row in parents if row.tenant_id == tenant_id and row.created_by == user_id
        ]
        raise AgentRelationConflict("agent_version_in_use", references)

# Version source types

# Version statuses


def search_version_by_version_no(
    agent_id: int,
    tenant_id: str,
    version_no: int,
    *,
    db_session=None,
) -> Optional[dict]:
    """
    Search version metadata by version_no
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        version = (
            session.query(AgentVersion)
            .filter(
                AgentVersion.agent_id == agent_id,
                AgentVersion.tenant_id == tenant_id,
                AgentVersion.version_no == version_no,
                AgentVersion.delete_flag == "N",
            )
            .first()
        )
        return as_dict(version) if version else None


def batch_search_version_names(
    agent_ids: List[int],
    tenant_id: str,
    version_nos: List[int],
) -> List[dict]:
    """
    Batch query version names for multiple (agent_id, version_no) pairs.

    Returns version names and creation times for the requested agent versions.
    """
    if not agent_ids or not version_nos:
        return []

    with get_db_session() as session:
        versions = (
            session.query(AgentVersion)
            .filter(
                AgentVersion.agent_id.in_(agent_ids),
                AgentVersion.version_no.in_(version_nos),
                AgentVersion.tenant_id.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
                AgentVersion.delete_flag == "N",
            )
            .all()
        )

        result = []
        for v in versions:
            result.append(
                {
                    "agent_id": v.agent_id,
                    "version_no": v.version_no,
                    "version_name": v.version_name,
                    "create_time": v.create_time,
                }
            )
        return result


def search_version_by_id(
    version_id: int,
    tenant_id: str,
) -> Optional[dict]:
    """
    Search version metadata by id
    """
    with get_db_session() as session:
        version = (
            session.query(AgentVersion)
            .filter(
                AgentVersion.id == version_id,
                AgentVersion.tenant_id == tenant_id,
                AgentVersion.delete_flag == "N",
            )
            .first()
        )
        return as_dict(version) if version else None


def query_version_labels(versions: Dict[int, int], tenant_id: str) -> dict:
    """Read only current version labels for the existing optional list metadata."""
    if not versions:
        return {}
    from sqlalchemy import tuple_

    with get_db_session() as session:
        rows = session.query(AgentVersion.agent_id, AgentVersion.version_name).filter(
            tuple_(AgentVersion.agent_id, AgentVersion.version_no).in_(list(versions.items())),
            AgentVersion.tenant_id == tenant_id, AgentVersion.delete_flag == "N",
        ).all()
        return dict(rows)


def query_version_lists(
    agent_ids: List[int], tenant_id: str, *, numbers_only: bool = False,
) -> Dict[int, List[dict]]:
    """Read version metadata once for all visible published Agents."""
    if not agent_ids:
        return {}
    with get_db_session() as session:
        query = (
            session.query(AgentVersion.agent_id, AgentVersion.version_no)
            if numbers_only else session.query(AgentVersion)
        )
        rows = query.filter(
            AgentVersion.agent_id.in_(agent_ids), AgentVersion.tenant_id == tenant_id,
            AgentVersion.delete_flag == "N",
        ).order_by(AgentVersion.version_no.desc()).all()
        result = {}
        for row in rows:
            version = dict(row._mapping) if numbers_only else as_dict(row)
            result.setdefault(row.agent_id, []).append(version)
        return result


def query_agent_snapshots(versions: Dict[int, int], tenant_id: str, *, include_shared: bool = True) -> dict:
    """Load selected Agent, tool and relation snapshots with the existing predicates."""
    if not versions:
        return {}

    tenants = (tenant_id, ASSET_OWNER_TENANT_ID) if include_shared else (tenant_id,)
    with get_db_session() as session:
        agents = session.query(AgentInfo).filter(
            tuple_(AgentInfo.agent_id, AgentInfo.version_no).in_(list(versions.items())),
            AgentInfo.tenant_id.in_(tenants), AgentInfo.delete_flag == "N",
        ).all()
        keys = [(row.agent_id, row.version_no, row.tenant_id) for row in agents]
        result = {row.agent_id: (as_dict(row), [], []) for row in agents}
        if not keys:
            return result
        tools = session.query(ToolInstance).filter(
            tuple_(ToolInstance.agent_id, ToolInstance.version_no, ToolInstance.tenant_id).in_(keys),
            ToolInstance.delete_flag == "N",
        ).all()
        relations = session.query(AgentRelation).filter(
            tuple_(AgentRelation.parent_agent_id, AgentRelation.version_no, AgentRelation.tenant_id).in_(keys),
            AgentRelation.delete_flag == "N",
        ).all()
        for row in tools:
            result[row.agent_id][1].append(as_dict(row))
        for row in relations:
            result[row.parent_agent_id][2].append(as_dict(row))
        return result


def query_published_discovery_snapshots(
    versions: dict[int, int], tenant_id: str, *, include_search_fields: bool,
) -> dict[int, dict]:
    """Read only the published fields that determine discovery eligibility."""
    if not versions:
        return {}
    columns = [
        AgentInfo.agent_id, AgentInfo.name, AgentInfo.display_name, AgentInfo.create_time,
        AgentInfo.is_main_agent, AgentInfo.model_ids,
    ]
    if include_search_fields:
        columns.extend([AgentInfo.author, AgentInfo.description])
    with get_db_session() as session:
        rows = (
            session.query(*columns)
            .filter(
                tuple_(AgentInfo.agent_id, AgentInfo.version_no).in_(list(versions.items())),
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.delete_flag == "N",
            )
            .all()
        )
        return {row.agent_id: dict(row._mapping) for row in rows}


def query_published_discovery_cards(
    page_keys: list[tuple[str, int, int]],
) -> dict[tuple[str, int], dict]:
    """Read card fields only for the selected tenant, Agent and version keys."""
    if not page_keys:
        return {}
    with get_db_session() as session:
        rows = (
            session.query(
                AgentInfo.tenant_id, AgentInfo.agent_id, AgentInfo.name, AgentInfo.display_name,
                AgentInfo.description, AgentInfo.author, AgentInfo.is_new,
            )
            .filter(
                tuple_(AgentInfo.tenant_id, AgentInfo.agent_id, AgentInfo.version_no).in_(page_keys),
                AgentInfo.delete_flag == "N",
            )
            .all()
        )
        return {(row.tenant_id, row.agent_id): dict(row._mapping) for row in rows}


def query_version_list(
    agent_id: int,
    tenant_id: str,
) -> List[dict]:
    """
    Query version list for an agent
    """
    with get_db_session() as session:
        versions = (
            session.query(AgentVersion)
            .filter(
                AgentVersion.agent_id == agent_id,
                AgentVersion.tenant_id == tenant_id,
                AgentVersion.delete_flag == "N",
            )
            .order_by(AgentVersion.version_no.desc())
            .all()
        )

        return [as_dict(v) for v in versions]


def batch_query_current_version_nos(
    agent_ids: List[int],
    tenant_id: str,
) -> dict:
    """
    Batch query current published version_no for multiple agents.

    Returns a dict mapping agent_id -> current_version_no (only includes agents
    that have a non-null current_version_no).

    Args:
        agent_ids: List of agent IDs to query
        tenant_id: Tenant ID
    """
    if not agent_ids:
        return {}
    with get_db_session() as session:
        agents = (
            session.query(
                AgentInfo.agent_id,
                AgentInfo.current_version_no,
            )
            .filter(
                AgentInfo.agent_id.in_(agent_ids),
                or_(
                    AgentInfo.tenant_id == tenant_id,
                    AgentInfo.tenant_id == ASSET_OWNER_TENANT_ID,
                ),
                AgentInfo.version_no == 0,
                AgentInfo.delete_flag == "N",
            )
            .all()
        )
        return {a.agent_id: a.current_version_no for a in agents if a.current_version_no is not None}


def query_agent_snapshot(
    agent_id: int,
    tenant_id: str,
    version_no: int,
    *,
    db_session=None,
) -> Tuple[Optional[dict], List[dict], List[dict]]:
    """
    Query agent snapshot data (agent_info, tools, relations) for a specific version
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        # Query agent info snapshot
        agent = (
            session.query(AgentInfo)
            .filter(
                AgentInfo.agent_id == agent_id,
                or_(
                    AgentInfo.tenant_id == tenant_id,
                    AgentInfo.tenant_id == ASSET_OWNER_TENANT_ID,
                ),
                AgentInfo.version_no == version_no,
                AgentInfo.delete_flag == "N",
            )
            .first()
        )

        if agent is not None:
            tenant_id = agent.tenant_id

        # Query tool instances snapshot
        tools = (
            session.query(ToolInstance)
            .filter(
                ToolInstance.agent_id == agent_id,
                ToolInstance.tenant_id == tenant_id,
                ToolInstance.version_no == version_no,
                ToolInstance.delete_flag == "N",
            )
            .all()
        )

        # Query relations snapshot
        relations = (
            session.query(AgentRelation)
            .filter(
                AgentRelation.parent_agent_id == agent_id,
                AgentRelation.tenant_id == tenant_id,
                AgentRelation.version_no == version_no,
                AgentRelation.delete_flag == "N",
            )
            .all()
        )

        agent_dict = as_dict(agent) if agent else None
        tools_list = [as_dict(t) for t in tools]
        relations_list = [as_dict(r) for r in relations]

        return agent_dict, tools_list, relations_list


def query_agent_draft(
    agent_id: int,
    tenant_id: str,
    *,
    db_session=None,
) -> Tuple[Optional[dict], List[dict], List[dict]]:
    """
    Query agent draft data (version_no=0)
    """
    if db_session is not None:
        return query_agent_snapshot(agent_id, tenant_id, version_no=0, db_session=db_session)
    return query_agent_snapshot(agent_id, tenant_id, version_no=0)


def insert_version(
    version_data: dict,
    *,
    db_session=None,
) -> int:
    """
    Insert a new version metadata record
    Returns: version id
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        result = session.execute(insert(AgentVersion).values(**version_data).returning(AgentVersion.id))
        return result.scalar_one()


def update_version_status(
    agent_id: int,
    tenant_id: str,
    version_no: int,
    status: str,
    updated_by: str,
) -> int:
    """
    Update version status
    Returns: number of rows affected
    """
    with get_db_session() as session:
        result = session.execute(
            update(AgentVersion)
            .where(
                AgentVersion.agent_id == agent_id,
                AgentVersion.tenant_id == tenant_id,
                AgentVersion.version_no == version_no,
                AgentVersion.delete_flag == "N",
            )
            .values(status=status, updated_by=updated_by, update_time=func.now())
        )
        return result.rowcount


def update_version(
    agent_id: int,
    tenant_id: str,
    version_no: int,
    version_name: Optional[str] = None,
    release_note: Optional[str] = None,
    updated_by: Optional[str] = None,
) -> int:
    """
    Update version metadata (version_name and release_note)
    Returns: number of rows affected
    """
    # Build update values dynamically
    update_values = {}
    if version_name is not None:
        update_values["version_name"] = version_name
    if release_note is not None:
        update_values["release_note"] = release_note
    if updated_by is not None:
        update_values["updated_by"] = updated_by

    if not update_values:
        return 0

    update_values["update_time"] = func.now()

    with get_db_session() as session:
        result = session.execute(
            update(AgentVersion)
            .where(
                AgentVersion.agent_id == agent_id,
                AgentVersion.tenant_id == tenant_id,
                AgentVersion.version_no == version_no,
                AgentVersion.delete_flag == "N",
            )
            .values(**update_values)
        )
        return result.rowcount


def update_agent_current_version(
    agent_id: int,
    tenant_id: str,
    current_version_no: int,
    *,
    db_session=None,
) -> int:
    """
    Update agent draft's current_version_no
    Returns: number of rows affected
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        result = session.execute(
            update(AgentInfo)
            .where(
                AgentInfo.agent_id == agent_id,
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.version_no == 0,
                AgentInfo.delete_flag == "N",
            )
            .values(current_version_no=current_version_no)
        )
        return result.rowcount


def insert_agent_snapshot(
    agent_data: dict,
    *,
    db_session=None,
) -> None:
    """
    Insert agent snapshot (copy from draft to new version)
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        session.execute(insert(AgentInfo).values(**agent_data))


def insert_tool_snapshot(
    tool_data: dict,
    *,
    db_session=None,
) -> None:
    """
    Insert tool instance snapshot
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        session.execute(insert(ToolInstance).values(**tool_data))


def insert_relation_snapshot(
    relation_data: dict,
    *,
    db_session=None,
) -> None:
    """
    Insert relation snapshot
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        session.execute(insert(AgentRelation).values(**relation_data))


def update_agent_snapshot(
    agent_id: int,
    tenant_id: str,
    version_no: int,
    agent_data: dict,
) -> int:
    """
    Update agent snapshot data (used for rollback restore)
    Returns: number of rows affected
    """
    with get_db_session() as session:
        result = session.execute(
            update(AgentInfo)
            .where(
                AgentInfo.agent_id == agent_id,
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.version_no == version_no,
                AgentInfo.delete_flag == "N",
            )
            .values(**agent_data)
        )
        return result.rowcount


def delete_agent_snapshot(
    agent_id: int,
    tenant_id: str,
    version_no: int,
    deleted_by: str,
    *,
    db_session=None,
) -> int:
    """
    Soft delete agent snapshot for a version
    Returns: number of rows affected
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        result = session.execute(
            update(AgentInfo)
            .where(
                AgentInfo.agent_id == agent_id,
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.version_no == version_no,
                AgentInfo.delete_flag == "N",
            )
            .values(delete_flag="Y", updated_by=deleted_by, update_time=func.now())
        )
        return result.rowcount


def delete_tool_snapshot(
    agent_id: int,
    tenant_id: str,
    version_no: int,
    deleted_by: str = None,
    *,
    db_session=None,
) -> int:
    """
    Delete all tool snapshots for a version (used before restoring from rollback)
    Returns: number of rows affected
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        values = {"delete_flag": "Y"}
        if deleted_by:
            values["updated_by"] = deleted_by
            values["update_time"] = func.now()
        result = session.execute(
            update(ToolInstance)
            .where(
                ToolInstance.agent_id == agent_id,
                ToolInstance.tenant_id == tenant_id,
                ToolInstance.version_no == version_no,
                ToolInstance.delete_flag == "N",
            )
            .values(**values)
        )
        return result.rowcount


def delete_relation_snapshot(
    agent_id: int,
    tenant_id: str,
    version_no: int,
    deleted_by: str = None,
    *,
    db_session=None,
) -> int:
    """
    Delete all relation snapshots for a version (used before restoring from rollback)
    Returns: number of rows affected
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        values = {"delete_flag": "Y"}
        if deleted_by:
            values["updated_by"] = deleted_by
            values["update_time"] = func.now()
        result = session.execute(
            update(AgentRelation)
            .where(
                AgentRelation.parent_agent_id == agent_id,
                AgentRelation.tenant_id == tenant_id,
                AgentRelation.version_no == version_no,
                AgentRelation.delete_flag == "N",
            )
            .values(**values)
        )
        return result.rowcount


# ============== Restore Draft from Version Snapshot ==============
# Used by rollback: copies a published version's data back into draft (version_no=0)


_IGNORED_DRAFT_FIELDS = {
    "version_no", "current_version_no", "created_by", "updated_by", "create_time", "update_time", "delete_flag",
}


def draft_matches(draft, snapshot):
    """Compare saved business fields and stable binding IDs, independent of query order."""
    def business(row):
        return {key: value for key, value in row.items() if key not in _IGNORED_DRAFT_FIELDS}

    def state(rows):
        agent, tools, relations, skills = rows
        from nexent.core.agents.contracts.config import AgentVerificationConfig, GuardrailConfig

        fields = business(agent)
        # A legacy null uses the same disabled defaults as the settings form.
        # Compare the entire object, including rules and any unknown keys.
        verification = fields.get("verification_config")
        defaults = AgentVerificationConfig().model_dump(mode="json")
        form_defaults = dict(defaults, guardrail_config=GuardrailConfig().model_dump(mode="json"))
        if verification in (None, defaults, form_defaults):
            fields.pop("verification_config", None)
        return (
            fields,
            {row["tool_instance_id"]: business(row) for row in tools},
            {row["relation_id"]: business(row) for row in relations},
            {row["skill_instance_id"]: business(row) for row in skills},
        )

    return state(draft) == state(snapshot)


def require_unmodified_draft(session, agent_id, tenant_id, version_no):
    """Protect independent edits before a release or restoration in this transaction."""
    from contracts.errors.codes import ErrorCode
    from contracts.errors.exceptions import AppException
    from management.db.skill.repository import query_skill_instances_by_agent_id

    rows = lock_agent_versions(session, agent_id, tenant_id, 0)
    if not rows or rows[0].current_version_no != version_no:
        raise AppException(ErrorCode.AGENT_EVOLUTION_CONFLICT, details={"reason": "agent_version_changed"})

    def state(number):
        return (*query_agent_snapshot(agent_id, tenant_id, number, db_session=session),
                query_skill_instances_by_agent_id(agent_id, tenant_id, number, db_session=session))

    base = state(version_no)
    if not base[0] or not draft_matches(state(0), base):
        raise AppException(ErrorCode.AGENT_EVOLUTION_CONFLICT, details={"reason": "draft_changed"})
    return rows[0]


def draft_bindings(session, model, agent_id, tenant_id):
    """Lock only this agent's draft bindings. Published instances share the same IDs."""
    return session.scalars(select(model).where(
        model.agent_id == agent_id, model.tenant_id == tenant_id,
        model.version_no == 0, model.enabled.is_(True), model.delete_flag == "N",
    ).with_for_update()).all()


def restore_agent_draft(
    agent_id: int,
    tenant_id: str,
    target_version_no: int,
    target_agent_snapshot: dict,
    target_tool_snapshots: List[dict],
    target_relation_snapshots: List[dict],
    target_skill_snapshots: List[dict],
) -> None:
    """
    Atomically restore the agent draft (version_no=0) from a published version snapshot.
    This replaces all draft data with the target version's data.

    Operations in a single transaction:
    1. Hard-delete current draft tools, relations, skills (version_no=0) to free up PK slots
    2. Update agent draft record with target version's agent data
    3. Bulk-insert tools copied from target version with version_no=0
    4. Bulk-insert relations copied from target version with version_no=0
    5. Bulk-insert skills copied from target version with version_no=0
    6. Update current_version_no to point to target_version_no
    """

    with get_db_session() as session:
        draft = lock_agent_versions(session, agent_id, tenant_id, 0)
        if not draft:
            raise ValueError("Agent draft not found")
        if draft[0].current_version_no:
            require_unmodified_draft(session, agent_id, tenant_id, draft[0].current_version_no)
        require_collaborator_snapshots(session, tenant_id, [
            row for row in target_relation_snapshots if (row.get("selected_agent_version_no") or 0) > 0
        ])
        if any(r.get("skill_version_id") or r.get("tool_config_version_id")
               for r in [*target_tool_snapshots, *target_skill_snapshots]):
            from management.services.agent.resource_versions import validate_restore

            validate_restore(session, target_tool_snapshots, target_skill_snapshots)
        # 1. Hard-delete current draft tools to free up (tool_instance_id, version_no=0) keys
        session.execute(
            delete(ToolInstance).where(
                ToolInstance.agent_id == agent_id,
                ToolInstance.tenant_id == tenant_id,
                ToolInstance.version_no == 0,
            )
        )

        # 2. Hard-delete current draft relations
        session.execute(
            delete(AgentRelation).where(
                AgentRelation.parent_agent_id == agent_id,
                AgentRelation.tenant_id == tenant_id,
                AgentRelation.version_no == 0,
            )
        )

        # 3. Hard-delete current draft skills
        session.execute(
            delete(SkillInstance).where(
                SkillInstance.agent_id == agent_id,
                SkillInstance.tenant_id == tenant_id,
                SkillInstance.version_no == 0,
            )
        )

        # 4. Update agent draft record with target version's data
        draft_values = {
            k: v for k, v in target_agent_snapshot.items() if k not in ("version_no", "current_version_no")
        }
        draft_values["current_version_no"] = target_version_no
        session.execute(
            update(AgentInfo)
            .where(
                AgentInfo.agent_id == agent_id,
                AgentInfo.tenant_id == tenant_id,
                AgentInfo.version_no == 0,
                AgentInfo.delete_flag == "N",
            )
            .values(**draft_values)
        )

        # 5. Bulk-insert tools from target version (with version_no=0)
        for tool in target_tool_snapshots:
            tool_copy = {k: v for k, v in tool.items() if k not in ("version_no",)}
            tool_copy["version_no"] = 0
            session.execute(insert(ToolInstance).values(**tool_copy))

        # 6. Bulk-insert relations from target version (with version_no=0)
        for rel in target_relation_snapshots:
            rel_copy = {k: v for k, v in rel.items() if k not in ("version_no",)}
            rel_copy["version_no"] = 0
            session.execute(insert(AgentRelation).values(**rel_copy))

        # 7. Bulk-insert skills from target version (with version_no=0)
        for skill in target_skill_snapshots:
            skill_copy = {k: v for k, v in skill.items() if k not in ("version_no",)}
            skill_copy["version_no"] = 0
            session.execute(insert(SkillInstance).values(**skill_copy))


def delete_skill_snapshot(
    agent_id: int,
    tenant_id: str,
    version_no: int,
    deleted_by: str = None,
    *,
    db_session=None,
) -> int:
    """
    Delete all skill instance snapshots for a version (used when deleting a version)
    Returns: number of rows affected
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        values = {"delete_flag": "Y"}
        if deleted_by:
            values["updated_by"] = deleted_by
            values["update_time"] = func.now()
        result = session.execute(
            update(SkillInstance)
            .where(
                SkillInstance.agent_id == agent_id,
                SkillInstance.tenant_id == tenant_id,
                SkillInstance.version_no == version_no,
                SkillInstance.delete_flag == "N",
            )
            .values(**values)
        )
        return result.rowcount


def get_next_version_no(
    agent_id: int,
    tenant_id: str,
    *,
    db_session=None,
) -> int:
    """
    Calculate the next version number from all historical published snapshots.

    Soft-deleted snapshots remain in the table and retain the composite primary
    key, so their version numbers must not be reused.
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        max_version = (
            session.query(func.max(AgentInfo.version_no))
            .filter(
                AgentInfo.agent_id == agent_id,
                AgentInfo.tenant_id == tenant_id,
            )
            .scalar()
        )
        return (max_version or 0) + 1


def delete_version(
    agent_id: int,
    tenant_id: str,
    version_no: int,
    deleted_by: str,
    *,
    db_session=None,
) -> int:
    """
    Soft delete a version by setting delete_flag='Y'
    Returns: number of rows affected
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        logger.info(
            f"Attempting to delete version: agent_id={agent_id}, tenant_id={tenant_id}, version_no={version_no}, deleted_by={deleted_by}"
        )
        result = session.execute(
            update(AgentVersion)
            .where(
                AgentVersion.agent_id == agent_id,
                AgentVersion.tenant_id == tenant_id,
                AgentVersion.version_no == version_no,
                AgentVersion.delete_flag == "N",
            )
            .values(delete_flag="Y", updated_by=deleted_by, update_time=func.now())
        )
        rows_affected = result.rowcount
        logger.info(
            f"Delete version result: rows_affected={rows_affected} for agent_id={agent_id}, tenant_id={tenant_id}, version_no={version_no}"
        )
        return rows_affected


# ============== Skill Instance Snapshot Functions ==============


def query_skill_instances_snapshot(
    agent_id: int,
    tenant_id: str,
    version_no: int,
) -> List[dict]:
    """
    Query skill instances snapshot for a specific version.
    """
    with get_db_session() as session:
        skills = (
            session.query(SkillInstance)
            .filter(
                SkillInstance.agent_id == agent_id,
                SkillInstance.tenant_id == tenant_id,
                SkillInstance.version_no == version_no,
                SkillInstance.delete_flag == "N",
            )
            .all()
        )
        return [as_dict(s) for s in skills]


def insert_skill_snapshot(
    skill_data: dict,
    *,
    db_session=None,
) -> None:
    """
    Insert skill instance snapshot.
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        session.execute(insert(SkillInstance).values(**skill_data))
