# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import func, text
from sqlalchemy.exc import SQLAlchemyError

from infrastructure.system_configuration.runtime import get_config_snapshot
from contracts.constants.constants import ASSET_OWNER_TENANT_ID, VALID_SUMMARY_FREQUENCIES
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, DuplicateError, ValidationError
from contracts.knowledge import KnowledgeBaseGrantRequest
from contracts.roles import has_any_role, normalize_roles
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.account_record import UserTenant
from infrastructure.rdb.knowledge_search_records import KnowledgeRecord, knowledge_has_grants
from infrastructure.rdb.orm import as_dict
from management.utils.serialization import convert_list_to_string, convert_string_to_list
from permissions import grant_storage
from permissions.grants import GrantScope, ResourceType

logger = logging.getLogger("knowledge_db")

_PRIVILEGED_KNOWLEDGE_ROLES = {
    "DEV",
    "ADMIN",
    "SU",
    "SUPER_ADMIN",
    "ASSET_OWNER",
}


def _count_or_zero(value: Any) -> int:
    """Keep lightweight database doubles harmless while preserving real counts."""
    return value if isinstance(value, int) else 0


def _get_user_role_in_session(session, user_id: Optional[str], tenant_id: Optional[str]) -> str:
    """Resolve the creator role inside the same transaction as the quota check."""
    if not user_id or not tenant_id:
        return "USER"
    try:

        role = (
            session.query(UserTenant.roles)
            .filter(
                UserTenant.user_id == user_id,
                UserTenant.tenant_id == tenant_id,
                UserTenant.delete_flag == "N",
            )
            .scalar()
        )
    except Exception:
        logger.exception("Failed to resolve knowledge-base creator role")
        return "USER"
    return normalize_roles(role or "USER")


def _raise_knowledge_limit_error(scope: str, limit: int, current_count: int, role: str = None) -> None:
    """Raise a structured error that preserves the applicable limit for the UI."""
    subject = "tenant" if scope == "tenant" else "user"
    details = {
        "resource": "knowledge_bases",
        "scope": scope,
        "limit": limit,
        "current_count": current_count,
    }
    if role:
        details["role"] = role
    raise AppException(
        ErrorCode.KNOWLEDGE_RESOURCE_EXCEEDED,
        f"Knowledge base {subject} limit reached: maximum {limit} knowledge bases per {subject}",
        details=details,
    )


def _enforce_knowledge_limits(session, tenant_id: Optional[str], user_id: Optional[str]) -> None:
    """Enforce tenant and creator knowledge-base limits before inserting a record."""
    if not tenant_id:
        return

    snapshot = get_config_snapshot()

    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
        {"lock_key": f"knowledge-tenant-limit:{tenant_id}"},
    )
    tenant_count = _count_or_zero(
        session.query(KnowledgeRecord)
        .filter(
            KnowledgeRecord.tenant_id == tenant_id,
            KnowledgeRecord.delete_flag != "Y",
        )
        .count()
    )
    if tenant_count >= snapshot.get("MAX_KNOWLEDGE_BASES_PER_TENANT"):
        _raise_knowledge_limit_error("tenant", snapshot.get("MAX_KNOWLEDGE_BASES_PER_TENANT"), tenant_count)

    if not user_id:
        return
    role = _get_user_role_in_session(session, user_id, tenant_id)
    user_limit = (
        snapshot.get("MAX_PRIVILEGED_KNOWLEDGE_BASES_PER_USER")
        if has_any_role(role, _PRIVILEGED_KNOWLEDGE_ROLES)
        else snapshot.get("MAX_KNOWLEDGE_BASES_PER_USER")
    )
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
        {"lock_key": f"knowledge-user-limit:{tenant_id}:{user_id}"},
    )
    user_count = _count_or_zero(
        session.query(KnowledgeRecord)
        .filter(
            KnowledgeRecord.tenant_id == tenant_id,
            KnowledgeRecord.created_by == user_id,
            KnowledgeRecord.delete_flag != "Y",
        )
        .count()
    )
    if user_count >= user_limit:
        _raise_knowledge_limit_error("user", user_limit, user_count, role)


def _save_knowledge_grants(session, record, query):
    grant: KnowledgeBaseGrantRequest | None = query.get("grant")
    if grant is None and query.get("group_ids") is None and not query.get("ingroup_permission"):
        return
    if grant is not None and not record.tenant_id:
        raise ValidationError("Knowledge base grants require a resource tenant")
    if grant is None:
        action = {"EDIT": "edit", "READ_ONLY": "view", "": "view"}.get(record.ingroup_permission or "")
        items = [(group_id, action) for group_id in dict.fromkeys(
            _knowledge_group_ids(record.group_ids),
        )] if action else []
    else:
        items = [(item.group_id, item.action) for item in grant.items]
        # Maintain a conservative summary for clients that still read the old fields.
        supported = [(group_id, action) for group_id, action in items if action in {"view", "edit"}]
        record.group_ids = convert_list_to_string([group_id for group_id, _ in supported])
        record.ingroup_permission = (
            ("EDIT" if all(action == "edit" for _, action in supported) else "READ_ONLY")
            if supported else "PRIVATE"
        )
    if record.tenant_id:
        grant_storage.replace(
            session, tenant_id=record.tenant_id, resource_type=ResourceType.KB,
            resource_id=record.index_name, actor_id=query.get("updated_by") or query.get("user_id") or "",
            scope=GrantScope.GROUPS, items=items,
        )


def _knowledge_group_ids(group_ids):
    return group_ids if isinstance(group_ids, list) else convert_string_to_list(group_ids)


def _create_knowledge_record_in_session(session, query: Dict[str, Any]) -> Dict[str, Any]:
    """Create a knowledge record using an existing transaction."""
    tenant_id = query.get("tenant_id")
    user_id = query.get("user_id")
    _enforce_knowledge_limits(session, tenant_id, user_id)

    raw_knowledge_name = query.get("knowledge_name") or query.get("index_name")
    knowledge_name = raw_knowledge_name.strip() if isinstance(raw_knowledge_name, str) else raw_knowledge_name
    _lock_and_check_knowledge_name(session, tenant_id, knowledge_name)
    group_ids = query.get("group_ids")
    data: Dict[str, Any] = {
        "knowledge_describe": query.get("knowledge_describe", ""),
        "created_by": user_id,
        "updated_by": user_id,
        "knowledge_sources": query.get("knowledge_sources", "elasticsearch"),
        "tenant_id": tenant_id,
        "embedding_model_name": query.get("embedding_model_name"),
        "embedding_model_id": query.get("embedding_model_id"),
        "knowledge_name": knowledge_name,
        "group_ids": convert_list_to_string(group_ids) if isinstance(group_ids, list) else group_ids,
        "ingroup_permission": query.get("ingroup_permission"),
        "preserve_source_file": query.get("preserve_source_file", True),
    }
    if "quota_limit_bytes" in query:
        data["quota_limit_bytes"] = query["quota_limit_bytes"]
    explicit_index_name = query.get("index_name")
    if explicit_index_name:
        data["index_name"] = explicit_index_name

    new_record = KnowledgeRecord(**data)
    session.add(new_record)
    session.flush()
    if not explicit_index_name:
        new_record.index_name = _generate_index_name(new_record.knowledge_id)
        session.flush()
    _save_knowledge_grants(session, new_record, query)
    return {
        "knowledge_id": new_record.knowledge_id,
        "index_name": new_record.index_name,
        "knowledge_name": new_record.knowledge_name,
    }


def _lock_and_check_knowledge_name(session, tenant_id: Optional[str], knowledge_name: Optional[str]) -> None:
    """Serialize and validate tenant-scoped knowledge base name creation."""
    if not tenant_id or not knowledge_name:
        return

    lock_key = f"knowledge-name:{tenant_id}:{knowledge_name}"
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
        {"lock_key": lock_key},
    )
    existing_record = (
        session.query(KnowledgeRecord.knowledge_id)
        .filter(
            KnowledgeRecord.tenant_id == tenant_id,
            KnowledgeRecord.knowledge_name == knowledge_name,
            KnowledgeRecord.delete_flag != "Y",
        )
        .first()
    )
    if existing_record is not None:
        raise DuplicateError(f"Knowledge base name '{knowledge_name}' already exists")


def _generate_index_name(knowledge_id: int) -> str:
    """
    Generate a new internal index_name based on knowledge_id and a UUID suffix.
    The suffix contains only digits and lowercase letters.
    """
    suffix = uuid.uuid4().hex
    return f"{knowledge_id}-{suffix}"


def create_knowledge_record(query: Dict[str, Any]) -> Dict[str, Any]:
    """
    Create a knowledge base record

    Args:
        query: Dictionary containing all knowledge base data, must include:
            - index_name: Knowledge base name
            - knowledge_describe: Knowledge base description
            - knowledge_status: Knowledge base status
            - user_id: Optional user ID for created_by and updated_by fields
            - tenant_id: Optional tenant ID for created_by and updated_by fields
            - embedding_model_name: embedding model name for the knowledge base
            - preserve_source_file: whether to preserve uploaded source documents (optional)

    Returns:
        Dict[str, Any]: Dictionary with at least 'knowledge_id' and 'index_name'
    """
    try:
        with get_db_session() as session:
            return _create_knowledge_record_in_session(session, query)
    except SQLAlchemyError as e:
        raise e


def upsert_knowledge_record(query: Dict[str, Any]) -> Dict[str, Any]:
    """
    Create or update a knowledge base record (upsert operation).
    If a record with the same index_name and tenant_id exists, update it.
    Otherwise, create a new record.

    Args:
        query: Dictionary containing knowledge base data, must include:
            - index_name: Knowledge base name (used as unique identifier)
            - tenant_id: Tenant ID
            - knowledge_name: User-facing knowledge base name
            - knowledge_describe: Knowledge base description
            - knowledge_sources: Knowledge base sources (optional, default 'elasticsearch')
            - embedding_model_name: Embedding model name
            - user_id: User ID for created_by and updated_by fields

    Returns:
        Dict[str, Any]: Dictionary with 'knowledge_id' and 'index_name'
    """
    try:
        with get_db_session() as session:
            # Check if record exists
            existing_record = (
                session.query(KnowledgeRecord)
                .filter(
                    KnowledgeRecord.index_name == query["index_name"],
                    KnowledgeRecord.tenant_id == query["tenant_id"],
                    KnowledgeRecord.delete_flag != "Y",
                )
                .first()
            )

            if existing_record:
                # Update existing record
                existing_record.knowledge_name = query.get("knowledge_name") or query.get("index_name")
                existing_record.knowledge_describe = query.get("knowledge_describe", "")
                existing_record.knowledge_sources = query.get("knowledge_sources", "elasticsearch")
                existing_record.embedding_model_name = query.get("embedding_model_name")
                existing_record.embedding_model_id = query.get("embedding_model_id")
                existing_record.updated_by = query.get("user_id")
                existing_record.update_time = func.current_timestamp()

                # Update per-KB soft quota if provided
                if "quota_limit_bytes" in query:
                    existing_record.quota_limit_bytes = query["quota_limit_bytes"]

                session.flush()
                session.commit()
                return {
                    "knowledge_id": existing_record.knowledge_id,
                    "index_name": existing_record.index_name,
                    "knowledge_name": existing_record.knowledge_name,
                }
            else:
                # Create in the same transaction as the existence check so the
                # name lock and resource limits cannot be bypassed concurrently.
                return _create_knowledge_record_in_session(session, query)

    except SQLAlchemyError as e:
        raise e


def update_knowledge_record(query: Dict[str, Any]) -> bool:
    """
    Update a knowledge base record

    Args:
        query: Dictionary containing update data, must include:
            - index_name: Knowledge base index name (used as unique identifier)
            - knowledge_name: New user-facing knowledge base name (optional)
            - knowledge_describe: Knowledge base description (optional)
            - ingroup_permission: Permission level - EDIT, READ_ONLY, or PRIVATE (optional)
            - group_ids: List of group IDs to assign (optional)
            - preserve_source_file: Whether processing retains original documents (optional)
            - user_id: Optional user ID for updated_by field

    Returns:
        bool: Whether the operation was successful
    """
    try:
        with get_db_session() as session:
            record = (
                session.query(KnowledgeRecord)
                .filter(KnowledgeRecord.index_name == query["index_name"], KnowledgeRecord.delete_flag != "Y")
                .with_for_update()
                .first()
            )

            if not record:
                return False

            grant_changed = query.get("grant") is not None or (
                query.get("ingroup_permission") is not None
                and query["ingroup_permission"] != record.ingroup_permission
            ) or (
                query.get("group_ids") is not None
                and set(_knowledge_group_ids(query["group_ids"])) != set(_knowledge_group_ids(record.group_ids))
            )
            record.update_time = func.current_timestamp()

            # Update knowledge name
            if query.get("knowledge_name"):
                record.knowledge_name = query["knowledge_name"]

            # Update description
            if query.get("knowledge_describe"):
                record.knowledge_describe = query["knowledge_describe"]

            # Update permission
            if query.get("ingroup_permission"):
                record.ingroup_permission = query["ingroup_permission"]

            # Update group IDs
            if query.get("group_ids") is not None:
                record.group_ids = convert_list_to_string(_knowledge_group_ids(query["group_ids"]))

            # Update per-KB soft quota
            if "quota_limit_bytes" in query:
                record.quota_limit_bytes = query["quota_limit_bytes"]
            if query.get("preserve_source_file") is not None:
                record.preserve_source_file = query["preserve_source_file"]

            # Update timestamp and user
            if query.get("updated_by") or query.get("user_id"):
                record.updated_by = query.get("updated_by") or query["user_id"]

            if grant_changed:
                _save_knowledge_grants(session, record, query)
            session.flush()
            return True
    except SQLAlchemyError as e:
        raise e


def delete_knowledge_record(query: Dict[str, Any]) -> bool:
    """
    Delete a knowledge base record (soft delete)

    Args:
        query: Dictionary containing delete data, must include:
            - index_name: Knowledge base name
            - user_id: Optional user ID for updated_by field

    Returns:
        bool: Whether the operation was successful
    """
    try:
        with get_db_session() as session:
            # Find the record to update
            record = (
                session.query(KnowledgeRecord)
                .filter(KnowledgeRecord.index_name == query["index_name"], KnowledgeRecord.delete_flag != "Y")
                .with_for_update()
                .first()
            )

            if not record:
                return False

            # Update record for soft delete
            record.delete_flag = "Y"
            record.update_time = func.current_timestamp()
            if query.get("user_id"):
                record.updated_by = query["user_id"]

            if record.tenant_id:
                grant_storage.delete(
                    session, tenant_id=record.tenant_id, resource_type=ResourceType.KB, resource_id=record.index_name,
                )
            session.flush()
            return True
    except SQLAlchemyError as e:
        raise e


def get_knowledge_records_for_tag_read(tenant_id: str, index_names: list[str]) -> list[dict]:
    """Read active knowledge-base records for one authenticated tenant page."""
    if not index_names:
        return []
    with get_db_session() as session:
        records = (
            session.query(KnowledgeRecord)
            .filter(
                KnowledgeRecord.tenant_id == tenant_id,
                KnowledgeRecord.delete_flag != "Y",
                KnowledgeRecord.index_name.in_(index_names),
            )
            .all()
        )
        return [as_dict(record) for record in records]


def get_knowledge_metadata_by_index_names(index_names: List[str]) -> List[Dict[str, Any]]:
    """Read active metadata in bulk after the caller has authorized the indices."""
    if not index_names:
        return []
    with get_db_session() as session:
        records = session.query(KnowledgeRecord).filter(
            KnowledgeRecord.delete_flag != 'Y',
            KnowledgeRecord.index_name.in_(index_names),
        ).all()
        return [as_dict(record) for record in records]


def get_knowledge_record(query: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Get a knowledge base record

    Args:
        query: Dictionary containing filter conditions, optional parameter.
               If 'tenant_id' is provided, it will filter by tenant.
               If 'tenant_id' is not provided, it will search across all tenants.

    Returns:
        Dict[str, Any]: Knowledge base record
    """
    try:
        with get_db_session() as session:
            db_query = session.query(KnowledgeRecord).filter(
                KnowledgeRecord.delete_flag != "Y",
            )

            # Support both index_name and knowledge_name queries
            if "index_name" in query:
                db_query = db_query.filter(KnowledgeRecord.index_name == query["index_name"])
            elif "knowledge_name" in query:
                db_query = db_query.filter(KnowledgeRecord.knowledge_name == query["knowledge_name"])

            # Add tenant_id filter only if it is provided in the query
            if "tenant_id" in query and query["tenant_id"] is not None:
                db_query = db_query.filter(KnowledgeRecord.tenant_id == query["tenant_id"])

            result = db_query.first()

            if result:
                return as_dict(result)
            return {}
    except SQLAlchemyError as e:
        raise e


def get_knowledge_info_by_knowledge_ids(knowledge_ids: List[str]) -> List[Dict[str, Any]]:
    try:
        with get_db_session() as session:
            result = (
                session.query(KnowledgeRecord)
                .filter(KnowledgeRecord.knowledge_id.in_(knowledge_ids), KnowledgeRecord.delete_flag != "Y")
                .all()
            )
            knowledge_info = []
            for item in result:
                knowledge_info.append(
                    {
                        "knowledge_id": item.knowledge_id,
                        "index_name": item.index_name,
                        "knowledge_name": item.knowledge_name,
                        "knowledge_sources": item.knowledge_sources,
                        "embedding_model_name": item.embedding_model_name,
                    }
                )
            return knowledge_info
    except SQLAlchemyError as e:
        raise e


def get_knowledge_info_by_ids_and_tenant(
    knowledge_ids: List[int],
    tenant_id: str,
) -> List[Dict[str, Any]]:
    """Return active local knowledge bases within one tenant, preserving input order."""
    if not knowledge_ids:
        return []
    try:
        with get_db_session() as session:
            records = (
                session.query(KnowledgeRecord)
                .filter(
                    KnowledgeRecord.knowledge_id.in_(knowledge_ids),
                    KnowledgeRecord.tenant_id == tenant_id,
                    KnowledgeRecord.delete_flag != "Y",
                )
                .all()
            )
            by_id = {record.knowledge_id: record for record in records}
            result = []
            for knowledge_id in knowledge_ids:
                record = by_id.get(knowledge_id)
                if record is None:
                    continue
                result.append(
                    {
                        "knowledge_id": record.knowledge_id,
                        "index_name": record.index_name,
                        "knowledge_name": record.knowledge_name,
                        "knowledge_sources": record.knowledge_sources,
                        "embedding_model_name": record.embedding_model_name,
                        "embedding_model_id": record.embedding_model_id,
                    }
                )
            return result
    except SQLAlchemyError as exc:
        raise exc


def get_knowledge_ids_by_index_names(index_names: List[str]) -> List[str]:
    try:
        with get_db_session() as session:
            result = (
                session.query(KnowledgeRecord.knowledge_id)
                .filter(KnowledgeRecord.index_name.in_(index_names), KnowledgeRecord.delete_flag != "Y")
                .all()
            )
            return [item.knowledge_id for item in result]
    except SQLAlchemyError as e:
        raise e


def get_knowledge_info_by_tenant_id(
    tenant_id: str,
    ordered: bool = False,
) -> List[Dict[str, Any]]:
    try:
        with get_db_session() as session:
            query = session.query(KnowledgeRecord).filter(
                KnowledgeRecord.tenant_id == tenant_id, KnowledgeRecord.delete_flag != "Y"
            )
            if ordered:
                query = query.order_by(
                    KnowledgeRecord.update_time.desc(),
                    KnowledgeRecord.knowledge_id.desc(),
                    KnowledgeRecord.index_name.desc(),
                )
            result = query.all()
            return [as_dict(item) for item in result]
    except SQLAlchemyError as e:
        raise e


def get_private_knowledge_info_by_tenant_id(tenant_id: str) -> List[Dict[str, Any]]:
    """Get non-deleted PRIVATE knowledge base records for a tenant."""
    with get_db_session() as session:
        result = (
            session.query(KnowledgeRecord)
            .filter(
                KnowledgeRecord.tenant_id == tenant_id,
                KnowledgeRecord.tenant_id != ASSET_OWNER_TENANT_ID,
                KnowledgeRecord.knowledge_sources.is_distinct_from("datamate"),
                ~knowledge_has_grants(),
                KnowledgeRecord.delete_flag != "Y",
            )
            .all()
        )
        return [as_dict(item) for item in result]


def get_private_knowledge_info_by_creator(tenant_id: str, created_by: str) -> List[Dict[str, Any]]:
    """Get non-deleted PRIVATE knowledge base records created by a user."""
    with get_db_session() as session:
        result = (
            session.query(KnowledgeRecord)
            .filter(
                KnowledgeRecord.tenant_id == tenant_id,
                KnowledgeRecord.created_by == created_by,
                KnowledgeRecord.tenant_id != ASSET_OWNER_TENANT_ID,
                KnowledgeRecord.knowledge_sources.is_distinct_from("datamate"),
                ~knowledge_has_grants(),
                KnowledgeRecord.delete_flag != "Y",
            )
            .all()
        )
        return [as_dict(item) for item in result]


def get_knowledge_info_by_tenant_and_source(tenant_id: str, knowledge_sources: str) -> List[Dict[str, Any]]:
    """
    Get knowledge base records by tenant ID and knowledge sources.

    Args:
        tenant_id: Tenant ID to filter by
        knowledge_sources: Knowledge sources to filter by (e.g., 'datamate')

    Returns:
        List[Dict[str, Any]]: List of knowledge base record dictionaries
    """
    try:
        with get_db_session() as session:
            result = (
                session.query(KnowledgeRecord)
                .filter(
                    KnowledgeRecord.tenant_id == tenant_id,
                    KnowledgeRecord.knowledge_sources == knowledge_sources,
                    KnowledgeRecord.delete_flag != "Y",
                )
                .all()
            )
            return [as_dict(item) for item in result]
    except SQLAlchemyError as e:
        raise e


def update_model_name_by_index_name(index_name: str, embedding_model_name: str, tenant_id: str, user_id: str) -> bool:
    try:
        with get_db_session() as session:
            session.query(KnowledgeRecord).filter(
                KnowledgeRecord.index_name == index_name,
                KnowledgeRecord.delete_flag != "Y",
                KnowledgeRecord.tenant_id == tenant_id,
            ).update({"embedding_model_name": embedding_model_name, "updated_by": user_id})
            session.commit()
            return True
    except SQLAlchemyError as e:
        raise e


def update_embedding_model_by_index_name(
    index_name: str, embedding_model_id: int, embedding_model_name: str, tenant_id: str, user_id: str
) -> bool:
    """
    Update the embedding model (both ID and name) for a knowledge base.

    Args:
        index_name: Internal index name of the knowledge base
        embedding_model_id: New embedding model ID
        embedding_model_name: New embedding model name
        tenant_id: Tenant ID
        user_id: User ID making the update

    Returns:
        bool: Whether the update was successful
    """
    try:
        with get_db_session() as session:
            result = (
                session.query(KnowledgeRecord)
                .filter(
                    KnowledgeRecord.index_name == index_name,
                    KnowledgeRecord.delete_flag != "Y",
                    KnowledgeRecord.tenant_id == tenant_id,
                )
                .update(
                    {
                        "embedding_model_id": embedding_model_id,
                        "embedding_model_name": embedding_model_name,
                        "updated_by": user_id,
                    }
                )
            )
            session.commit()
            return result > 0
    except SQLAlchemyError as e:
        raise e


def get_index_name_by_knowledge_name(knowledge_name: str, tenant_id: str) -> str:
    """
    Get the internal index_name from user-facing knowledge_name.

    Args:
        knowledge_name: User-facing knowledge base name
        tenant_id: Tenant ID to filter by

    Returns:
        str: The internal index_name if found

    Raises:
        ValueError: If knowledge base with the given name is not found for the tenant
    """
    try:
        with get_db_session() as session:
            # First try resolving by user-facing knowledge_name.
            result = (
                session.query(KnowledgeRecord)
                .filter(
                    KnowledgeRecord.knowledge_name == knowledge_name,
                    KnowledgeRecord.tenant_id == tenant_id,
                    KnowledgeRecord.delete_flag != "Y",
                )
                .first()
            )
            if result:
                return result.index_name

            # Backward/forward compatibility: if caller already passes internal index_name,
            # accept it directly by resolving on index_name as well.
            index_result = (
                session.query(KnowledgeRecord)
                .filter(
                    KnowledgeRecord.index_name == knowledge_name,
                    KnowledgeRecord.tenant_id == tenant_id,
                    KnowledgeRecord.delete_flag != "Y",
                )
                .first()
            )
            if index_result:
                return index_result.index_name

            raise ValueError(f"Knowledge base '{knowledge_name}' not found for the current tenant")
    except SQLAlchemyError as e:
        raise e


def get_knowledge_name_map_by_index_names(index_names: List[str], tenant_id: str) -> Dict[str, str]:
    """
    Get a mapping from index_name to knowledge_name (display name) for the given index_names.
    Used to build user-friendly knowledge base summaries in prompts.

    Args:
        index_names: List of internal index names
        tenant_id: Tenant that owns the knowledge bases

    Returns:
        Dict[str, str]: Mapping of index_name -> knowledge_name.
                       If a knowledge base is not found in the database,
                       the index_name itself is used as the fallback value.
    """
    if not index_names:
        return {}

    try:
        with get_db_session() as session:
            result = (
                session.query(KnowledgeRecord.index_name, KnowledgeRecord.knowledge_name)
                .filter(
                    KnowledgeRecord.index_name.in_(index_names),
                    KnowledgeRecord.tenant_id == tenant_id,
                    KnowledgeRecord.delete_flag != "Y",
                )
                .all()
            )

            knowledge_name_map = {}
            for row in result:
                knowledge_name_map[row.index_name] = row.knowledge_name

            for index_name in index_names:
                if index_name not in knowledge_name_map:
                    knowledge_name_map[index_name] = index_name

            return knowledge_name_map
    except SQLAlchemyError:
        logger.exception("Query knowledge name map error")
        raise


def update_summary_frequency(index_name: str, summary_frequency: Optional[str], _tenant_id: str, user_id: str) -> bool:
    """Update the auto-summary frequency for a knowledge base."""
    valid_frequencies = VALID_SUMMARY_FREQUENCIES
    if summary_frequency not in valid_frequencies:
        raise ValueError(f"Invalid summary_frequency: {summary_frequency}")
    try:
        with get_db_session() as session:
            record = (
                session.query(KnowledgeRecord)
                .filter(KnowledgeRecord.index_name == index_name, KnowledgeRecord.delete_flag != "Y")
                .first()
            )
            if not record:
                return False
            record.summary_frequency = summary_frequency
            record.updated_by = user_id
            session.commit()
            return True
    except SQLAlchemyError:
        logger.exception("Update summary frequency error")
        raise


def update_last_summary_time(index_name: str):
    """Update last_summary_time to now after a successful summary generation."""

    try:
        with get_db_session() as session:
            record = (
                session.query(KnowledgeRecord)
                .filter(KnowledgeRecord.index_name == index_name, KnowledgeRecord.delete_flag != "Y")
                .first()
            )
            if record:
                record.last_summary_time = datetime.now()
                session.commit()
    except SQLAlchemyError:
        logger.exception("Update last summary time error")
        raise


def update_last_doc_update_time(index_name: str):
    """Update last_doc_update_time to now after document add/delete operation."""

    try:
        with get_db_session() as session:
            record = (
                session.query(KnowledgeRecord)
                .filter(KnowledgeRecord.index_name == index_name, KnowledgeRecord.delete_flag != "Y")
                .first()
            )
            if record:
                record.last_doc_update_time = datetime.now()
                session.commit()
    except SQLAlchemyError:
        logger.exception("Update last doc update time error")
        raise


def get_knowledge_bases_for_auto_summary() -> List[Dict[str, Any]]:
    """Query all knowledge bases with non-null summary_frequency."""
    try:
        with get_db_session() as session:
            records = (
                session.query(KnowledgeRecord)
                .filter(KnowledgeRecord.summary_frequency.isnot(None), KnowledgeRecord.delete_flag != "Y")
                .all()
            )
            return [as_dict(record) for record in records]
    except SQLAlchemyError:
        logger.exception("Get knowledge bases error")
        raise
