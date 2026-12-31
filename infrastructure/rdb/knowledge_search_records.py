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
    func,
    select,
)

from infrastructure.rdb.account_record import TenantGroupInfo, UserTenant
from infrastructure.rdb.base import TableBase
from infrastructure.rdb.resource_grants import ResourceGrant
from permission.authorization.grants import GrantScope, ResourceType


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
        return attach_knowledge_grants(
            [dict(row) for row in session.execute(query).mappings()], session=session,
        )


def attach_knowledge_grants(records: list[dict], *, session=None) -> list[dict]:
    # Both imports stay inside the function so that importing the table
    # definitions alone does not load the database client.
    from infrastructure.rdb.client import get_db_session
    from permission.authorization.grant_storage import list_for_resources

    by_tenant: dict[str, list[dict]] = {}
    for record in records:
        tenant_id = record.get("tenant_id")
        if tenant_id:
            by_tenant.setdefault(tenant_id, []).append(record)
    if by_tenant:
        with get_db_session(session) as db:
            for tenant_id, rows in by_tenant.items():
                grants = list_for_resources(
                    db, tenant_id=tenant_id, resource_type=ResourceType.KB,
                    resource_ids=[row["index_name"] for row in rows],
                )
                candidates = [
                    row["index_name"] for row in rows
                    if row["index_name"] not in grants and row.get("ingroup_permission") != "PRIVATE"
                ]
                legacy = set(db.scalars(select(KnowledgeRecord.index_name).where(
                    KnowledgeRecord.tenant_id == tenant_id,
                    KnowledgeRecord.index_name.in_(candidates),
                    KnowledgeRecord.delete_flag == "N",
                    _legacy_shared_knowledge(),
                ))) if candidates else set()
                for row in rows:
                    row["knowledge_grants"] = grants.get(row["index_name"], [])
                    row["legacy_shared_knowledge"] = row["index_name"] in legacy
    return records


def _legacy_shared_knowledge():
    """Legacy sharing applies only before the first grant, including revoked grants."""
    history = select(ResourceGrant.grant_id).where(
        ResourceGrant.tenant_id == KnowledgeRecord.tenant_id,
        ResourceGrant.resource_type == ResourceType.KB,
        ResourceGrant.resource_id == KnowledgeRecord.index_name,
    ).exists()
    permission = func.upper(func.trim(func.coalesce(KnowledgeRecord.ingroup_permission, "")))
    return permission.in_(("", "READ_ONLY", "EDIT")) & ~history


def knowledge_has_grants():
    """Correlate an ordinary knowledge row with its active grant records."""
    return select(ResourceGrant.grant_id).outerjoin(TenantGroupInfo, (
        (TenantGroupInfo.group_id == ResourceGrant.group_id)
        & (TenantGroupInfo.tenant_id == ResourceGrant.tenant_id)
        & (TenantGroupInfo.delete_flag == "N")
    )).where(
        ResourceGrant.tenant_id == KnowledgeRecord.tenant_id,
        ResourceGrant.resource_type == ResourceType.KB,
        ResourceGrant.resource_id == KnowledgeRecord.index_name,
        (ResourceGrant.scope == GrantScope.ALL) | (TenantGroupInfo.group_id.is_not(None)),
        ResourceGrant.delete_flag == "N",
    ).exists()


def knowledge_is_private():
    """Match personal knowledge without treating legacy shared rows as private."""
    return ~knowledge_has_grants() & ~_legacy_shared_knowledge()


def is_personal_knowledge(record: dict | None) -> bool:
    """Identify private ordinary tenant knowledge."""
    if not record or not record.get("tenant_id") or record["tenant_id"] == ASSET_OWNER_TENANT_ID:
        return False
    if record.get("knowledge_sources") == "datamate":
        return False
    if "knowledge_grants" not in record:
        attach_knowledge_grants([record])
    return not record["knowledge_grants"] and not record.get("legacy_shared_knowledge")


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
