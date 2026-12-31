# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorization primitives shared by backend services.

The package keeps no database dependency: the owning service registers a
loader that returns ``role_permission_t`` rows, and the table is lazily loaded
on first use and refreshed after role changes.
"""

from .access import (
    Access,
    PermissionResult,
    allows,
    can_access_full_scope,
    check,
    has_permission,
    resolve,
)
from .table import (
    PermissionTableUnavailable,
    configure,
    configure_version_probe,
    is_loaded,
    refresh,
)

__all__ = [
    "Access",
    "PermissionResult",
    "PermissionTableUnavailable",
    "allows",
    "can_access_full_scope",
    "check",
    "configure",
    "configure_version_probe",
    "has_permission",
    "is_loaded",
    "refresh",
    "resolve",
]
