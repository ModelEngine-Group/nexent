# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Integer,
    Sequence,
    String,
    Text,
)


from sqlalchemy.dialects.postgresql import JSONB


from infrastructure.rdb.mcp_execution_records import ToolInfo as ToolInfo, ToolInstance as ToolInstance
from management.db.base import SCHEMA, TableBase


class ToolDisplayText(TableBase):
    """Human-facing tool display text, isolated from model-facing descriptions.

    Global seed rows use ``tool_name`` (built-in local tools, matched by name across
    tenants); tenant-level rows use ``tool_id`` (MCP manual edits and protocol titles).
    Exactly one of ``tool_id`` / ``tool_name`` is non-null, enforced by the service layer.
    """
    __tablename__ = "ag_tool_display_text_t"
    __table_args__ = {"schema": SCHEMA}

    tool_display_text_id = Column(Integer, primary_key=True, nullable=False,
                                  doc="Technical primary key, auto-increment")
    tool_id = Column(Integer, doc="Logical reference to ag_tool_info_t.tool_id for tenant-level rows; null for global seed rows")
    tool_name = Column(String(100), doc="Tool identifier for global seed rows (built-in local tools); null for tenant-level rows")
    locale = Column(String(10), nullable=False, doc="Display locale, limited to zh or en in this release")
    display_name = Column(String(100), doc="Human-facing display name; null means not provided")
    display_description = Column(String(500), doc="Human-facing display description (max 500 chars); null means not provided")
    name_source = Column(String(30), doc="Origin of the display name: manual, seed, or protocol; null when no name is stored")
    description_source = Column(String(30), doc="Origin of the display description: manual or seed; null when no description is stored")


class OuterApiService(TableBase):
    """
    OpenAPI service table - stores MCP service information converted from OpenAPI specs.
    Each record represents one MCP service with its OpenAPI specification.
    """
    __tablename__ = "ag_outer_api_services"
    __table_args__ = {"schema": SCHEMA}

    id = Column(BigInteger, Sequence("ag_outer_api_services_id_seq", schema=SCHEMA),
                primary_key=True, nullable=False, doc="Service ID, unique primary key")
    mcp_service_name = Column(String(100), nullable=False,
                              doc="MCP service name (unique identifier per tenant)")
    description = Column(Text, doc="Service description from OpenAPI info")
    openapi_json = Column(JSONB, doc="Complete OpenAPI JSON specification")
    server_url = Column(String(500), doc="Base URL of the REST API server")
    headers_template = Column(JSONB, doc="Default headers template as JSON")
    tenant_id = Column(String(100), nullable=False,
                       doc="Tenant ID for multi-tenancy")
    is_available = Column(Boolean, default=True,
                          doc="Whether the service is available")


# Retain the public name used by older outer API query callers.
OuterApiTool = OuterApiService
