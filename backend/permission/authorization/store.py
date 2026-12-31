# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Database adapter that feeds ``role_permission_t`` into the authz SDK.

The SDK owns the decision logic and knows nothing about the database. This
module reads the whole table with one query and registers that loader with the
SDK when the permissions package is imported.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List

from nexent.authz import configure
from nexent.authz.table import configure_version_probe

logger = logging.getLogger(__name__)


def load_role_permission_rows() -> List[Dict[str, Any]]:
    """Read every role permission row with one query.

    The database model import is intentionally lazy: importing the permission
    adapters must stay lightweight for callers that never touch the database.
    """
    from infrastructure.rdb.account_record import RolePermission
    from infrastructure.rdb.client import get_db_session
    from infrastructure.rdb.orm import as_dict

    with get_db_session() as session:
        return [as_dict(row) for row in session.query(RolePermission).all()]


_registered = False

# Cross-process permission revision. Role writes bump this Redis counter so
# every replica's throttled version probe notices the change and reloads its
# snapshot; without Redis the local refresh still applies and other processes
# pick changes up on their next full load.
REVISION_KEY = "nexent:authz:permission_revision:v1"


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
    from infrastructure.redis.client import get_redis_client

    client = get_redis_client()
    if client is None:
        return None
    try:
        value = client.get(REVISION_KEY)
        return int(value) if value is not None else 0
    except Exception:
        return None


def register() -> None:
    """Register the loader and the cross-process version probe once per process."""
    global _registered
    if not _registered:
        configure(load_role_permission_rows)
        configure_version_probe(_permission_revision)
        _registered = True
