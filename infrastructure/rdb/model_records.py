# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, desc, func, insert, select, update

from contracts.constants.constants import DEFAULT_EXPECTED_CHUNK_SIZE, DEFAULT_MAXIMUM_CHUNK_SIZE
from contracts.model.requests import filter_extra_params
from infrastructure.rdb.orm import as_dict
from infrastructure.rdb.client import db_client, get_db_session
from infrastructure.rdb.model_record import ModelRecord
from infrastructure.rdb.audit_fields import add_creation_tracking, add_update_tracking
from permission.authorization import grant_storage
from permission.authorization.grants import ResourceType
from permission.authorization.model_grants import save_model_grant

logger = logging.getLogger("infrastructure.rdb.model_records")


def create_resolved_model_record(*args, **kwargs):
    """Create a resolved outlet through the transactional storage implementation."""
    from infrastructure.rdb.outlets import create_resolved_model_record as create_resolved
    return create_resolved(*args, **kwargs)


def get_resolved_model_record(*args, **kwargs):
    """Load a tenant-owned resolved outlet without applying legacy parameter filters."""
    from infrastructure.rdb.outlets import get_resolved_model_record as get_resolved
    return get_resolved(*args, **kwargs)


def update_resolved_model_record(*args, **kwargs):
    """Update a resolved outlet with an expected configuration revision."""
    from infrastructure.rdb.outlets import update_resolved_model_record as update_resolved
    return update_resolved(*args, **kwargs)


def create_model_record(model_data: Dict[str, Any], user_id: str, tenant_id: str) -> bool:
    """
    Create a model record

    Args:
        model_data: Dictionary containing model data
        user_id: Reserved parameter for filling created_by and updated_by fields
        tenant_id: Optional tenant ID, defaults to "tenant_id" if None or empty

    Returns:
        bool: Whether the operation was successful
    """
    with get_db_session() as session:
        # Data cleaning
        cleaned_data = db_client.clean_string_values({key: value for key, value in model_data.items() if key != "grant"})

        # Add creation timestamp
        cleaned_data["create_time"] = func.current_timestamp()
        if user_id:
            cleaned_data = add_creation_tracking(cleaned_data, user_id)

        # Add tenant_id to cleaned_data
        if tenant_id is not None:
            cleaned_data["tenant_id"] = tenant_id

        # v2.6.0: filter extra_params to only allowed keys for this model type.
        # temperature and top_p flow through as dedicated columns (like W1 fields).
        extra_params = cleaned_data.get("extra_params")
        if extra_params is not None:
            model_type = cleaned_data.get("model_type")
            cleaned_data["extra_params"] = filter_extra_params(model_type, extra_params)

        # Build the insert statement
        stmt = insert(ModelRecord).values(cleaned_data).returning(ModelRecord.model_id)

        # Execute the insert statement
        model_id = session.execute(stmt).scalar_one()
        save_model_grant(session, tenant_id=tenant_id, model_id=model_id, actor_id=user_id, grant=model_data.get("grant"))
        return True


def update_model_record(
    model_id: int, update_data: Dict[str, Any], user_id: Optional[str] = None, tenant_id: Optional[str] = None,
    *, db_session=None,
) -> bool:
    """
    Update a model record

    Args:
        model_id: Model ID
        update_data: Dictionary containing update data
        user_id: Reserved parameter for filling updated_by field
        tenant_id: Tenant ID

    Returns:
        bool: Whether the operation was successful
    """
    with get_db_session(db_session) as session:
        # Data cleaning
        cleaned_data = db_client.clean_string_values({key: value for key, value in update_data.items() if key != "grant"})

        # Add update timestamp
        cleaned_data["update_time"] = func.current_timestamp()
        if user_id:
            cleaned_data = add_update_tracking(cleaned_data, user_id)

        conditions = [ModelRecord.model_id == model_id, ModelRecord.delete_flag == "N"]
        if tenant_id is not None:
            conditions.append(ModelRecord.tenant_id == tenant_id)

        # v2.6.0: filter extra_params to only allowed keys for this model type.
        # When model_type is not part of the update payload, look it up from the
        # existing record so filtering still applies.
        extra_params = cleaned_data.get("extra_params")
        if extra_params is not None:
            model_type = cleaned_data.get("model_type")
            if model_type is None:
                model_type = session.scalars(
                    select(ModelRecord.model_type).where(*conditions)
                ).first()
            cleaned_data["extra_params"] = filter_extra_params(model_type, extra_params)

        # Build the update statement
        stmt = update(ModelRecord).where(*conditions).values(cleaned_data)

        # Execute the update statement
        result = session.execute(stmt)
        if update_data.get("grant") is not None:
            if not result.rowcount:
                raise LookupError("Model not found")
            if tenant_id is None:
                raise ValueError("A tenant is required to update model grants")
            save_model_grant(
                session, tenant_id=tenant_id, model_id=model_id, actor_id=user_id, grant=update_data["grant"],
            )

        return result.rowcount > 0


def fail_detecting_models_on_startup(*, db_session=None) -> int:
    """Clear interrupted checks without claiming the model failed a completed probe."""
    with get_db_session(db_session) as session:
        result = session.execute(
            update(ModelRecord)
            .where(
                ModelRecord.connect_status == "detecting",
                ModelRecord.delete_flag == "N",
            )
            .values(
                connect_status="not_detected",
                update_time=func.current_timestamp(),
            )
        )
        return int(result.rowcount or 0)


def delete_model_record(model_id: int, user_id: str, tenant_id: str) -> bool:
    """
    Delete a model record (soft delete) and update the update timestamp

    Args:
        model_id: Model ID
        user_id: Reserved parameter for filling updated_by field
        tenant_id: Tenant ID

    Returns:
        bool: Whether the operation was successful
    """
    with get_db_session() as session:
        # Prepare update data for soft delete
        update_data = {"delete_flag": "Y", "update_time": func.current_timestamp()}
        if user_id:
            update_data = add_update_tracking(update_data, user_id)

        # Build the update statement
        stmt = update(ModelRecord).where(
            ModelRecord.model_id == model_id,
            ModelRecord.tenant_id == tenant_id,
            ModelRecord.delete_flag == "N",
        ).values(update_data)

        # Execute the update statement
        result = session.execute(stmt)

        # Check if any rows were affected
        if result.rowcount > 0:
            grant_storage.delete(
                session, tenant_id=tenant_id, resource_type=ResourceType.MODEL, resource_id=str(model_id),
                actor_id=user_id,
            )
        return result.rowcount > 0


def _get_model_records(
    filters: Optional[Dict[str, Any]], tenant_id: str, page: Optional[int] = None, page_size: Optional[int] = None,
) -> tuple[List[Dict[str, Any]], int]:
    """
    Get a list of model records

    Args:
        filters: Dictionary of filter conditions, optional parameter
        tenant_id: Tenant ID

    Returns:
        List[Dict[str, Any]]: List of model records
    """
    with get_db_session() as session:
        # Base query
        stmt = select(ModelRecord).where(ModelRecord.delete_flag == "N")

        if tenant_id:
            stmt = stmt.where(ModelRecord.tenant_id == tenant_id)

        # Add filter conditions
        if filters:
            conditions = []
            for key, value in filters.items():
                if value is None:
                    conditions.append(getattr(ModelRecord, key).is_(None))
                else:
                    conditions.append(getattr(ModelRecord, key) == value)
            stmt = stmt.where(and_(*conditions))

        # Order by creation time descending (newest first)
        stmt = stmt.order_by(desc(ModelRecord.create_time))

        total = None
        if page is not None:
            total = session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
            stmt = stmt.offset((page - 1) * page_size).limit(page_size)
        records = session.scalars(stmt).all()

        # Convert SQLAlchemy model instances to dictionaries and fill default chunk sizes
        result_list = []
        for record in records:
            record_dict = as_dict(record)

            # For embedding models with null chunk sizes (legacy data), fill with defaults
            if record_dict.get("model_type") in ["embedding", "multi_embedding"]:
                if record_dict.get("expected_chunk_size") is None:
                    record_dict["expected_chunk_size"] = DEFAULT_EXPECTED_CHUNK_SIZE
                if record_dict.get("maximum_chunk_size") is None:
                    record_dict["maximum_chunk_size"] = DEFAULT_MAXIMUM_CHUNK_SIZE

            result_list.append(record_dict)

        return result_list, len(result_list) if total is None else total


def get_model_records(filters: Optional[Dict[str, Any]], tenant_id: str) -> List[Dict[str, Any]]:
    """Return all active models, retaining the existing ordering and defaults."""
    return _get_model_records(filters, tenant_id)[0]


def get_model_records_page(
    filters: Optional[Dict[str, Any]], tenant_id: str, page: int, page_size: int,
) -> tuple[List[Dict[str, Any]], int]:
    """Page active models in SQL without loading the tenant's entire catalog."""
    return _get_model_records(filters, tenant_id, page, page_size)


def get_model_by_display_name(display_name: str, tenant_id: str, model_type: str = None) -> Optional[Dict[str, Any]]:
    """
    Get a model record by display name

    Args:
        display_name: Model display name
        tenant_id:
    """
    filters = {"display_name": display_name}

    if model_type:
        filters["model_type"] = (
            "multi_embedding" if model_type in ["multiEmbedding", "multi_embedding"] else model_type
        )

    records = get_model_records(filters, tenant_id)
    if not records:
        return None

    model = records[0]
    return model


def get_models_by_display_name(display_name: str, tenant_id: str) -> List[Dict[str, Any]]:
    """
    Get all model records by display name (for multi_embedding which creates two records)

    Args:
        display_name: Model display name
        tenant_id: Tenant ID

    Returns:
        List[Dict[str, Any]]: List of model records with the same display_name
    """
    filters = {"display_name": display_name}
    return get_model_records(filters, tenant_id)


def get_model_id_by_display_name(display_name: str, tenant_id: str, model_type: str = None) -> Optional[int]:
    """
    Get a model ID by display name

    Args:
        display_name: Model display name
        tenant_id: tenant_id

    Returns:
        Optional[int]: Model ID
    """
    model = get_model_by_display_name(display_name, tenant_id, model_type)
    return model["model_id"] if model else None


def get_model_by_model_id(model_id: int, tenant_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """
    Get a model record using native SQLAlchemy query.

    Args:
        model_id (int): Model ID
        tenant_id (Optional[str]): Tenant ID, optional

    Returns:
        Optional[Dict[str, Any]]: Model record as a dictionary, or None if not found
    """
    with get_db_session() as session:
        # Build base query
        stmt = select(ModelRecord).where(ModelRecord.model_id == model_id, ModelRecord.delete_flag == "N")

        # If tenant ID is provided, add tenant filter
        if tenant_id:
            stmt = stmt.where(ModelRecord.tenant_id == tenant_id)

        # Execute query
        result = session.scalars(stmt).first()

        # If no record is found, return None
        if result is None:
            return None

        # Convert SQLAlchemy model object to dictionary
        result_dict = {key: value for key, value in result.__dict__.items() if not key.startswith("_")}

        # For embedding models with null chunk sizes (legacy data), fill with defaults
        if result_dict.get("model_type") in ["embedding", "multi_embedding"]:
            if result_dict.get("expected_chunk_size") is None:
                result_dict["expected_chunk_size"] = DEFAULT_EXPECTED_CHUNK_SIZE
            if result_dict.get("maximum_chunk_size") is None:
                result_dict["maximum_chunk_size"] = DEFAULT_MAXIMUM_CHUNK_SIZE

        return result_dict


def get_model_by_model_id_ignore_delete(model_id: int, tenant_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """
    Get a model record without filtering by delete_flag.

    Used when checking whether a previously selected model has been deleted
    (e.g., for tools that store a selected_model_id in their params).

    Args:
        model_id (int): Model ID
        tenant_id (Optional[str]): Tenant ID, optional

    Returns:
        Optional[Dict[str, Any]]: Model record as a dictionary, or None if not found
    """
    with get_db_session() as session:
        stmt = select(ModelRecord).where(ModelRecord.model_id == model_id)
        if tenant_id:
            stmt = stmt.where(ModelRecord.tenant_id == tenant_id)
        result = session.scalars(stmt).first()
        if result is None:
            return None
        result_dict = {key: value for key, value in result.__dict__.items() if not key.startswith("_")}
        if result_dict.get("model_type") in ["embedding", "multi_embedding"]:
            if result_dict.get("expected_chunk_size") is None:
                result_dict["expected_chunk_size"] = DEFAULT_EXPECTED_CHUNK_SIZE
            if result_dict.get("maximum_chunk_size") is None:
                result_dict["maximum_chunk_size"] = DEFAULT_MAXIMUM_CHUNK_SIZE
        return result_dict


def get_models_by_tenant_factory_type(tenant_id: str, model_factory: str, model_type: str) -> List[Dict[str, Any]]:
    """
    Get all model database records matching tenant_id, model_factory, and model_type.
    """
    filters = {"model_factory": model_factory, "model_type": model_type}
    return get_model_records(filters, tenant_id)


def get_capacity_model_records(model_types: set[str], tenant_id: str) -> List[dict]:
    """Read only fields consumed by capacity coverage, with SQL type filtering."""
    statement = select(
        ModelRecord.model_id, ModelRecord.model_name, ModelRecord.model_repo,
        ModelRecord.model_factory, ModelRecord.model_type, ModelRecord.base_url,
        ModelRecord.max_tokens, ModelRecord.context_window_tokens, ModelRecord.max_output_tokens,
    ).where(ModelRecord.delete_flag == "N", ModelRecord.model_type.in_(model_types))
    if tenant_id:
        statement = statement.where(ModelRecord.tenant_id == tenant_id)
    with get_db_session() as session:
        rows = session.execute(statement.order_by(ModelRecord.create_time.desc())).mappings().all()
        return [dict(row) for row in rows]


def get_model_records_by_ids(model_ids: List[int]) -> Dict[int, Dict[str, Any]]:
    """Load complete frozen profiles and list flags without model credentials."""
    if not model_ids:
        return {}
    credentials = {"api_key", "http_headers", "model_appid", "access_token"}
    with get_db_session() as session:
        columns = [column for column in ModelRecord.__table__.columns if column.key not in credentials]
        rows = session.execute(select(*columns).where(ModelRecord.model_id.in_(model_ids))).mappings().all()
        return {row["model_id"]: dict(row) for row in rows}


def get_valid_model_ids(model_ids: List[int], tenant_id: str) -> List[int]:
    """
    Filter model IDs to only include those that are not soft-deleted (delete_flag='N').

    When a model is deleted from model management, its delete_flag is set to 'Y'.
    This function ensures that only valid (non-deleted) model IDs are returned,
    preserving the order of the input model_ids.

    Args:
        model_ids: List of model IDs to filter
        tenant_id: Tenant ID for filtering

    Returns:
        List[int]: Filtered list of valid model IDs in original order
    """
    if not model_ids:
        return []

    with get_db_session() as session:
        stmt = select(ModelRecord.model_id).where(ModelRecord.model_id.in_(model_ids), ModelRecord.delete_flag == "N")
        valid_ids = session.scalars(stmt).all()
        valid_ids_set = set(valid_ids)

        return [mid for mid in model_ids if mid in valid_ids_set]


def get_model_by_name_factory(model_name: str, model_factory: str, tenant_id: str) -> Optional[Dict[str, Any]]:
    """
    Get a model record by model_name and model_factory for deduplication.

    Args:
        model_name: Model name (e.g., "deepseek-r1-distill-qwen-14b")
        model_factory: Model factory (e.g., "ModelEngine")
        tenant_id: Tenant ID

    Returns:
        Optional[Dict[str, Any]]: Model record if found, None otherwise
    """
    filters = {"model_name": model_name, "model_factory": model_factory}
    records = get_model_records(filters, tenant_id)
    return records[0] if records else None


def get_created_model_ids(
    display_names: List[str],
    tenant_id: str,
    model_type: Optional[str] = None,
) -> set:
    """Resolve the ids of freshly created models from their display names.

    create_model_record returns only a bool, so the ids are recovered by
    display-name lookup. An optional model_type restricts the match; for
    multi_embedding creates the embedding twin is included automatically
    (both records share the display name).
    """
    accepted_types = None
    if model_type:
        accepted_types = {model_type}
        if model_type == "multi_embedding":
            accepted_types.add("embedding")
    ids = set()
    for name in display_names:
        if not name:
            continue
        for record in get_models_by_display_name(name, tenant_id):
            if accepted_types is None or record.get("model_type") in accepted_types:
                ids.add(record["model_id"])
    return ids


def deactivate_tenant_models(user_id: str, tenant_id: str) -> int:
    """Soft-delete the tenant's active models in one transaction."""
    with get_db_session() as session:
        stmt = (
            update(ModelRecord)
            .where(ModelRecord.tenant_id == tenant_id, ModelRecord.delete_flag == "N")
            .values(delete_flag="Y", update_time=func.current_timestamp(), updated_by=user_id)
            .returning(ModelRecord.model_id)
        )
        deleted_ids = session.scalars(stmt).all()
        for model_id in deleted_ids:
            grant_storage.delete(
                session, tenant_id=tenant_id, resource_type=ResourceType.MODEL, resource_id=str(model_id),
                actor_id=user_id,
            )
        return len(deleted_ids)
