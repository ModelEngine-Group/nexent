# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from sqlalchemy import (
    BigInteger,
    Column,
    Integer,
    Sequence,
    String,
    Text,
)


from sqlalchemy.dialects.postgresql import ARRAY, JSONB


from infrastructure.rdb.agent_record import AgentInfo as AgentInfo
from management.db.base import (
    SCHEMA,
    TableBase,
    _PRIMARY_KEY_DOC,
    _PUBLISHER_TENANT_ID_DOC,
    _PUBLISHER_USER_ID_DOC,
)


class AgentRelation(TableBase):
    """
    Agent parent-child relationship table
    Primary key: (relation_id, version_no)
    """
    __tablename__ = "ag_agent_relation_t"
    __table_args__ = {"schema": SCHEMA}

    relation_id = Column(Integer, Sequence("ag_agent_relation_t_relation_id_seq", schema=SCHEMA),
                         primary_key=True, nullable=False, doc="Relationship ID, primary key")
    version_no = Column(Integer, primary_key=True, default=0, nullable=False,
                        doc="Version number. 0 = draft/editing state, >=1 = published snapshot")
    selected_agent_id = Column(
        Integer, doc="Selected agent ID")
    parent_agent_id = Column(Integer, doc="Parent agent ID")
    tenant_id = Column(String(100), doc="Tenant ID")
    selected_agent_version_no = Column(
        Integer, nullable=True,
        doc="Pinned version of selected_agent_id. NULL = runtime fallback to child current_version_no",
    )


class AgentVersion(TableBase):
    """
    Agent version metadata table. Stores version info, release notes, and version lineage.
    """
    __tablename__ = "ag_tenant_agent_version_t"
    __table_args__ = {"schema": SCHEMA}

    id = Column(BigInteger, Sequence("ag_tenant_agent_version_t_id_seq", schema=SCHEMA),
                primary_key=True, nullable=False, doc=_PRIMARY_KEY_DOC)
    tenant_id = Column(String(100), nullable=False, doc="Tenant ID")
    agent_id = Column(Integer, nullable=False, doc="Agent ID")
    version_no = Column(Integer, nullable=False,
                        doc="Version number, starts from 1. Does not include 0 (draft)")
    version_name = Column(
        String(100), doc="User-defined version name for display")
    release_note = Column(Text, doc="Release notes / publish remarks")
    source_version_no = Column(
        Integer, doc="Source version number. If this version is a rollback, record the source version")
    source_type = Column(String(
        30), doc="Source type: NORMAL (normal publish) / ROLLBACK (rollback and republish)")
    status = Column(String(30), default="RELEASED",
                    doc="Version status: RELEASED / DISABLED / ARCHIVED")


class AgentRepository(TableBase):
    """
    Agent repository (marketplace) table. Frozen snapshot of a published agent tree for sharing.
    """
    __tablename__ = "ag_agent_repository_t"
    __table_args__ = {"schema": SCHEMA}

    agent_repository_id = Column(BigInteger, Sequence("ag_agent_repository_t_agent_repository_id_seq", schema=SCHEMA),
                                 primary_key=True, nullable=False, doc="Agent repository listing ID, unique primary key")
    publisher_tenant_id = Column(String(100), nullable=False, doc=_PUBLISHER_TENANT_ID_DOC)
    publisher_user_id = Column(String(100), nullable=False, doc=_PUBLISHER_USER_ID_DOC)
    agent_id = Column(Integer, nullable=False,
                      doc="Root agent ID from ag_tenant_agent_t; upsert key")
    version_no = Column(Integer, nullable=False,
                        doc="Published version number frozen at share time")
    name = Column(String(100), nullable=False,
                  doc="Root agent programmatic name for display and search")
    display_name = Column(String(100), doc="Root agent display name")
    description = Column(Text, doc="Root agent description")
    author = Column(String(100), doc="Agent author")
    submitted_by = Column(String(100), doc="Submitter email when listing enters pending_review")
    tags = Column(ARRAY(Text), doc="Marketplace tags")
    tool_count = Column(Integer,
                        doc="Total tool count across all agents in the bundle (display only)")
    icon_url = Column(String(1024), doc="Repository icon URL")
    downloads = Column(Integer, default=0,
                       doc="Marketplace download/copy count for card display")
    version_name = Column(String(100),
                          doc="Repository entry version name for display (from ag_tenant_agent_version_t)")
    agent_info_json = Column(JSONB, nullable=False,
                             doc="Frozen ExportAndImportDataFormat snapshot with optional skills")
    status = Column(String(30), default="not_shared",
                    doc="Listing status: not_shared (未共享) / pending_review (待审核) / rejected (审核驳回) / shared (已共享)")
    content = Column(Text, doc="Listing note on submit or review opinion on approve/reject")
