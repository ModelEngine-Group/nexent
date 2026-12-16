# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from sqlalchemy import (
    JSON,
    TIMESTAMP,
    BigInteger,
    Boolean,
    Column,
    String,
    Text,
)


from sqlalchemy.sql import func


from infrastructure.rdb.a2a_execution_records import A2AExternalAgent as A2AExternalAgent
from infrastructure.rdb.a2a_execution_records import A2AExternalAgentRelation as A2AExternalAgentRelation
from infrastructure.rdb.a2a_execution_records import A2AServerAgent as A2AServerAgent
from infrastructure.rdb.a2a_task_records import A2AMessage as A2AMessage, A2ATask as A2ATask
from management.db.schema.base import SCHEMA, SimpleTableBase, TableBase, _PRIMARY_KEY_DOC


class A2ANacosConfig(TableBase):
    """
    Nacos configuration for external A2A agent discovery.
    Stores connection info and discovery scope.
    """
    __tablename__ = "ag_a2a_nacos_config_t"
    __table_args__ = {"schema": SCHEMA}

    id = Column(BigInteger, primary_key=True,
                autoincrement=True, doc=_PRIMARY_KEY_DOC)
    config_id = Column(String(64), unique=True, nullable=False,
                       doc="Unique config identifier for API reference")

    # Nacos connection
    nacos_addr = Column(String(512), nullable=False,
                        doc="Nacos server address, e.g., http://nacos-server:8848")
    nacos_username = Column(
        String(100), doc="Nacos username for authentication")
    nacos_password = Column(
        String(256), doc="Nacos password, encrypted at rest")

    # Discovery scope
    namespace_id = Column(String(100), default="public",
                          doc="Nacos namespace for service discovery")

    # Metadata
    name = Column(String(100), nullable=False,
                  doc="Display name for this Nacos config")
    description = Column(Text, doc="Description of this Nacos configuration")

    # Tenant isolation
    tenant_id = Column(String(100), nullable=False,
                       doc="Tenant ID for multi-tenancy")

    # Status
    is_active = Column(Boolean, default=True,
                       doc="Whether this Nacos config is active")
    last_scan_at = Column(TIMESTAMP(timezone=False),
                          doc="Last time a scan was performed using this config")


class A2AArtifact(SimpleTableBase):
    """
    A2A artifacts. Stores the output/artifacts produced by a task.
    """
    __tablename__ = "ag_a2a_artifact_t"
    __table_args__ = {"schema": SCHEMA}

    # Core identifiers (following A2A spec)
    id = Column(String(64), primary_key=True, doc="Internal primary key")
    artifact_id = Column(String(64), nullable=False,
                         doc="Artifact ID (A2A spec: artifactId)")
    task_id = Column(String(64), nullable=False,
                     doc="Task ID this artifact belongs to")

    # Artifact attributes
    name = Column(String(255), doc="Human-readable artifact name")
    description = Column(Text, doc="Artifact description")
    parts = Column(JSON, nullable=False,
                   doc="Artifact parts following A2A Part structure")
    meta_data = Column(JSON, doc="Artifact metadata")
    extensions = Column(JSON, doc="Extension URI list")

    # Timestamp
    create_time = Column(TIMESTAMP(timezone=False), server_default=func.now(), doc="Artifact creation timestamp")
