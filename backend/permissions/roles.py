# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Role-based public helpers used by services and API layers.

Business code imports these helpers instead of comparing role names itself;
the role constants stay in ``nexent.authz.roles``.
"""

from nexent.authz.roles import (  # noqa: F401
    ASSET_OWNER,
    BUILTIN_ROLES,
    DEVELOPER,
    OPS,
    ORDINARY_USER,
    SUPER_ADMIN,
    TENANT_ADMIN,
    can_access_tenant,
    has_any_role,
    is_admin_or_super_admin,
    is_asset_owner,
    is_developer,
    is_operations_only,
    is_operations_or_super_admin,
    is_ops,
    is_ordinary_user,
    is_su_or_asset_owner,
    is_super_admin,
    is_tenant_admin,
)
