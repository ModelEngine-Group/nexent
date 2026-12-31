# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Gateway identity policy over an infrastructure database snapshot."""

import re

from permission.identity.protocol import IdentityError
from permission.identity.token_codec import is_local_session_id
from gateway.security.management_client import IdentityUnavailable
from infrastructure.rdb.identity import IdentityRejected, IdentityStoreUnavailable

CUSTOM_ROLE_PATTERN = re.compile(r"^R\d+$")
BUILTIN_ROLE_ORDER = ("SU", "ADMIN", "DEV", "USER", "OPS", "ASSET_OWNER")
SPECIAL_ROLES = ("SU", "ASSET_OWNER")


class DatabaseIdentityProvider:
    def __init__(self, repository):
        self.repository = repository

    async def __call__(self, query):
        kind = query.get("kind")
        local_session = kind == "session" and is_local_session_id(query.get("session_id"))
        try:
            snapshot = await self.repository.snapshot(query, local_session=local_session)
        except IdentityRejected:
            raise IdentityError("Invalid or revoked credentials") from None
        except IdentityStoreUnavailable:
            raise IdentityUnavailable("Identity database unavailable") from None
        account, membership = snapshot["account"], snapshot["membership"]
        if kind == "session" and (type(query.get("token_version")) is not int
                                  or query["token_version"] != account["token_version"]
                                  or not snapshot["session_active"]):
            raise IdentityError("Invalid or revoked session")
        values = account.get("user_roles")
        if values is None:
            values = [account.get("user_role")] if account.get("user_role") else []
        # The gateway only checks the format: which roles exist and what they may
        # do is decided by the management service against the permission table.
        if not isinstance(values, (list, tuple)) or not values:
            raise IdentityError("Invalid account roles")
        normalized = []
        for value in values:
            if not isinstance(value, str) or not value.strip():
                raise IdentityError("Invalid account roles")
            code = value.strip().upper()
            if code in BUILTIN_ROLE_ORDER or CUSTOM_ROLE_PATTERN.match(code):
                if code not in normalized:
                    normalized.append(code)
            else:
                raise IdentityError("Invalid account roles")
        special = set(normalized) & set(SPECIAL_ROLES)
        if special and len(normalized) != 1:
            raise IdentityError("Invalid account roles")
        roles = [value for value in BUILTIN_ROLE_ORDER if value in normalized] + [
            value for value in normalized if CUSTOM_ROLE_PATTERN.match(value)
        ]
        role = roles[0]
        tenant_id = membership.get("tenant_id")
        if kind == "session" and not tenant_id:
            tenant_id = {"SU": "tenant_id", "ASSET_OWNER": "asset_owner_tenant_id"}.get(role)
        if not isinstance(tenant_id, str) or not tenant_id or not role:
            raise IdentityError("No active membership")
        return {"user_id": account["user_id"], "tenant_id": tenant_id, "role": role, "roles": roles,
                "kind": kind, "token_id": snapshot["token_id"], "language": query.get("language", "zh"),
                **({"must_change_password": True} if account.get("must_change_password") else {}),
                "email": account.get("user_email", ""),
                "session_id": query.get("session_id") if kind == "session" else None}
