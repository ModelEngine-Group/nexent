# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Role options and application audit around atomic membership writes."""

import logging

from contracts.errors.exceptions import NotFoundException
from contracts.access.roles import ORDINARY_ROLES, roles_from_record
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.membership import (
    api_only_account,
    get_user_tenant_by_user_id,
)
from management.db.identity.roles import replace_member_roles
from permission.authorization.role_assignment import check_managed_target
from management.db.identity.custom_role import role_options

logger = logging.getLogger(__name__)


def assignable_roles(actor_id, user_id):
    actor, target = get_user_tenant_by_user_id(actor_id), get_user_tenant_by_user_id(user_id)
    if not actor or not target:
        raise NotFoundException("User not found")
    check_managed_target(actor, target)
    locked = ["ADMIN"] if actor_id == user_id and "ADMIN" in roles_from_record(target) else []
    with get_db_session() as session:
        api_only = api_only_account(session, user_id)
    # role_options reads role_tenant_t: the DB is the authority for which
    # ordinary built-ins and tenant custom roles exist. The contract constant
    # only bounds the vocabulary; the api-only policy narrows it further.
    options = role_options(target["tenant_id"])
    base = {
        option["role_id"] for option in options
        if option["is_builtin"] and option["role_id"] in ORDINARY_ROLES
    }
    if api_only:
        base &= {"DEV", "USER"}
    custom = {option["role_id"] for option in options if not option["is_builtin"]}
    grantable = base | custom
    return {
        "grantable_roles": sorted(grantable),
        "revocable_roles": sorted(grantable - set(locked)),
        "locked_roles": locked,
        "reasons": {"ADMIN": "Cannot remove your own ADMIN role"} if locked else {},
    }


def replace_roles(actor_id, user_id, values, *, legacy=False):
    target, old, requested = replace_member_roles(actor_id, user_id, values, legacy=legacy)
    if old != requested:
        logger.info(
            "Role assignment actor=%s target=%s tenant=%s before=%s after=%s",
            actor_id,
            user_id,
            target["tenant_id"],
            old,
            requested,
        )
    return get_user_tenant_by_user_id(user_id)
