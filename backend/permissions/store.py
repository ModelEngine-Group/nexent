# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Database adapter that feeds ``role_permission_t`` into the authz SDK.

The SDK owns the decision logic and knows nothing about the database. This
module reads the whole table with one query and registers that loader with the
SDK when the permissions package is imported.
"""

from __future__ import annotations

from typing import Any, Dict, List

from nexent.authz import configure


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


def register() -> None:
    """Register the loader once per process."""
    global _registered
    if not _registered:
        configure(load_role_permission_rows)
        _registered = True
