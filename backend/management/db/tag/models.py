# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from sqlalchemy import BigInteger, CheckConstraint, Column, Index, Integer, String, Text, TIMESTAMP, UniqueConstraint, text

from sqlalchemy.dialects.postgresql import JSONB

from infrastructure.rdb.tag_records import (
    ResourceTagAssignment as ResourceTagAssignment,
    TagBucket as TagBucket,
    TagBucketResourceType as TagBucketResourceType,
    TagDefinition as TagDefinition,
    TagValue as TagValue,
)
from management.db.schema.base import SCHEMA, TableBase, _TENANT_ID_DOC


class DocumentTagProjection(TableBase):
    """Provider-facing synchronization ledger for knowledge document tag projections."""

    __tablename__ = "document_tag_projection"
    __table_args__ = (
        CheckConstraint("btrim(tenant_id) <> ''"),
        CheckConstraint("provider IN ('local', 'aidp')"),
        CheckConstraint("btrim(knowledge_base_id) <> ''"),
        CheckConstraint("btrim(provider_document_id) <> ''"),
        CheckConstraint("status IN ('pending', 'synced', 'failed', 'unsupported')"),
        UniqueConstraint(
            "tenant_id",
            "provider",
            "knowledge_base_id",
            "provider_document_id",
            name="uq_document_tag_projection_identity",
        ),
        Index(
            "idx_document_tag_projection_tenant_status",
            "tenant_id",
            "status",
            "next_attempt_at",
        ),
        Index(
            "idx_document_tag_projection_kb",
            "tenant_id",
            "provider",
            "knowledge_base_id",
        ),
        Index(
            "idx_document_tag_projection_resource",
            "tenant_id",
            "resource_id",
        ),
        {"schema": SCHEMA},
    )

    projection_id = Column(BigInteger, primary_key=True, nullable=False)
    tenant_id = Column(String(100), nullable=False, doc=_TENANT_ID_DOC)
    provider = Column(String(20), nullable=False)
    knowledge_base_id = Column(String(255), nullable=False)
    provider_document_id = Column(String(512), nullable=False)
    resource_id = Column(Text, nullable=False)
    status = Column(String(20), nullable=False, server_default=text("'pending'"))
    version = Column(BigInteger, nullable=False, server_default=text("0"))
    payload = Column(JSONB, nullable=False, server_default=text("'[]'::JSONB"))
    retry_count = Column(Integer, nullable=False, server_default=text("0"))
    last_error = Column(Text)
    last_attempt_at = Column(TIMESTAMP(timezone=True))
    next_attempt_at = Column(TIMESTAMP(timezone=True))
