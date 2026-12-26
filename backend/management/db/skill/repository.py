# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Skill instance and skill info database operations."""

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import or_, select, tuple_, update as sa_update
from sqlalchemy.orm import defer

from infrastructure.official_skill_packages import is_official_tool_skill
from infrastructure.system_configuration.runtime import get_config_snapshot
from contracts.constants.constants import ASSET_OWNER_TENANT_ID, SKILL_DESCRIPTION_MAX_LENGTH
from contracts.errors.codes import ErrorCode
from contracts.agent.tool import ToolSourceEnum
from contracts.errors.exceptions import AppException
from infrastructure.rdb.client import get_db_session
from infrastructure.skill_access import replace_skill_grant, skill_grant_summary
from management.db.models import SkillInfo, SkillToolRelation, SkillInstance, ToolInfo
from management.db.skill.catalog import retire_inactive_skill_listings
from infrastructure.rdb.orm import filter_property, as_dict
from infrastructure.rdb.serialization import convert_list_to_string, convert_string_to_list
from management.utils.skill_params import strip_params_comments_for_db
from permission.authorization import grant_storage
from permission.authorization.grants import ResourceType

logger = logging.getLogger(__name__)


def _normalize_skill_description(value: Any) -> str:
    """Normalize a skill description to the database column limit."""
    description = "" if value is None else str(value)
    if len(description) > SKILL_DESCRIPTION_MAX_LENGTH:
        logger.warning(
            "Skill description exceeds %s characters and will be truncated",
            SKILL_DESCRIPTION_MAX_LENGTH,
        )
    return description[:SKILL_DESCRIPTION_MAX_LENGTH]


def _params_value_for_db(raw: Any) -> Any:
    """Strip UI/YAML comment metadata, then JSON round-trip for the DB JSON column."""
    if raw is None:
        return None
    return json.loads(json.dumps(strip_params_comments_for_db(raw), default=str))


def _raise_if_skill_limit_reached(session, tenant_id: str, additional_count: int = 1) -> None:
    """Reject tenant-owned Skill creation when the hard quota would be exceeded."""
    if tenant_id is None or additional_count <= 0:
        return

    current_count = (
        session.query(SkillInfo)
        .filter(
            SkillInfo.tenant_id == tenant_id,
            SkillInfo.delete_flag != "Y",
        )
        .count()
    )
    # Lightweight test doubles may not implement count(); production SQLAlchemy
    # sessions always return an integer.
    limit = get_config_snapshot().get("MAX_SKILLS_PER_TENANT")
    if isinstance(current_count, int) and current_count + additional_count > limit:
        raise AppException(
            ErrorCode.TENANT_RESOURCE_EXCEEDED,
            f"Tenant skill limit reached: maximum {limit} skills per tenant",
            details={
                "resource": "skills",
                "scope": "tenant",
                "limit": limit,
                "current_count": current_count,
            },
        )


def create_or_update_skill_by_skill_info(
    skill_info,
    tenant_id: str,
    user_id: str,
    version_no: int = 0,
    allow_system: bool = False,
    *, db_session=None,
):
    """
    Create or update a SkillInstance in the database.
    Default version_no=0 operates on the draft version.

    Args:
        skill_info: Dictionary or object containing skill instance information
        tenant_id: Tenant ID for filtering, mandatory
        user_id: User ID for updating (will be set as the last updater)
        version_no: Version number to filter. Default 0 = draft/editing state

    Returns:
        Created or updated SkillInstance object
    """
    from management.db.agent.repository import is_system_agent

    skill_info_dict = skill_info.__dict__ if hasattr(skill_info, "__dict__") else skill_info
    skill_info_dict = skill_info_dict.copy()
    if not allow_system and is_system_agent(skill_info_dict.get("agent_id"), tenant_id) is True:
        raise ValueError("System Agent is managed by the platform")
    skill_info_dict.pop("skill_version_id", None)
    skill_info_dict.setdefault("tenant_id", tenant_id)
    skill_info_dict.setdefault("user_id", user_id)
    skill_info_dict.setdefault("version_no", version_no)
    skill_info_dict.setdefault("created_by", user_id)
    skill_info_dict.setdefault("updated_by", user_id)

    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        query = session.query(SkillInstance).filter(
            SkillInstance.tenant_id == tenant_id,
            SkillInstance.agent_id == skill_info_dict.get("agent_id"),
            SkillInstance.delete_flag != "Y",
            SkillInstance.skill_id == skill_info_dict.get("skill_id"),
            SkillInstance.version_no == version_no,
        )
        skill_instance = query.first()

        if not allow_system and version_no == 0 and skill_info_dict.get("enabled", True) and (
            skill_instance is None or not skill_instance.enabled
        ):
            from permission.authorization.tool_access import require_skill_allowed

            skill_name = session.scalar(select(SkillInfo.skill_name).where(
                SkillInfo.skill_id == skill_info_dict.get("skill_id"),
                SkillInfo.delete_flag != "Y",
                or_(SkillInfo.tenant_id == tenant_id, SkillInfo.tenant_id.is_(None)),
            ))
            require_skill_allowed(tenant_id, skill_name, skill_info_dict.get("skill_id"), session=session)

        if (version_no == 0 and not allow_system and skill_info_dict.get("enabled", True)
                and (skill_instance is None or not skill_instance.enabled)
                and not skill_info_dict.get("uses_shared_tool_config")):
            from infrastructure.rdb.resource_versions import latest_skill_id

            pin = latest_skill_id(session, tenant_id, skill_info_dict["skill_id"])
            if pin and not (skill_instance and skill_instance.skill_version_id):
                skill_info_dict["skill_version_id"] = pin

        if skill_instance:
            for key, value in skill_info_dict.items():
                if hasattr(skill_instance, key):
                    setattr(skill_instance, key, value)
        else:
            new_skill_instance = SkillInstance(**filter_property(skill_info_dict, SkillInstance))
            session.add(new_skill_instance)
            session.flush()
            skill_instance = new_skill_instance

        return as_dict(skill_instance)


def query_skill_instances_by_agent_id(agent_id: int, tenant_id: str, version_no: int = 0, *, db_session=None):
    """Query all SkillInstance for an agent (regardless of enabled status)."""
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        query = session.query(SkillInstance).filter(
            SkillInstance.tenant_id == tenant_id,
            SkillInstance.agent_id == agent_id,
            SkillInstance.version_no == version_no,
            SkillInstance.delete_flag != "Y",
        )
        skill_instances = query.all()
        return [as_dict(skill_instance) for skill_instance in skill_instances]


def query_skill_names_by_ids(tenant_id: str, skill_ids: list[int]) -> list[dict]:
    """Read only binding policy identities, including shared skill definitions."""
    if not skill_ids:
        return []
    with get_db_session() as session:
        return [dict(row) for row in session.execute(select(
            SkillInfo.skill_id, SkillInfo.skill_name.label("name"),
        ).where(
            SkillInfo.skill_id.in_(skill_ids), SkillInfo.delete_flag != "Y",
            or_(SkillInfo.tenant_id == tenant_id, SkillInfo.tenant_id.is_(None)),
        )).mappings()]


def get_valid_skill_ids(tenant_id: str, skill_ids: List[int]) -> set:
    """Return skill IDs that still exist in ag_skill_info_t and are not soft-deleted.

    Checks both tenant-scoped skills and global (tenant_id IS NULL) skills.

    Used as a fallback check when skill instances may reference deleted skills.

    Args:
        tenant_id: Tenant ID for filtering tenant-scoped skills.
        skill_ids: Candidate skill IDs to validate.

    Returns:
        Set of valid (non-deleted) skill IDs.
    """
    if not skill_ids:
        return set()
    with get_db_session() as session:
        rows = (
            session.query(SkillInfo.skill_id)
            .filter(
                SkillInfo.skill_id.in_(skill_ids),
                SkillInfo.delete_flag != "Y",
                or_(
                    SkillInfo.tenant_id == tenant_id,
                    SkillInfo.tenant_id.is_(None),
                ),
            )
            .all()
        )
        return {row[0] for row in rows}


def query_enabled_skill_instances(agent_id: int, tenant_id: str, version_no: int = 0):
    """Query enabled SkillInstance in the database."""
    with get_db_session() as session:
        query = session.query(SkillInstance).filter(
            SkillInstance.tenant_id == tenant_id,
            SkillInstance.version_no == version_no,
            SkillInstance.delete_flag != "Y",
            SkillInstance.enabled,
            SkillInstance.agent_id == agent_id,
        )
        skill_instances = query.all()
        return [as_dict(skill_instance) for skill_instance in skill_instances]


def query_skill_instance_by_id(agent_id: int, skill_id: int, tenant_id: str, version_no: int = 0):
    """Query SkillInstance in the database by agent_id and skill_id."""
    with get_db_session() as session:
        query = session.query(SkillInstance).filter(
            SkillInstance.tenant_id == tenant_id,
            SkillInstance.agent_id == agent_id,
            SkillInstance.skill_id == skill_id,
            SkillInstance.version_no == version_no,
            SkillInstance.delete_flag != "Y",
        )
        skill_instance = query.first()
        if skill_instance:
            return as_dict(skill_instance)
        else:
            return None


def search_skills_for_agent(agent_id: int, tenant_id: str, version_no: int = 0):
    """Query enabled skills for an agent with skill content from SkillInstance."""
    with get_db_session() as session:
        query = session.query(SkillInstance).filter(
            SkillInstance.agent_id == agent_id,
            SkillInstance.tenant_id.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
            SkillInstance.version_no == version_no,
            SkillInstance.delete_flag != "Y",
            SkillInstance.enabled,
        )

        skill_instances = query.all()
        return [as_dict(skill_instance) for skill_instance in skill_instances]


def delete_skills_by_agent_id(
    agent_id: int,
    tenant_id: str,
    user_id: str,
    version_no: int = 0,
    allow_system: bool = False,
):
    """Delete all skill instances for an agent."""
    from management.db.agent.repository import is_system_agent

    if not allow_system and is_system_agent(agent_id, tenant_id) is True:
        raise ValueError("System Agent is managed by the platform")
    with get_db_session() as session:
        session.query(SkillInstance).filter(
            SkillInstance.agent_id == agent_id,
            SkillInstance.tenant_id == tenant_id,
            SkillInstance.version_no == version_no,
        ).update({SkillInstance.delete_flag: "Y", "updated_by": user_id})


def delete_skill_instances_by_skill_id(skill_id: int, user_id: str):
    """Soft delete all skill instances for a specific skill.

    This is called when a skill is deleted to clean up associated skill instances.

    Args:
        skill_id: ID of the skill to delete instances for
        user_id: User ID for the updated_by field
    """
    with get_db_session() as session:
        session.query(SkillInstance).filter(
            SkillInstance.skill_id == skill_id, SkillInstance.delete_flag != "Y"
        ).update({SkillInstance.delete_flag: "Y", "updated_by": user_id})


def delete_skill_instances_by_tenant(tenant_id: str, user_id: str) -> int:
    """Soft delete all skill instances for a tenant.

    This is called when a tenant is deleted to clean up all skill instances.

    Args:
        tenant_id: Tenant ID to delete skill instances for
        user_id: User ID for the updated_by field

    Returns:
        Number of skill instances soft-deleted
    """
    with get_db_session() as session:
        count = (
            session.query(SkillInstance)
            .filter(SkillInstance.tenant_id == tenant_id, SkillInstance.delete_flag != "Y")
            .update({SkillInstance.delete_flag: "Y", "updated_by": user_id})
        )
        session.commit()
        return count


# ============== SkillInfo Repository Functions ==============


def _get_tool_ids(session, skill_id: int) -> List[int]:
    """Get tool IDs for a skill."""
    relations = session.query(SkillToolRelation).filter(SkillToolRelation.skill_id == skill_id).all()
    return [r.tool_id for r in relations]


def _get_tool_ids_by_skill_ids(session, skill_ids: list[int]) -> dict[int, list[int]]:
    """Batch the same relation rows used by the single-skill lookup."""
    if not skill_ids:
        return {}
    relations = session.query(SkillToolRelation).filter(SkillToolRelation.skill_id.in_(skill_ids)).all()
    result = {skill_id: [] for skill_id in skill_ids}
    for relation in relations:
        result[relation.skill_id].append(relation.tool_id)
    return result


def get_tool_ids_by_skill_ids(skill_ids: list[int]) -> dict[int, list[int]]:
    """Fetch relations only for skills already selected by the caller."""
    if not skill_ids:
        return {}
    with get_db_session() as session:
        return _get_tool_ids_by_skill_ids(session, skill_ids)


def _build_skill_update_values(
    skill_data: Dict[str, Any],
    updated_by: Optional[str],
) -> Dict[str, Any]:
    row_values: Dict[str, Any] = {"update_time": datetime.now()}
    if updated_by:
        row_values["updated_by"] = updated_by

    field_mapping = {
        "description": "skill_description",
        "content": "skill_content",
        "tags": "skill_tags",
        "source": "source",
        "ingroup_permission": "ingroup_permission",
    }
    for input_field, model_field in field_mapping.items():
        if input_field in skill_data:
            row_values[model_field] = skill_data[input_field]
    if "group_ids" in skill_data:
        group_ids = skill_data["group_ids"]
        row_values["group_ids"] = convert_list_to_string(group_ids) if isinstance(group_ids, list) else group_ids

    for field in ("config_schemas", "config_values"):
        if field in skill_data:
            row_values[field] = _params_value_for_db(skill_data[field])
    return row_values


def _replace_skill_tool_relations(
    session,
    skill_id: int,
    tool_ids: List[int],
    updated_by: Optional[str] = None,
) -> None:
    session.query(SkillToolRelation).filter(SkillToolRelation.skill_id == skill_id).delete()
    for tool_id in tool_ids:
        session.add(
            SkillToolRelation(
                skill_id=skill_id,
                tool_id=tool_id,
                created_by=updated_by,
                create_time=datetime.now(),
                updated_by=updated_by,
                update_time=datetime.now(),
            )
        )


def _to_dict(skill: SkillInfo, *, include_content: bool = True) -> Dict[str, Any]:
    """Convert SkillInfo to dict."""
    return {
        "skill_id": skill.skill_id,
        "name": skill.skill_name,
        "tenant_id": skill.tenant_id,
        "description": skill.skill_description,
        "tags": _normalize_skill_tags(skill.skill_tags),
        **({"content": skill.skill_content or ""} if include_content else {}),
        "config_schemas": skill.config_schemas,
        "config_values": skill.config_values,
        "source": skill.source,
        "source_repository_id": skill.source_repository_id,
        **({"config_source": "tool"} if is_official_tool_skill(skill.source, skill.skill_name) else {}),
        "group_ids": convert_string_to_list(skill.group_ids),
        "ingroup_permission": skill.ingroup_permission,
        "created_by": skill.created_by,
        "create_time": skill.create_time.isoformat() if skill.create_time else None,
        "updated_by": skill.updated_by,
        "update_time": skill.update_time.isoformat() if skill.update_time else None,
    }


def _normalize_skill_tags(tags: Any) -> List[str]:
    """Return skill tags as a string list, tolerating malformed persisted values."""
    if isinstance(tags, list):
        return [tag.strip() for tag in tags if isinstance(tag, str) and tag.strip()]
    if isinstance(tags, str) and tags.strip():
        return [tags.strip()]
    return []


def _add_knowledge_tool_names(session, tenant_id, skills):
    """Identify legacy official forms by their actual local Tool, never by a name suffix."""
    linked = [
        skill for skill in skills if skill.get("source") == "official"
        and skill.get("config_source") != "tool" and len(skill.get("tool_ids") or []) == 1
    ]
    if not linked:
        return
    names = dict(session.execute(select(ToolInfo.tool_id, ToolInfo.name).where(
        ToolInfo.tool_id.in_({skill["tool_ids"][0] for skill in linked}),
        ToolInfo.author == tenant_id, ToolInfo.delete_flag == "N",
        ToolInfo.source == "local", ToolInfo.is_available.is_(True),
        ToolInfo.name.in_(("idata_search", "dify_search", "datamate_search", "knowledge_base_search")),
    )).all())
    for skill in linked:
        if name := names.get(skill["tool_ids"][0]):
            skill["tool_name"] = name


def list_skills(
    tenant_id: str, *, include_tool_ids: bool = True, include_content: bool = True
) -> List[Dict[str, Any]]:
    """List all skills for a tenant from database.

    Args:
        tenant_id: Tenant ID for filtering skills
        include_tool_ids: Include the batched tool relations.
        include_content: Load and return skill bodies; retained by default for internal callers.
    """
    with get_db_session() as session:
        query = (
            session.query(SkillInfo)
            .filter(SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag != "Y")
            .order_by(
                SkillInfo.create_time.desc(),
                SkillInfo.skill_id.desc(),
            )
        )
        if not include_content:
            query = query.options(defer(SkillInfo.skill_content, raiseload=True))
        skills = query.all()
        tool_ids = _get_tool_ids_by_skill_ids(session, [s.skill_id for s in skills]) if include_tool_ids else {}
        results = []
        for s in skills:
            result = _to_dict(s, include_content=include_content)
            if include_tool_ids:
                result["tool_ids"] = tool_ids.get(s.skill_id, [])
            results.append(result)
        _add_knowledge_tool_names(session, tenant_id, results)
        return results


def list_skill_mount_summaries(tenant_id: str) -> List[Dict[str, Any]]:
    """Read mount metadata without loading Skill bodies or tool relations."""
    with get_db_session() as session:
        skills = (
            session.query(SkillInfo)
            .options(defer(SkillInfo.skill_content))
            .filter(SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag != "Y")
            .order_by(SkillInfo.create_time.desc(), SkillInfo.skill_id.desc())
            .all()
        )
        # Omitting the deferred content here avoids a lazy query per Skill.
        return [_to_dict(skill, include_content=False) for skill in skills]


def list_skill_permission_summaries(tenant_id: str) -> List[Dict[str, Any]]:
    """List only the fields required to resolve skill visibility and ownership."""
    with get_db_session() as session:
        rows = (
            session.query(
                SkillInfo.skill_id,
                SkillInfo.created_by,
                SkillInfo.source,
                SkillInfo.tenant_id,
                SkillInfo.group_ids,
                SkillInfo.ingroup_permission,
            )
            .filter(
                SkillInfo.tenant_id == tenant_id,
                SkillInfo.delete_flag != "Y",
            )
            .all()
        )
        return [
            {
                "skill_id": row.skill_id,
                "created_by": row.created_by,
                "source": row.source,
                "tenant_id": row.tenant_id,
                "group_ids": convert_string_to_list(row.group_ids),
                "ingroup_permission": row.ingroup_permission,
            }
            for row in rows
        ]


def list_skill_access_summaries(tenant_id: str, skill_ids: List[int]) -> List[Dict[str, Any]]:
    """List the fields that decide access to skills of a tenant and to global skills."""
    if not skill_ids:
        return []
    with get_db_session() as session:
        rows = (
            session.query(
                SkillInfo.skill_id,
                SkillInfo.created_by,
                SkillInfo.source,
                SkillInfo.tenant_id,
            )
            .filter(
                SkillInfo.skill_id.in_(skill_ids),
                SkillInfo.delete_flag != "Y",
                or_(SkillInfo.tenant_id == tenant_id, SkillInfo.tenant_id.is_(None)),
            )
            .all()
        )
        return [
            {
                "skill_id": row.skill_id,
                "created_by": row.created_by,
                "source": row.source,
                "tenant_id": row.tenant_id,
            }
            for row in rows
        ]


def get_skill_visibility_metadata(skill_name: str, tenant_id: str) -> Optional[Dict[str, Any]]:
    """Load the identity and ownership fields needed for file tree access."""
    with get_db_session() as session:
        row = (
            session.query(SkillInfo.tenant_id, SkillInfo.skill_id, SkillInfo.created_by, SkillInfo.source)
            .filter(SkillInfo.skill_name == skill_name, SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag != "Y")
            .first()
        )
        return dict(row._mapping) if row is not None else None


def get_skill_by_name(skill_name: str, tenant_id: str) -> Optional[Dict[str, Any]]:
    """Get skill by name within a tenant.

    Args:
        skill_name: Skill name
        tenant_id: Tenant ID for filtering
    """
    with get_db_session() as session:
        skill = (
            session.query(SkillInfo)
            .filter(SkillInfo.skill_name == skill_name, SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag != "Y")
            .first()
        )
        if skill:
            result = _to_dict(skill)
            result["tool_ids"] = _get_tool_ids(session, skill.skill_id)
            return result
        return None


def get_skills_for_tag_read(tenant_id: str, skill_ids: list[int]) -> list[dict]:
    """Read tenant skill visibility metadata without per-skill tool relations."""
    if not skill_ids:
        return []
    with get_db_session() as session:
        records = (
            session.query(SkillInfo)
            .filter(
                SkillInfo.tenant_id == tenant_id,
                SkillInfo.delete_flag != "Y",
                SkillInfo.skill_id.in_(skill_ids),
            )
            .all()
        )
        return [_to_dict(record) for record in records]


def get_skill_by_id(skill_id: int, tenant_id: str) -> Optional[Dict[str, Any]]:
    """Get skill by ID within a tenant.

    Args:
        skill_id: Skill ID
        tenant_id: Tenant ID for filtering
    """
    with get_db_session() as session:
        skill = (
            session.query(SkillInfo)
            .filter(SkillInfo.skill_id == skill_id, SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag != "Y")
            .first()
        )
        if skill:
            result = _to_dict(skill)
            result["tool_ids"] = _get_tool_ids(session, skill.skill_id)
            _add_knowledge_tool_names(session, tenant_id, [result])
            return result
        return None


def query_skill_tool_bindings(keys: set[tuple[str, int]]) -> dict[tuple[str, int], dict]:
    """Load the fields runtime tool merging uses for the exact Skill bindings."""
    if not keys:
        return {}
    with get_db_session() as session:
        rows = session.execute(select(
            SkillInfo.tenant_id, SkillInfo.skill_id, SkillInfo.skill_name.label("name"), SkillInfo.config_values,
        ).where(
            tuple_(SkillInfo.tenant_id, SkillInfo.skill_id).in_(keys),
            SkillInfo.delete_flag != "Y",
        )).mappings().all()
        tool_ids = _get_tool_ids_by_skill_ids(session, [row["skill_id"] for row in rows])
        return {
            (row["tenant_id"], row["skill_id"]): {**row, "tool_ids": tool_ids[row["skill_id"]]}
            for row in rows
        }


def get_skill_by_id_global(skill_id: int) -> Optional[Dict[str, Any]]:
    """Get skill by ID without tenant filter (global lookup for template skills).

    Args:
        skill_id: Skill ID

    Returns:
        Skill dict or None if not found.
    """
    with get_db_session() as session:
        skill = session.query(SkillInfo).filter(SkillInfo.skill_id == skill_id, SkillInfo.delete_flag != "Y").first()
        if skill:
            result = _to_dict(skill)
            result["tool_ids"] = _get_tool_ids(session, skill.skill_id)
            return result
        return None


def list_global_official_skills() -> List[Dict[str, Any]]:
    """List all global official skills (tenant_id IS NULL) for installation.

    Returns:
        List of skill dicts with skill_id, name, description, source.
    """
    with get_db_session() as session:
        skills = (
            session.query(SkillInfo)
            .filter(SkillInfo.tenant_id.is_(None), SkillInfo.delete_flag != "Y", SkillInfo.source == "official")
            .all()
        )
        return [_to_dict(s) for s in skills]


def create_skill(skill_data: Dict[str, Any], tenant_id: str, *, grant_items=None, from_bundle=False, db_session=None) -> Dict[str, Any]:
    """Create a new skill for a tenant.

    Args:
        skill_data: Skill data dict
        tenant_id: Tenant ID for the skill
        grant_items: ``(group_id, action)`` pairs saved as the skill's grants in
            the same transaction; ``None`` leaves the grant table untouched
    """
    row_data = dict(skill_data)
    if grant_items is not None:
        # Access is decided from the grant table; the two columns keep a summary for older clients.
        row_data["group_ids"], row_data["ingroup_permission"] = skill_grant_summary(grant_items)
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        name = skill_data["name"]
        if is_official_tool_skill(skill_data.get("source"), name) and not from_bundle:
            raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Use the official Skill installation endpoint")
        _raise_if_skill_limit_reached(session, tenant_id)

        skill = SkillInfo(
            skill_name=row_data["name"],
            tenant_id=tenant_id,
            skill_description=_normalize_skill_description(row_data.get("description", "")),
            skill_tags=row_data.get("tags", []),
            skill_content=row_data.get("content", ""),
            config_schemas=_params_value_for_db(row_data.get("config_schemas")),
            config_values=_params_value_for_db(row_data.get("config_values")),
            source=row_data.get("source") or "custom",
            source_repository_id=row_data.get("source_repository_id"),
            group_ids=(
                convert_list_to_string(row_data.get("group_ids"))
                if isinstance(row_data.get("group_ids"), list)
                else row_data.get("group_ids")
            ),
            ingroup_permission=row_data.get("ingroup_permission"),
            created_by=row_data.get("created_by"),
            create_time=datetime.now(),
            updated_by=row_data.get("updated_by"),
            update_time=datetime.now(),
        )
        session.add(skill)
        session.flush()

        skill_id = skill.skill_id

        tool_ids = row_data.get("tool_ids", [])
        if tool_ids:
            relation_created_by = row_data.get("created_by") or row_data.get("updated_by")
            relation_updated_by = row_data.get("updated_by") or relation_created_by
            for tool_id in tool_ids:
                rel = SkillToolRelation(
                    skill_id=skill_id,
                    tool_id=tool_id,
                    created_by=relation_created_by,
                    create_time=datetime.now(),
                    updated_by=relation_updated_by,
                    update_time=datetime.now(),
                )
                session.add(rel)

        if grant_items is not None:
            replace_skill_grant(
                session,
                skill_id=skill_id,
                tenant_id=tenant_id,
                actor_id=row_data.get("created_by") or row_data.get("updated_by"),
                items=grant_items,
            )

        if db_session is not None:
            session.flush()

        result = _to_dict(skill)
        result["tool_ids"] = tool_ids
        return result


def update_skill(
    skill_name: str,
    skill_data: Dict[str, Any],
    tenant_id: str,
    updated_by: Optional[str] = None,
    *, grant_items=None, from_bundle=False, db_session=None,
) -> Dict[str, Any]:
    """Update an existing skill for a tenant.

    Args:
        skill_name: Skill name (unique key within tenant).
        skill_data: Business fields to update (description, content, tags, source, params, tool_ids).
        tenant_id: Tenant ID for filtering.
        updated_by: Actor user id from server-side auth; never taken from the HTTP request body.
        grant_items: ``(group_id, action)`` pairs that replace the skill's grants
            in the same transaction; ``None`` leaves the grant table untouched

    Notes:
        Uses a single Core UPDATE for ag_skill_info_t columns. Mixing ORM attribute assignment
        with session.execute(update()) can let autoflush emit an UPDATE that overwrites JSON
        params with stale in-memory values, so we avoid ORM writes for this row.
    """
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        skill = (
            session.query(SkillInfo)
            .filter(
                SkillInfo.skill_name == skill_name,
                SkillInfo.tenant_id == tenant_id,
                SkillInfo.delete_flag != "Y",
            )
            .first()
        )

        if db_session is not None:
            skill = session.scalar(select(SkillInfo).where(
                SkillInfo.skill_name == skill_name, SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag != "Y",
            ).with_for_update())
        if not skill:
            raise ValueError(f"Skill not found: {skill_name}")

        skill_id = skill.skill_id
        row_values = _build_skill_update_values(skill_data, updated_by)
        if not from_bundle:
            _require_skill_content_editable(skill)
            if is_official_tool_skill(skill_data.get("source"), skill_name):
                raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Use the official Skill installation endpoint")
        else:
            if not is_official_tool_skill(skill.source, skill.skill_name):
                raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Cannot replace a custom Skill")
            if set(skill_data["tool_ids"]) != set(_get_tool_ids(session, skill_id)) and session.scalar(
                select(SkillInstance.skill_id).where(
                    SkillInstance.skill_id == skill_id, SkillInstance.uses_shared_tool_config.is_(True),
                    SkillInstance.delete_flag != "Y",
                ).limit(1)
            ) is not None:
                raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "An Agent version still uses this Skill dependency")
        if grant_items is not None:
            row_values["group_ids"], row_values["ingroup_permission"] = skill_grant_summary(grant_items)

        session.execute(
            sa_update(SkillInfo)
            .where(
                SkillInfo.skill_id == skill_id,
                SkillInfo.delete_flag != "Y",
            )
            .values(**row_values)
        )

        if "tool_ids" in skill_data:
            _replace_skill_tool_relations(
                session,
                skill_id,
                skill_data["tool_ids"],
                updated_by=updated_by,
            )

        if grant_items is not None:
            replace_skill_grant(
                session, skill_id=skill_id, tenant_id=tenant_id, actor_id=updated_by, items=grant_items
            )

        session.flush()

        refreshed = (
            session.query(SkillInfo)
            .filter(
                SkillInfo.skill_id == skill_id,
                SkillInfo.tenant_id == tenant_id,
                SkillInfo.delete_flag != "Y",
            )
            .first()
        )
        if not refreshed:
            raise ValueError(f"Skill not found after update: {skill_name}")

        result = _to_dict(refreshed)
        result["tool_ids"] = skill_data.get(
            "tool_ids",
            _get_tool_ids(session, skill_id),
        )
        return result


def update_skill_by_id(
    skill_id: int,
    skill_data: Dict[str, Any],
    tenant_id: str,
    updated_by: Optional[str] = None,
    *,
    grant_items=None,
) -> Dict[str, Any]:
    """Update an existing skill by ID for a tenant.

    ``grant_items`` replaces the skill's grants in the same transaction;
    ``None`` leaves the grant table untouched.
    """
    with get_db_session() as session:
        skill = (
            session.query(SkillInfo)
            .filter(
                SkillInfo.skill_id == skill_id,
                SkillInfo.tenant_id == tenant_id,
                SkillInfo.delete_flag != "Y",
            )
            .first()
        )

        if not skill:
            raise ValueError(f"Skill not found: {skill_id}")

        _require_skill_content_editable(skill)
        if is_official_tool_skill(
            skill_data.get("source", skill.source), str(skill_data.get("name", skill.skill_name)).strip(),
        ):
            raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Use the official Skill installation endpoint")
        row_values = _build_skill_update_values(skill_data, updated_by)
        if grant_items is not None:
            row_values["group_ids"], row_values["ingroup_permission"] = skill_grant_summary(grant_items)

        if "name" in skill_data:
            new_name = str(skill_data["name"] or "").strip()
            if not new_name:
                raise ValueError("Skill name is required")
            if new_name != skill.skill_name:
                duplicate = (
                    session.query(SkillInfo)
                    .filter(
                        SkillInfo.skill_name == new_name,
                        SkillInfo.tenant_id == tenant_id,
                        SkillInfo.skill_id != skill_id,
                        SkillInfo.delete_flag != "Y",
                    )
                    .first()
                )
                if duplicate:
                    raise ValueError(f"Skill '{new_name}' already exists")
                row_values["skill_name"] = new_name
        session.execute(
            sa_update(SkillInfo)
            .where(
                SkillInfo.skill_id == skill_id,
                SkillInfo.tenant_id == tenant_id,
                SkillInfo.delete_flag != "Y",
            )
            .values(**row_values)
        )

        if "tool_ids" in skill_data:
            _replace_skill_tool_relations(
                session,
                skill_id,
                skill_data["tool_ids"],
                updated_by=updated_by,
            )

        if grant_items is not None:
            replace_skill_grant(
                session, skill_id=skill_id, tenant_id=tenant_id, actor_id=updated_by, items=grant_items
            )

        session.flush()

        refreshed = (
            session.query(SkillInfo)
            .filter(
                SkillInfo.skill_id == skill_id,
                SkillInfo.tenant_id == tenant_id,
                SkillInfo.delete_flag != "Y",
            )
            .first()
        )
        if not refreshed:
            raise ValueError(f"Skill not found after update: {skill_id}")

        result = _to_dict(refreshed)
        result["tool_ids"] = skill_data.get(
            "tool_ids",
            _get_tool_ids(session, skill_id),
        )
        return result


def require_unpinned_skill(skill_id: int, tenant_id: str, *, db_session=None):
    """Protect historical and draft references before catalog removal or rename."""
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        if session.scalar(select(SkillInstance.skill_version_id).where(
            SkillInstance.tenant_id == tenant_id, SkillInstance.skill_id == skill_id,
            SkillInstance.delete_flag == "N", SkillInstance.skill_version_id.is_not(None),
        ).limit(1)) is not None:
            raise ValueError("skill_version_in_use")


def delete_skill(skill_name: str, tenant_id: str, updated_by: Optional[str] = None) -> bool:
    """Soft delete a skill for a tenant (mark as deleted).

    The skill's grants are removed in the same transaction.

    Args:
        skill_name: Name of the skill to delete
        tenant_id: Tenant ID for filtering
        updated_by: User ID of the user performing the delete

    Returns:
        True if deleted successfully, False if skill not found or already deleted
    """
    with get_db_session() as session:
        skill = (
            session.query(SkillInfo)
            .filter(SkillInfo.skill_name == skill_name, SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag != "Y")
            .with_for_update()
            .first()
        )

        if not skill:
            return False

        skill_id = skill.skill_id
        require_unpinned_skill(skill_id, tenant_id, db_session=session)
        skill.delete_flag = "Y"
        skill.update_time = datetime.now()
        if updated_by:
            skill.updated_by = updated_by

        session.query(SkillInstance).filter(
            SkillInstance.skill_id == skill_id, SkillInstance.delete_flag != "Y"
        ).update({SkillInstance.delete_flag: "Y", "updated_by": updated_by})

        # The skill row is locked first; the grant lock follows, the order every grant writer keeps.
        grant_storage.delete(
            session, tenant_id=tenant_id, resource_type=ResourceType.SKILL, resource_id=str(skill_id),
            actor_id=updated_by,
        )

        retire_inactive_skill_listings(
            skill_id, tenant_id, user_id=updated_by, db_session=session, include_pending_review=True
        )
        return True


def get_tool_names_by_ids(session, tool_ids: List[int]) -> List[str]:
    """Get tool names from tool IDs."""
    if not tool_ids:
        return []
    tools = session.query(ToolInfo.name).filter(ToolInfo.tool_id.in_(tool_ids)).all()
    return [t.name for t in tools]


def _require_skill_content_editable(skill: SkillInfo) -> None:
    if is_official_tool_skill(skill.source, skill.skill_name):
        raise AppException(ErrorCode.COMMON_VALIDATION_ERROR, "Copy the official Skill before editing it")


def find_available_local_tool_ids(
    tool_name: str, tenant_id: str, *, db_session=None, lock=False, available_only=True,
) -> list[int]:
    """Return up to two eligible matches so callers can detect ambiguity."""
    statement = (
        select(ToolInfo.tool_id)
        .where(
            ToolInfo.name == tool_name,
            ToolInfo.author == tenant_id,
            ToolInfo.source == ToolSourceEnum.LOCAL.value,
            ToolInfo.delete_flag == "N",
        )
        .limit(2)
    )
    if available_only:
        statement = statement.where(ToolInfo.is_available.is_(True))
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        return list(session.scalars(statement.with_for_update(read=True) if lock else statement))


def get_tool_ids_by_names(tool_names: List[str], tenant_id: str) -> List[int]:
    """Get tool IDs from tool names.

    Args:
        tool_names: List of tool names
        tenant_id: Tenant ID

    Returns:
        List of tool IDs
    """
    if not tool_names:
        return []
    with get_db_session() as session:
        tools = (
            session.query(ToolInfo.tool_id)
            .filter(ToolInfo.name.in_(tool_names), ToolInfo.delete_flag != "Y", ToolInfo.author == tenant_id)
            .all()
        )
        return [t.tool_id for t in tools]


def get_tool_names_by_skill_name(skill_name: str, tenant_id: str) -> List[str]:
    """Get tool names for a skill by skill name within a tenant.

    Args:
        skill_name: Name of the skill
        tenant_id: Tenant ID for filtering

    Returns:
        List of tool names
    """
    with get_db_session() as session:
        skill = (
            session.query(SkillInfo)
            .filter(SkillInfo.skill_name == skill_name, SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag != "Y")
            .first()
        )
        if not skill:
            return []
        tool_ids = _get_tool_ids(session, skill.skill_id)
        return get_tool_names_by_ids(session, tool_ids)


def get_skill_with_tool_names(skill_name: str, tenant_id: str) -> Optional[Dict[str, Any]]:
    """Get skill with tool names included for a tenant."""
    with get_db_session() as session:
        skill = (
            session.query(SkillInfo)
            .filter(SkillInfo.skill_name == skill_name, SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag != "Y")
            .first()
        )
        if skill:
            result = _to_dict(skill)
            tool_ids = _get_tool_ids(session, skill.skill_id)
            result["tool_ids"] = tool_ids
            result["allowed_tools"] = get_tool_names_by_ids(session, tool_ids)
            return result
        return None


# ============== Skill Initialization Functions ==============


def check_skill_list_initialized(tenant_id: str) -> bool:
    """Check if skill list has been initialized for the tenant.

    Args:
        tenant_id: Tenant ID to check

    Returns:
        True if skills have been initialized, False otherwise
    """
    with get_db_session() as session:
        count = (
            session.query(SkillInfo)
            .filter(SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag != "Y", SkillInfo.source != "custom")
            .count()
        )
        return count > 0


def upsert_scanned_skills(skills: List[Dict[str, Any]], user_id: str, tenant_id: str):
    """Scan local skill directories and upsert skill metadata to ag_skill_info_t.

    Mirrors update_tool_table_from_scan_tool_list() in tool_db.py.
    All fields are unconditionally overwritten on every scan (same as tools).

    Args:
        skills: List of skill dicts with name, description, tags, content, params, inputs, source
        user_id: User ID for tracking who initiated the scan
        tenant_id: Tenant ID for the skills
    """
    with get_db_session() as session:
        existing_skills = (
            session.query(SkillInfo).filter(SkillInfo.tenant_id == tenant_id, SkillInfo.delete_flag != "Y").all()
        )
        existing_dict = {s.skill_name: s for s in existing_skills}

        new_skill_names = {
            skill_data.get("name")
            for skill_data in skills
            if skill_data.get("name") and skill_data.get("name") not in existing_dict
        }
        new_skill_count = len(new_skill_names)
        _raise_if_skill_limit_reached(session, tenant_id, new_skill_count)

        for skill_data in skills:
            skill_name = skill_data.get("name")
            if not skill_name:
                continue

            if skill_name in existing_dict:
                existing = existing_dict[skill_name]
                if is_official_tool_skill(existing.source, existing.skill_name):
                    continue
                # Unconditionally overwrite all fields on every scan (same as tools)
                existing.skill_description = _normalize_skill_description(skill_data.get("description", ""))
                existing.skill_tags = skill_data.get("tags", [])
                existing.skill_content = skill_data.get("content", "")
                existing.config_schemas = _params_value_for_db(skill_data.get("config_schemas"))
                existing.config_values = _params_value_for_db(skill_data.get("config_values"))
                existing.updated_by = user_id
            else:
                new_skill = SkillInfo(
                    skill_name=skill_name,
                    tenant_id=tenant_id,
                    skill_description=_normalize_skill_description(skill_data.get("description", "")),
                    skill_tags=skill_data.get("tags", []),
                    skill_content=skill_data.get("content", ""),
                    config_schemas=_params_value_for_db(skill_data.get("config_schemas")),
                    config_values=_params_value_for_db(skill_data.get("config_values")),
                    source=skill_data.get("source", "official"),
                    created_by=user_id,
                    updated_by=user_id,
                    create_time=datetime.now(),
                    update_time=datetime.now(),
                )
                session.add(new_skill)
