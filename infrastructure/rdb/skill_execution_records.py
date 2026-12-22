# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Skill persistence and read-only authorization for Runtime execution."""

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Index,
    Integer,
    Sequence,
    String,
    Text,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from infrastructure.rdb.base import SCHEMA, TableBase
from infrastructure.rdb.repository_review_fields import RepositoryReviewFields


class SkillInfo(TableBase):
    """
    Skill information table - stores skill metadata and content.
    """
    __tablename__ = "ag_skill_info_t"
    __table_args__ = (
        Index(
            "uq_skill_info_tenant_name_active",
            "tenant_id",
            "skill_name",
            unique=True,
            postgresql_where=text(
                "tenant_id IS NOT NULL AND delete_flag = 'N'"
            ),
        ),
        Index(
            "uq_skill_info_global_name_active",
            "skill_name",
            unique=True,
            postgresql_where=text(
                "tenant_id IS NULL AND delete_flag = 'N'"
            ),
        ),
        {"schema": SCHEMA},
    )

    skill_id = Column(Integer, Sequence("ag_skill_info_t_skill_id_seq", schema=SCHEMA),
                      primary_key=True, nullable=False, autoincrement=True, doc="Skill ID")
    source_repository_id = Column(
        BigInteger, nullable=True,
        comment="Source Skill repository listing ID for an installed copy; NULL when not associated",
    )
    skill_name = Column(String(100), nullable=False,
                        doc="Skill name, unique among active skills within its tenant scope")
    tenant_id = Column(String(100), nullable=True,
                       doc="Tenant ID for multi-tenancy. NULL for pre-existing skills.")
    skill_description = Column(String(1000), doc="Skill description")
    skill_tags = Column(JSON, doc="Skill tags as JSON array")
    skill_content = Column(Text, doc="Skill content in markdown format")
    config_schemas = Column(
        JSON, doc="Parameter metadata from config/schema.yaml")
    config_values = Column(
        JSON, doc="Runtime parameter values from config/config.yaml")
    source = Column(String(30), nullable=False, default="official",
                    doc="Skill source: official, custom, etc.")
    group_ids = Column(String, doc="Skill group IDs list")
    ingroup_permission = Column(String(30), doc="In-group permission: EDIT, READ_ONLY, PRIVATE")


class SkillInstance(TableBase):
    """
    Skill instance table - stores per-agent skill configuration.
    Similar to ToolInstance, stores skill settings for each agent version.
    Note: skill_description and skill_content removed - these are now retrieved from ag_skill_info_t.
    """
    __tablename__ = "ag_skill_instance_t"
    __table_args__ = {"schema": SCHEMA}

    skill_version_id = Column(Integer, comment="Immutable resource version")
    skill_instance_id = Column(
        Integer,
        Sequence("ag_skill_instance_t_skill_instance_id_seq", schema=SCHEMA),
        primary_key=True,
        nullable=False,
        doc="Skill instance ID"
    )
    skill_id = Column(Integer, nullable=False,
                      doc="Foreign key to ag_skill_info_t.skill_id")
    agent_id = Column(Integer, nullable=False, doc="Agent ID")
    user_id = Column(String(100), doc="User ID")
    tenant_id = Column(String(100), doc="Tenant ID")
    enabled = Column(Boolean, default=True,
                     doc="Whether this skill is enabled for the agent")
    version_no = Column(Integer, default=0, primary_key=True, nullable=False,
                        doc="Version number. 0 = draft/editing state, >=1 = published snapshot")
    config_values = Column(
        JSON, doc="Per-agent runtime parameter values (mirrors ag_tool_instance_t.params)")
    config_schemas = Column(
        JSON, doc="Per-agent parameter schema overrides from config/schema.yaml")
    uses_shared_tool_config = Column(Boolean, nullable=False, default=False, server_default=text("false"),
                                     doc="Use the explicit paired Tool configuration for this Agent version")
    selected_tool_ids = Column(ARRAY(Integer), nullable=True,
                               doc="User-selected Tool IDs for this versioned Skill binding")


class SkillToolRelation(TableBase):
    """
    Skill-Tool relation table - many-to-many relationship between skills and tools.
    """
    __tablename__ = "ag_skill_tools_rel_t"
    __table_args__ = {"schema": SCHEMA}

    rel_id = Column(Integer, Sequence("ag_skill_tools_rel_t_rel_id_seq", schema=SCHEMA),
                    primary_key=True, nullable=False, autoincrement=True, doc="Relation ID")
    skill_id = Column(Integer, nullable=False,
                      doc="Foreign key to ag_skill_info_t.skill_id")
    tool_id = Column(Integer, nullable=False,
                     doc="Foreign key to ag_tool_info_t.tool_id")


def bound_skill_predicates(agent_id: int, version_no: int, tenant_id: str):
    return (
        SkillInstance.agent_id == agent_id,
        SkillInstance.version_no == version_no,
        SkillInstance.tenant_id == tenant_id,
        SkillInstance.enabled.is_(True),
        SkillInstance.delete_flag != "Y",
        SkillInfo.tenant_id == tenant_id,
        SkillInfo.delete_flag != "Y",
    )


def read_bound_skills(agent_id: int, version_no: int, tenant_id: str) -> list[dict]:
    """Read enabled bindings scoped to the signed tenant and the selected Agent version."""
    from infrastructure.rdb.client import get_db_session

    statement = (
        select(
            SkillInstance.skill_instance_id, SkillInstance.skill_id, SkillInfo.skill_name, SkillInfo.skill_description,
            SkillInfo.config_values, SkillInstance.config_values, SkillInstance.uses_shared_tool_config,
            SkillInstance.selected_tool_ids, SkillInstance.skill_version_id,
        )
        .join(SkillInfo, SkillInfo.skill_id == SkillInstance.skill_id)
        .where(*bound_skill_predicates(agent_id, version_no, tenant_id))
    )
    with get_db_session() as session:
        from infrastructure.rdb.resource_versions import checked_version, fingerprint

        result = []
        for row in session.execute(statement):
            instance_id, skill_id, name, description, defaults, overrides, shared, selected = row[:8]
            pin = row[8] if len(row) > 8 else None
            if pin:
                manifest = checked_version(session, tenant_id, "skill", skill_id, pin).manifest
                if name != manifest["name"]:
                    raise ValueError("skill_identity_changed")
                description = manifest["description"]
                dependencies = session.scalars(select(SkillToolRelation.tool_id).filter_by(
                    skill_id=skill_id, delete_flag="N",
                )).all()
                schema = session.scalar(select(SkillInfo.config_schemas).filter_by(skill_id=skill_id))
                if fingerprint([schema, sorted(dependencies)]) != manifest["contract"]:
                    raise ValueError("skill_dependencies_changed")
            result.append({
                "instance_id": instance_id, "skill_id": skill_id, "name": name, "description": description,
                "config": {} if shared else {**(defaults or {}), **(overrides or {})},
                **({"skill_version_id": pin} if pin else {}),
                **({"uses_shared_tool_config": True} if shared else {}),
                **({"selected_tool_ids": selected} if selected is not None else {}),
            })
        return result


def read_tool_skill_pairs(agent_id: int, version_no: int, tenant_id: str, *, db_session=None) -> list[tuple[dict, dict]]:
    """Load skill tool dependencies from enabled tenant or platform-bound skill instances."""
    from contracts.constants.constants import ASSET_OWNER_TENANT_ID

    from infrastructure.rdb.client import get_db_session

    statement = select(
        SkillInstance.config_values, SkillInfo.skill_id, SkillInfo.skill_name, SkillInfo.config_values,
        SkillToolRelation.tool_id, SkillInfo.tenant_id,
    ).join(
        SkillInfo, (SkillInfo.skill_id == SkillInstance.skill_id) &
        (SkillInfo.tenant_id == SkillInstance.tenant_id) & (SkillInfo.delete_flag != "Y"),
    ).outerjoin(SkillToolRelation, (SkillToolRelation.skill_id == SkillInfo.skill_id)
                & (SkillToolRelation.delete_flag != "Y")).where(
        SkillInstance.agent_id == agent_id,
        SkillInstance.version_no == version_no,
        SkillInstance.tenant_id.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
        SkillInstance.enabled.is_(True),
        SkillInstance.delete_flag != "Y",
    ).add_columns(SkillInstance.skill_instance_id, SkillInstance.uses_shared_tool_config, SkillInstance.selected_tool_ids)
    pairs = {}
    with get_db_session(db_session) if db_session is not None else get_db_session() as session:
        for overrides, skill_id, name, config, tool_id, owner, instance_id, shared, selected in session.execute(statement):
            _, skill = pairs.setdefault(instance_id, (
                {"config_values": overrides, "uses_shared_tool_config": shared, "selected_tool_ids": selected},
                {"skill_id": skill_id, "name": name, "config_values": config, "tool_ids": [], "tenant_id": owner},
            ))
            if tool_id is not None:
                skill["tool_ids"].append(tool_id)
    return list(pairs.values())


class SkillRepository(RepositoryReviewFields, TableBase):
    """
    Skill repository (marketplace) table. Frozen snapshot of a shared skill for installation.
    """
    __tablename__ = "ag_skill_repository_t"
    __table_args__ = {"schema": SCHEMA}

    skill_repository_id = Column(BigInteger, Sequence("ag_skill_repository_t_skill_repository_id_seq", schema=SCHEMA),
                                 primary_key=True, nullable=False, doc="Skill repository listing ID, unique primary key")
    publisher_tenant_id = Column(String(100), nullable=False, doc="Publisher tenant ID")
    publisher_user_id = Column(String(100), nullable=False, doc="Publisher user ID")
    skill_id = Column(Integer, nullable=False, doc="Source skill ID from ag_skill_info_t")
    name = Column(String(100), nullable=False, doc="Skill name for display and search")
    description = Column(Text, doc="Skill description")
    source = Column(String(30), doc="Skill source")
    submitted_by = Column(String(100), doc="Submitter email when listing enters pending_review")
    category_id = Column(Integer, doc="Optional marketplace category ID")
    tags = Column(ARRAY(Text), doc="Marketplace tags")
    icon = Column(String(100), doc="Marketplace card icon (emoji or URL)")
    downloads = Column(Integer, default=0, doc="Marketplace install count for card display")
    skill_info_json = Column(JSONB, nullable=False, doc="Frozen skill metadata snapshot")
    skill_zip_base64 = Column(Text, nullable=False, doc="Frozen skill ZIP payload encoded as base64")
    status = Column(String(30), default="not_shared",
                    doc="Listing status: not_shared / pending_review / rejected / shared")
    content = Column(Text, doc="Listing note on submit or review opinion on approve/reject")
