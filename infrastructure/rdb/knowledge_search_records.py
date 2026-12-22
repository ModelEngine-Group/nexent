# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared read models for authorized knowledge search."""

from contextlib import nullcontext
from typing import ClassVar

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from sqlalchemy import (
    JSON,
    TIMESTAMP,
    BigInteger,
    Boolean,
    Column,
    Integer,
    Sequence,
    String,
    select,
)

from infrastructure.rdb.account_record import TenantGroupUser, UserTenant
from infrastructure.rdb.base import TableBase


class KnowledgeRecord(TableBase):
    """
    Records the description and status information of knowledge bases
    """
    __tablename__ = "knowledge_record_t"
    __table_args__: ClassVar[dict] = {"schema": "nexent"}

    knowledge_id = Column(BigInteger, Sequence("knowledge_record_t_knowledge_id_seq", schema="nexent"),
                          primary_key=True, nullable=False, doc="Knowledge base ID, unique primary key")
    index_name = Column(String(100), doc="Internal Elasticsearch index name")
    knowledge_name = Column(String(100), doc="User-facing knowledge base name")
    knowledge_describe = Column(String(3000), doc="Knowledge base description")
    knowledge_sources = Column(String(300), doc="Knowledge base sources")
    deletion_request = Column(JSON, nullable=True, doc="Management-owned KB deletion admission")
    embedding_model_name = Column(String(
        200), doc="Embedding model name, used to record the embedding model used by the knowledge base")
    embedding_model_id = Column(
        Integer, doc="Embedding model ID, foreign key reference to model_record_t.model_id")
    tenant_id = Column(String(100), doc="Tenant ID")
    group_ids = Column(String, doc="Knowledge base group IDs list")
    ingroup_permission = Column(
        String(30), doc="In-group permission: EDIT, READ_ONLY, PRIVATE")
    summary_frequency = Column(String(10), nullable=True,
                               doc="Auto-summary frequency: '3h', '5h', '1d', '1w', or NULL (disabled)")
    last_summary_time = Column(TIMESTAMP(timezone=False), nullable=True,
                               doc="Timestamp of last summary generation")
    last_doc_update_time = Column(TIMESTAMP(timezone=False), nullable=True,
                                  doc="Timestamp of last document add/delete operation")
    preserve_source_file = Column(
        Boolean,
        default=True,
        doc="Whether to preserve uploaded source documents after vectorization",
    )
    quota_limit_bytes = Column(
        BigInteger, nullable=True,
        doc="Per-KB soft storage quota in bytes. NULL means no per-KB limit (shares tenant pool freely)."
    )


def read_knowledge_search_records(tenant_id: str, index_names: list[str]) -> list[dict]:
    if not index_names:
        return []
    from infrastructure.rdb.client import get_db_session

    if not tenant_id or not tenant_id.strip():
        raise ValueError("A tenant is required for knowledge preparation")
    record = KnowledgeRecord
    query = select(
        record.knowledge_id, record.index_name, record.knowledge_name, record.tenant_id,
        record.created_by, record.group_ids, record.ingroup_permission, record.knowledge_sources,
        record.embedding_model_id, record.knowledge_describe,
    ).where(
        record.tenant_id.in_((tenant_id, ASSET_OWNER_TENANT_ID)),
        record.index_name.in_(index_names),
        record.delete_flag != "Y",
    )
    with get_db_session() as session:
        return [dict(row) for row in session.execute(query).mappings()]


def read_local_knowledge_by_ids(knowledge_ids: list[int], tenant_id: str) -> list[dict]:
    """Read tenant-owned override targets, preserving user selection order."""
    if not knowledge_ids:
        return []
    from infrastructure.rdb.client import get_db_session

    if not tenant_id or not tenant_id.strip():
        raise ValueError("A tenant is required for knowledge preparation")
    record = KnowledgeRecord
    statement = select(
        record.knowledge_id, record.index_name, record.knowledge_name, record.embedding_model_id,
        record.embedding_model_name,
    ).where(
        record.tenant_id == tenant_id, record.knowledge_id.in_(knowledge_ids), record.delete_flag != "Y",
    )
    with get_db_session() as session:
        by_id = {row["knowledge_id"]: dict(row) for row in session.execute(statement).mappings()}
    return [by_id[knowledge_id] for knowledge_id in knowledge_ids if knowledge_id in by_id]


def read_knowledge_search_actor(user_id: str, tenant_id: str) -> tuple[dict | None, list[int]]:
    """Read the account role array, preferring membership in the signed tenant."""
    from infrastructure.rdb.account_access import query_group_ids_by_user_in_tenant
    from infrastructure.rdb.client import get_db_session

    with get_db_session() as session:
        membership = session.execute(select(UserTenant.tenant_id, UserTenant.roles.label("user_roles")).where(
            UserTenant.user_id == user_id, UserTenant.delete_flag == "N",
        ).order_by((UserTenant.tenant_id == tenant_id).desc(), UserTenant.user_tenant_id)).mappings().first()
        groups = query_group_ids_by_user_in_tenant(user_id, tenant_id, session_factory=lambda: nullcontext(session))
        return dict(membership) if membership is not None else None, groups
