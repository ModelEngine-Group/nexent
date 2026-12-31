# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Data access control for knowledge base resources.

The DAC is deliberately pure: all database lookups happen in the caller so the
decision matrix stays easy to unit test.
"""

from typing import List, Optional

from contracts.constants.constants import (
    ASSET_OWNER_TENANT_ID,
    PERMISSION_EDIT,
    PERMISSION_PRIVATE,
    PERMISSION_READ,
)
from contracts.access.roles import CUSTOM_ROLE_PATTERN
from contracts.access.roles import has_any_role, normalize_roles, roles_from_record
from permission.authorization.grants import GrantAction, resolve_access
from permission.authorization.models import Resource, ResourceAccess
from permission.authorization.rbac import get_role_permissions


MANAGEMENT_ROLES = {"SU", "ADMIN", "ASSET_OWNER"}
ASSET_OWNER_READER_ROLES = {"SU", "ADMIN", "DEV"}
GROUP_ACCESS_ROLES = {"USER", "DEV"}


class ResourceAccessControl:
    """Central knowledge base resource access decision engine."""

    @staticmethod
    def check(
        resource: Resource,
        user_id: str,
        role,
        user_groups=None,
        user_tenant_id=None,
        asset_owner_tenant_id=None,
        full_scope: bool = False,
    ) -> ResourceAccess:
        """Union each role's resource grant without weakening any role's boundaries.

        ``full_scope`` widens a non-creator's reach to every non-private resource
        in the tenant (the ``<resource>:full_scope`` grant). It never crosses the
        tenant or private boundaries, and never overrides the asset-owner or
        DataMate source rules.
        """
        try:
            roles = normalize_roles(role, allow_empty=True)
        except ValueError:
            return ResourceAccess.deny()
        grants = [ResourceAccessControl._check_one(
            resource, user_id, item, user_groups, user_tenant_id,
            asset_owner_tenant_id, full_scope,
        ) for item in roles if item != "OPS"]
        return max(grants, key=lambda grant: (grant.can_edit, grant.can_read), default=ResourceAccess.deny())

    @staticmethod
    def _check_one(
        resource: Resource,
        user_id: str,
        role: Optional[str],
        user_groups: Optional[List[object]] = None,
        user_tenant_id: Optional[str] = None,
        asset_owner_tenant_id: Optional[str] = None,
        full_scope: bool = False,
    ) -> ResourceAccess:
        """Resolve access for one resource.

        Tenant and USER ownership boundaries apply before source-specific
        behavior. DataMate resources remain read-only after those boundaries.
        USER callers may read group-shared regular knowledge bases, but the
        result is capped at read-only. Creator-first semantics then apply to
        regular knowledge bases.

        ``asset_owner_tenant_id`` is injectable for callers that override the
        default tenant marker (for example in tests or for deployment configs).
        """
        normalized_role = role
        normalized_user_id = str(user_id or "")
        record_tenant_id = str(resource.tenant_id or "")
        normalized_user_tenant_id = str(user_tenant_id or "")
        is_user_role = has_any_role(normalized_role, {'USER'})
        effective_asset_owner_tenant_id = (
            asset_owner_tenant_id
            if asset_owner_tenant_id is not None
            else ASSET_OWNER_TENANT_ID
        )

        if not normalized_user_tenant_id:
            return ResourceAccess.deny()
        if record_tenant_id == str(effective_asset_owner_tenant_id):
            return _check_asset_owner_access(normalized_role)
        if record_tenant_id and record_tenant_id != normalized_user_tenant_id:
            return ResourceAccess.deny()
        if str(resource.knowledge_sources or "") == "datamate":
            # DataMate remains read-only, but the USER ownership boundary still applies.
            if is_user_role and str(resource.created_by or "") != normalized_user_id:
                return ResourceAccess.deny()
            return ResourceAccess.read_only()

        resource_groups = _normalize_group_ids(resource.group_ids)
        normalized_user_groups = _normalize_group_ids(user_groups)
        matched_groups = _matched_groups(normalized_user_groups, resource_groups)

        if str(resource.created_by or "") == normalized_user_id:
            return ResourceAccess.creator(matched_groups=matched_groups)
        if full_scope:
            # Tenant-wide scope: edit every non-private resource in this tenant,
            # regardless of group membership. Private resources stay hidden.
            return _check_management_access(resource)
        if has_any_role(normalized_role, MANAGEMENT_ROLES):
            return _check_management_access(resource)
        access = _check_group_access(
            resource,
            normalized_role,
            matched_groups,
            resource_groups,
            normalized_user_groups,
        )
        if is_user_role and access.can_read:
            # USER callers may read group-shared knowledge bases, but never
            # gain edit rights from the group permission. Unlike DEV, USER
            # must match a real group; the legacy empty/empty fallback is not
            # a share.
            if not matched_groups:
                return ResourceAccess.deny()
            return ResourceAccess.read_only(matched_groups=matched_groups)
        return access


def _normalize_group_ids(group_ids: Optional[List[object]]) -> List[object]:
    """Normalize group IDs while preserving their original scalar type."""
    if group_ids is None:
        return []
    if isinstance(group_ids, str):
        stripped = group_ids.strip()
        if not stripped:
            return []
        try:
            return [int(part) for part in stripped.replace("[", "").replace("]", "").split(",") if part.strip()]
        except (TypeError, ValueError):
            return [part.strip() for part in stripped.split(",") if part.strip()]
    return [item for item in group_ids if item is not None]


def _check_asset_owner_access(role: str) -> ResourceAccess:
    """Resolve access to resources owned by the asset-owner tenant."""
    if has_any_role(role, {'ASSET_OWNER'}):
        return ResourceAccess.edit()
    if has_any_role(role, ASSET_OWNER_READER_ROLES):
        return ResourceAccess.read_only()
    return ResourceAccess.deny()


def _check_management_access(resource: Resource) -> ResourceAccess:
    """Resolve management-role access to a non-asset-owner resource."""
    if _is_private(resource):
        return ResourceAccess.deny()
    return ResourceAccess.edit()


def _check_group_access(
    resource: Resource,
    role: str,
    matched_groups: List[str],
    resource_groups: List[object],
    user_groups: List[object],
) -> ResourceAccess:
    """Resolve access for users whose permission is group-scoped.

    Built-in USER/DEV and custom roles (R<number>) are all group-scoped: a
    matched group's EDIT grants edit, READ grants read. Custom roles follow
    DEV semantics (group EDIT is editable); the USER read-only cap is applied
    by the caller for built-in USER only.
    """
    is_group_scoped = has_any_role(role, GROUP_ACCESS_ROLES) or bool(
        CUSTOM_ROLE_PATTERN.match(str(role or ""))
    )
    if not is_group_scoped or _is_private(resource):
        return ResourceAccess.deny()

    # Legacy data may leave both sides empty (NULL/empty groups). Keep the
    # old behavior where that combination counts as an intersection.
    if not matched_groups and (resource_groups or user_groups):
        return ResourceAccess.deny()

    ingroup_permission = str(resource.ingroup_permission or "").upper()
    if ingroup_permission == PERMISSION_EDIT:
        return ResourceAccess.edit()
    if ingroup_permission in ("", PERMISSION_READ):
        # Empty/None permission defaults to READ_ONLY for backward
        # compatibility with legacy knowledge base records.
        return ResourceAccess.read_only()
    return ResourceAccess.deny()


def _is_private(resource: Resource) -> bool:
    """Return whether a resource is explicitly private."""
    return str(resource.ingroup_permission or "").upper() == PERMISSION_PRIVATE


def _matched_groups(user_groups: List[object], resource_groups: List[object]) -> List[str]:
    """Return the normalized group intersection for two resources."""
    normalized_user_groups = {str(item) for item in user_groups}
    normalized_resource_groups = {str(item) for item in resource_groups}
    return sorted(normalized_user_groups & normalized_resource_groups)


def resolve_knowledge_permissions(
    records: list[dict], user_id: str, tenant_id: str | None,
    user_tenant: dict | None, groups: list[int], *, speed_mode: bool,
    asset_owner_tenant_id: str = ASSET_OWNER_TENANT_ID,
    write_permission: str = "kb:edit",
) -> dict[str, str | None]:
    """Apply knowledge-base DAC to the supplied membership and resource records."""
    if not user_tenant and not speed_mode:
        return {record["index_name"]: None for record in records}
    role = roles_from_record(user_tenant or {})
    user_tenant_id = str((user_tenant or {}).get("tenant_id") or tenant_id or "")
    functional_permissions = get_role_permissions(role, tenant_id=user_tenant_id or None)
    full_scope = "kb:full_scope" in functional_permissions
    permissions = {}
    for record in records:
        index_name = record["index_name"]
        effective_tenant = user_tenant_id
        if speed_mode and not effective_tenant:
            effective_tenant = str(record.get("tenant_id") or tenant_id or "")
        if record.get("tenant_id") != asset_owner_tenant_id and record.get("knowledge_sources") != "datamate":
            grants = record.get("knowledge_grants") or ()
            is_owner = record.get("created_by") == user_id
            permission = None
            if (
                effective_tenant
                and record.get("tenant_id") == effective_tenant
                and "kb:view" in functional_permissions
                and (is_owner or grants or record.get("legacy_shared_knowledge"))
            ):
                action = resolve_access(
                    user_id=user_id, created_by=record.get("created_by"),
                    has_full_scope=full_scope or has_any_role(role, MANAGEMENT_ROLES),
                    group_ids=groups, records=grants,
                )
                if action == GrantAction.EDIT:
                    if is_owner and write_permission in functional_permissions:
                        permission = "CREATOR"
                    elif write_permission in functional_permissions:
                        permission = PERMISSION_EDIT
                    else:
                        permission = PERMISSION_READ
                elif action == GrantAction.VIEW:
                    permission = PERMISSION_READ
            permissions[index_name] = permission
            continue
        access = ResourceAccessControl.check(
            Resource(
                resource_type="knowledge_base",
                resource_id=index_name,
                tenant_id=record.get("tenant_id"),
                created_by=record.get("created_by"),
                ingroup_permission=record.get("ingroup_permission"),
                group_ids=record.get("group_ids"),
                knowledge_sources=record.get("knowledge_sources"),
            ),
            user_id=user_id, role=role, user_groups=groups,
            user_tenant_id=effective_tenant, asset_owner_tenant_id=asset_owner_tenant_id,
            full_scope=full_scope,
        )
        permissions[index_name] = access.permission_label
    return permissions
