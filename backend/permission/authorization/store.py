# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Database adapter that feeds ``role_permission_t`` into the authz SDK.

The SDK owns the decision logic and knows nothing about the database. This
module reads the whole table with one query and registers that loader with the
SDK when the permissions package is imported.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List

from nexent.authz import configure
from nexent.authz.table import configure_version_probe

logger = logging.getLogger(__name__)


def load_role_permission_rows() -> List[Dict[str, Any]]:
    """Read the resource permission rows needed by the in-memory table.

    Only the five columns consumed by the authz table and RESOURCE rows are
    projected, keeping the lazy full-table reload bounded as role catalogs grow.
    The database model import stays lazy for callers that never touch the
    database.
    """
    from sqlalchemy import select

    from infrastructure.rdb.account_record import RolePermission
    from infrastructure.rdb.client import get_db_session

    columns = (
        RolePermission.user_role,
        RolePermission.permission_category,
        RolePermission.permission_type,
        RolePermission.permission_subtype,
        RolePermission.tenant_id,
    )
    statement = select(*columns).where(RolePermission.permission_category == "RESOURCE")
    with get_db_session() as session:
        return [dict(row._mapping) for row in session.execute(statement)]


_registered = False

# Cross-process permission revision. Role writes bump this Redis counter so
# every replica's throttled version probe notices the change and reloads its
# snapshot; without Redis the local refresh still applies and other processes
# pick changes up on their next full load.
REVISION_KEY = "nexent:authz:permission_revision:v1"

# A failed request-path probe should not add a Redis timeout to every
# permission check once the SDK's five-second probe interval has elapsed.
_REVISION_FAILURE_COOLDOWN_SECONDS = 30.0
_revision_retry_at = 0.0


def bump_permission_revision() -> None:
    """Publish a role-permission change to all processes (best effort)."""
    from infrastructure.redis.client import get_redis_client

    client = get_redis_client()
    if client is None:
        return
    try:
        client.incr(REVISION_KEY)
    except Exception:
        logger.warning("Failed to bump the permission revision; replicas may lag until reload")


def _permission_revision() -> int | None:
    """Read the revision, skipping probes briefly after a failed Redis call."""
    global _revision_retry_at
    now = time.monotonic()
    if now < _revision_retry_at:
        return None

    from infrastructure.redis.client import get_redis_client

    client = get_redis_client()
    if client is None:
        return None
    try:
        value = client.get(REVISION_KEY)
        revision = int(value) if value is not None else 0
    except Exception:
        _revision_retry_at = time.monotonic() + _REVISION_FAILURE_COOLDOWN_SECONDS
        logger.warning(
            "Permission revision probe failed; retrying in %.0f seconds",
            _REVISION_FAILURE_COOLDOWN_SECONDS,
            exc_info=True,
        )
        return None
    _revision_retry_at = 0.0
    return revision


def register() -> None:
    """Register the loader and the cross-process version probe once per process."""
    global _registered
    if not _registered:
        configure(load_role_permission_rows)
        configure_version_probe(_permission_revision)
        _registered = True
