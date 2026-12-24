# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Pure authorization policy shared by locked membership write paths."""

from contracts.errors.exceptions import ForbiddenError
from contracts.access.roles import SPECIAL_ROLES, has_any_role, roles_from_record
from permission.authorization.roles import is_su_or_asset_owner, is_super_admin, is_tenant_admin


def check_managed_target(actor, target):
    actor_roles = roles_from_record(actor)
    if is_su_or_asset_owner(roles_from_record(target)):
        raise ForbiddenError("Special identities are not editable through ordinary role management")
    if is_super_admin(actor_roles):
        return
    if not is_tenant_admin(actor_roles) or actor["tenant_id"] != target["tenant_id"]:
        raise ForbiddenError("Not authorized to manage this user")
