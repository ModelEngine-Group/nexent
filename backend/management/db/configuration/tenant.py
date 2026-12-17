# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from infrastructure.rdb.client import get_db_session
from management.db.models import TenantConfig
from management.db.identity.group import add_group
from contracts.constants.constants import ASSET_OWNER_TENANT_ID, DEFAULT_TENANT_ID
from contracts.constants.constants import DEFAULT_GROUP_ID, TENANT_ID, TENANT_NAME
from infrastructure.system_configuration.runtime import get_config_snapshot
from contracts.errors.exceptions import TenantResourceLimitError


logger = logging.getLogger("tenant_config_db")


def _count_real_tenants(session) -> int:
    """Count active tenant identities, excluding virtual/system tenants."""
    return (
        session.query(TenantConfig.tenant_id)
        .filter(
            TenantConfig.config_key == TENANT_ID,
            TenantConfig.delete_flag == "N",
            TenantConfig.tenant_id.isnot(None),
            TenantConfig.tenant_id.notin_(("", DEFAULT_TENANT_ID, ASSET_OWNER_TENANT_ID)),
        )
        .distinct()
        .count()
    )


def get_all_configs_by_tenant_id(tenant_id: str):
    with get_db_session() as session:
        result = (
            session.query(TenantConfig)
            .filter(TenantConfig.tenant_id == tenant_id, TenantConfig.delete_flag == "N")
            .all()
        )

        record_info = []
        for item in result:
            record_info.append(
                {
                    "config_key": item.config_key,
                    "config_value": item.config_value,
                    "tenant_config_id": item.tenant_config_id,
                    "update_time": item.update_time,
                }
            )

        return record_info


def get_configs_by_tenant_id_and_keys(
    tenant_id: str,
    config_keys: List[str],
) -> Dict[str, str]:
    """Return active tenant configuration values for a set of keys."""
    if not config_keys:
        return {}

    with get_db_session() as session:
        result = (
            session.query(TenantConfig)
            .filter(
                TenantConfig.tenant_id == tenant_id,
                TenantConfig.config_key.in_(config_keys),
                TenantConfig.delete_flag == "N",
            )
            .all()
        )
        return {item.config_key: item.config_value for item in result}


def get_tenant_config_info(tenant_id: str, user_id: str, select_key: str):
    with get_db_session() as session:
        result = (
            session.query(TenantConfig)
            .filter(
                TenantConfig.tenant_id == tenant_id,
                TenantConfig.user_id == user_id,
                TenantConfig.config_key == select_key,
                TenantConfig.delete_flag == "N",
            )
            .all()
        )
        record_info = []
        for item in result:
            record_info.append({"config_value": item.config_value, "tenant_config_id": item.tenant_config_id})
        return record_info


def tenant_exists(tenant_id: str, *, db_session=None) -> bool:
    """Return whether a real tenant identity row (TENANT_ID config) exists.

    The identity row is written atomically with tenant creation and soft-deleted
    by the cascade delete, so it is the authoritative existence signal. A
    stale TENANT_NAME-only row does not make a tenant exist.
    """
    with (get_db_session() if db_session is None else get_db_session(db_session)) as session:
        result = (
            session.query(TenantConfig.tenant_id)
            .filter(
                TenantConfig.tenant_id == tenant_id,
                TenantConfig.config_key == TENANT_ID,
                TenantConfig.delete_flag == "N",
            )
            .first()
        )
        return result is not None


def get_existing_tenant_ids(tenant_ids: List[str]) -> List[str]:
    """Return the subset of ids that have a live tenant identity row.

    Batch form of tenant_exists for listing paths: one IN query replaces one
    session per id, and a failure surface of a single query. Ids are returned
    in arbitrary order; callers order/filter as needed.
    """
    if not tenant_ids:
        return []
    with get_db_session() as session:
        rows = (
            session.query(TenantConfig.tenant_id)
            .filter(
                TenantConfig.tenant_id.in_(tenant_ids),
                TenantConfig.config_key == TENANT_ID,
                TenantConfig.delete_flag == "N",
            )
            .distinct()
            .all()
        )
        return [row[0] for row in rows]


def get_single_config_info(tenant_id: str, select_key: str):
    with get_db_session() as session:
        result = (
            session.query(TenantConfig)
            .filter(
                TenantConfig.tenant_id == tenant_id,
                TenantConfig.config_key == select_key,
                TenantConfig.delete_flag == "N",
            )
            .first()
        )

        if result:
            record_info = {
                "config_value": result.config_value,
                "tenant_config_id": result.tenant_config_id,
                # The UI config-save path (set_single_config) stamps the
                # acting user here; auto-backfilled rows leave it empty.
                # Consumers use it to tell "user chose this" from "system
                # picked a placeholder".
                "user_id": result.user_id,
            }

            return record_info
        else:
            return {}


def upsert_single_tenant_setting(tenant_id: str, key: str, value: str, actor_user_id: str) -> None:
    """Serialize the initial insert and later updates of a single tenant setting."""
    with get_db_session() as session:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:setting))"),
            {"setting": f"tenant-config:{tenant_id}:{key}"},
        )
        row = session.query(TenantConfig).filter_by(
            tenant_id=tenant_id, config_key=key, delete_flag="N",
        ).first()
        if row is None:
            row = TenantConfig(
                tenant_id=tenant_id, config_key=key, value_type="single",
                created_by=actor_user_id, delete_flag="N",
            )
            session.add(row)
        row.config_value = value
        row.user_id = actor_user_id
        row.updated_by = actor_user_id


def insert_config(insert_data: Dict[str, Any]):
    with get_db_session() as session:
        try:
            if insert_data.get("config_key") == TENANT_ID:
                session.execute(
                    text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
                    {"lock_key": "tenant-count-limit"},
                )
                tenant_count = _count_real_tenants(session)
                limit = get_config_snapshot().get("MAX_TENANT_COUNT")
                if tenant_count >= limit:
                    error = TenantResourceLimitError(f"Tenant limit reached: maximum {limit} tenants")
                    error.resource = "tenants"
                    error.scope = "platform"
                    error.limit = limit
                    error.current_count = tenant_count
                    raise error
            session.add(TenantConfig(**insert_data))
            session.commit()
            return True
        except SQLAlchemyError as e:
            session.rollback()
            logger.error(f"insert config failed, error: {e}")
            return False


def create_tenant_with_default_group(
    tenant_id: str,
    tenant_name: str,
    created_by: Optional[str] = None,
) -> int:
    """Create the tenant, default group and tag libraries atomically."""
    with get_db_session() as session:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": "tenant-count-limit"},
        )
        tenant_count = _count_real_tenants(session)
        limit = get_config_snapshot().get("MAX_TENANT_COUNT")
        if tenant_count >= limit:
            error = TenantResourceLimitError(f"Tenant limit reached: maximum {limit} tenants")
            error.resource = "tenants"
            error.scope = "platform"
            error.limit = limit
            error.current_count = tenant_count
            raise error

        session.add(
            TenantConfig(
                tenant_id=tenant_id,
                config_key=TENANT_ID,
                config_value=tenant_id,
                created_by=created_by,
                updated_by=created_by,
            )
        )
        # The default group goes through add_group, the single writer of group
        # rows, so it gets the same checks and the same path as every other
        # group instead of a second copy of that logic. None of those checks
        # can refuse a new tenant's first group: MAX_GROUPS_PER_TENANT is
        # validated as a positive integer, so a count of zero is always below
        # the limit, and a tenant without any group has no sibling name to
        # duplicate. The outer session is handed over so add_group borrows this
        # transaction; opening its own would let the tenant and its default
        # group commit separately.
        default_group_id = add_group(
            tenant_id=tenant_id,
            group_name="Default Group",
            group_description="Default group created automatically for new tenant",
            created_by=created_by,
            db_session=session,
        )
        session.add_all(
            [
                TenantConfig(
                    tenant_id=tenant_id,
                    config_key=TENANT_NAME,
                    config_value=tenant_name,
                    created_by=created_by,
                    updated_by=created_by,
                ),
                TenantConfig(
                    tenant_id=tenant_id,
                    config_key=DEFAULT_GROUP_ID,
                    config_value=str(default_group_id),
                    created_by=created_by,
                    updated_by=created_by,
                ),
            ]
        )
        session.execute(
            text("SELECT nexent.provision_unified_tag_management(:tenant_id, :actor)"),
            {"tenant_id": tenant_id, "actor": created_by or "system"},
        )
        return default_group_id


def delete_config_by_tenant_config_id(tenant_config_id: int):
    with get_db_session() as session:
        try:
            session.query(TenantConfig).filter(
                TenantConfig.tenant_config_id == tenant_config_id, TenantConfig.delete_flag == "N"
            ).update({"delete_flag": "Y"})
            session.commit()
            return True
        except SQLAlchemyError as e:
            session.rollback()
            logger.error(f"delete config by tenant config id failed, error: {e}")
            return False


def delete_config(tenant_id: str, user_id: str, select_key: str, config_value: str):
    with get_db_session() as session:
        try:
            session.query(TenantConfig).filter(
                TenantConfig.tenant_id == tenant_id,
                TenantConfig.user_id == user_id,
                TenantConfig.config_key == select_key,
                TenantConfig.config_value == config_value,
                TenantConfig.delete_flag == "N",
            ).update({"delete_flag": "Y"})
            session.commit()
            return True
        except SQLAlchemyError as e:
            session.rollback()
            logger.error(f"delete config failed, error: {e}")
            return False


def update_config_by_tenant_config_id(tenant_config_id: int, update_value: str):
    with get_db_session() as session:
        try:
            session.query(TenantConfig).filter(
                TenantConfig.tenant_config_id == tenant_config_id, TenantConfig.delete_flag == "N"
            ).update({"config_value": update_value})
            session.commit()
            return True
        except SQLAlchemyError as e:
            session.rollback()
            logger.error(f"update config by tenant config id failed, error: {e}")
            return False


def update_config_by_tenant_config_id_and_data(tenant_config_id: int, insert_data: Dict[str, Any]):
    with get_db_session() as session:
        try:
            session.query(TenantConfig).filter(
                TenantConfig.tenant_config_id == tenant_config_id, TenantConfig.delete_flag == "N"
            ).update(insert_data)
            session.commit()
            return True
        except SQLAlchemyError as e:
            session.rollback()
            logger.error(f"update config by tenant config id and data failed, error: {e}")
            return False


def get_all_tenant_ids():
    """
    Get all tenant IDs that have tenant configurations, sorted by creation time descending (newest first).

    Returns:
        List[str]: List of tenant IDs sorted by creation time (newest first)
    """
    with get_db_session() as session:
        # Query tenant_ids grouped by tenant_id, ordered by maximum create_time (newest config creation)
        result = (
            session.query(TenantConfig.tenant_id, func.max(TenantConfig.create_time).label("max_create_time"))
            .filter(TenantConfig.delete_flag == "N")
            .group_by(TenantConfig.tenant_id)
            .order_by(func.max(TenantConfig.create_time).desc())
            .all()
        )

        return [row[0] for row in result]
