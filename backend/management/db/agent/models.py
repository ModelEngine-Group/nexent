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


from infrastructure.rdb.agent_record import AgentInfo as AgentInfo, AgentRelation as AgentRelation, AgentVersion as AgentVersion
from infrastructure.rdb.repository_review_fields import RepositoryReviewFields
from management.db.schema.base import (
    SCHEMA,
    TableBase,
    _PUBLISHER_TENANT_ID_DOC,
    _PUBLISHER_USER_ID_DOC,
)


class AgentRepository(RepositoryReviewFields, TableBase):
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
