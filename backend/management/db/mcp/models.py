# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from management.db.schema.base import (
    _MCP_NAME_DOC,
    _PUBLISHER_TENANT_ID_DOC,
    _PUBLISHER_USER_ID_DOC,
    SCHEMA,
    TableBase,
)
from sqlalchemy import (
    JSON,
    Column,
    Integer,
    Sequence,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

from infrastructure.rdb.mcp_execution_records import (
    McpMarketRecord as McpMarketRecord,
)
from infrastructure.rdb.mcp_execution_records import (
    McpRecord as McpRecord,
)


class McpCommunityRecord(TableBase):
    """Community MCP market records table."""

    __tablename__ = "mcp_community_record_t"
    __table_args__ = {"schema": SCHEMA}

    community_id = Column(
        Integer,
        Sequence("mcp_community_record_t_community_id_seq", schema=SCHEMA),
        primary_key=True,
        nullable=False,
        doc="Community record ID, unique primary key",
    )
    tenant_id = Column(String(100), doc=_PUBLISHER_TENANT_ID_DOC)
    user_id = Column(String(100), doc=_PUBLISHER_USER_ID_DOC)
    mcp_name = Column(String(100), doc=_MCP_NAME_DOC)
    mcp_server = Column(String(500), doc="MCP server URL")
    source = Column(String(30), doc="Source type, fixed to community")
    registry_json = Column(JSONB, doc="Full MCP metadata JSON")
    transport_type = Column(
        String(30), doc="Transport type: http/sse/container")
    config_json = Column(JSON, doc="Public-shareable MCP configuration JSON")
    review_status = Column(
        String(30), default="pending", doc="Review status: pending/approved/rejected/offline")
    review_type = Column(
        String(30), default="initial_listing", doc="Review submission type: initial_listing/update")
    tags = Column(ARRAY(Text), doc="Tags")
    description = Column(Text, doc="Description")
