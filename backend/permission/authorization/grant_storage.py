# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Tenant-scoped resource grant SDK with caller-owned database sessions."""

import json
import logging
from collections.abc import Sequence
from contextlib import nullcontext
from dataclasses import dataclass

from sqlalchemy import func, insert, or_, select, text, update
from sqlalchemy.orm import Session

from contracts.errors.exceptions import ValidationError
from infrastructure.rdb.account_access import query_group_ids_by_user_in_tenant
from infrastructure.rdb.account_record import TenantGroupInfo
from infrastructure.rdb.resource_grants import ResourceGrant
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope, ResourceType, get_grant_config, resolve_access

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GroupResourceGrant:
    resource_type: ResourceType
    resource_id: str
    action: GrantAction


def _resource_filter(tenant_id: str, resource_type: ResourceType, resource_id: str):
    return (
        ResourceGrant.tenant_id == tenant_id,
        ResourceGrant.resource_type == resource_type,
        ResourceGrant.resource_id == resource_id,
    )


def _group_filter(tenant_id: str, group_id: int):
    return (
        ResourceGrant.tenant_id == tenant_id,
        ResourceGrant.scope == GrantScope.GROUPS,
        ResourceGrant.group_id == group_id,
    )


def _revoke(session: Session, filters: tuple, actor_id: str | None) -> None:
    """Retire active grants without overwriting earlier revocations."""
    session.execute(
        update(ResourceGrant)
        .where(*filters, ResourceGrant.delete_flag == "N")
        .values(delete_flag="Y", updated_by=actor_id or "system", update_time=func.current_timestamp())
    )


def _lock_resource(session: Session, tenant_id: str, resource_type: ResourceType, resource_id: str) -> None:
    # A resource without any grant rows still needs a lock to serialize replacements.
    key = json.dumps(["resource-grant", tenant_id, resource_type, resource_id])
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


def _require_active_groups(session: Session, tenant_id: str, group_ids: set[int]) -> None:
    if not group_ids:
        return
    query = select(TenantGroupInfo.group_id).where(
        TenantGroupInfo.tenant_id == tenant_id,
        TenantGroupInfo.delete_flag == "N",
        TenantGroupInfo.group_id.in_(group_ids),
    ).order_by(TenantGroupInfo.group_id).with_for_update(read=True)
    # A group deletion must wait until these grants are committed.
    if set(session.scalars(query)) != group_ids:
        raise ValidationError("Grant groups must be active and belong to the resource tenant")


def replace(
    session: Session,
    *,
    tenant_id: str,
    resource_type: ResourceType,
    resource_id: str,
    actor_id: str,
    scope: GrantScope,
    items: Sequence[tuple[int, str]] = (),
) -> None:
    """Replace grants as one operation within the caller's transaction."""
    config = get_grant_config(resource_type)
    if scope not in {option.code for option in config.scopes}:
        raise ValidationError("Unsupported grant scope for the resource type")
    if scope == GrantScope.ALL and items:
        raise ValidationError("An everyone grant cannot contain group entries")

    group_ids = set()
    actions = {option.code for option in config.actions}
    entries = [(None, config.default_action)] if scope == GrantScope.ALL else []
    for group_id, action in items:
        if type(group_id) is not int or group_id <= 0 or group_id in group_ids:
            raise ValidationError("Grant group IDs must be distinct positive integers")
        group_ids.add(group_id)
        if action in actions:
            entries.append((group_id, action))
        else:
            logger.warning("Ignoring an unsupported grant action for resource type %s", resource_type)

    with session.begin_nested():
        _lock_resource(session, tenant_id, resource_type, resource_id)
        _require_active_groups(session, tenant_id, group_ids)
        _revoke(session, _resource_filter(tenant_id, resource_type, resource_id), actor_id)
        if entries:
            session.execute(insert(ResourceGrant), [
                {
                    "tenant_id": tenant_id,
                    "resource_type": resource_type,
                    "resource_id": resource_id,
                    "scope": scope,
                    "group_id": group_id,
                    "action": action,
                    "created_by": actor_id,
                    "updated_by": actor_id,
                    "delete_flag": "N",
                }
                for group_id, action in entries
            ])


def share_with_tenant(
    session: Session,
    *,
    tenant_id: str,
    resource_type: ResourceType,
    resource_id: str,
    actor_id: str,
    action: GrantAction = GrantAction.EDIT,
) -> None:
    """Replace the grants of one resource with a single tenant-wide grant.

    ``replace`` writes the everyone scope only for resource types whose form
    offers it. This entry point serves platform-managed resources that every
    user of a tenant shares, whatever the form offers.
    """
    with session.begin_nested():
        _lock_resource(session, tenant_id, resource_type, resource_id)
        _revoke(session, _resource_filter(tenant_id, resource_type, resource_id), actor_id)
        session.execute(insert(ResourceGrant), [{
            "tenant_id": tenant_id,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "scope": GrantScope.ALL,
            "group_id": None,
            "action": action,
            "created_by": actor_id,
            "updated_by": actor_id,
            "delete_flag": "N",
        }])


def list_for_resource(
    session: Session, *, tenant_id: str, resource_type: ResourceType, resource_id: str,
) -> list[GrantRecord]:
    query = select(ResourceGrant.scope, ResourceGrant.action, ResourceGrant.group_id).where(
        *_resource_filter(tenant_id, resource_type, resource_id),
        ResourceGrant.delete_flag == "N",
    ).order_by(ResourceGrant.grant_id)
    return [GrantRecord(GrantScope(scope), GrantAction(action), group_id) for scope, action, group_id in session.execute(query)]


def list_for_resources(
    session: Session, *, tenant_id: str, resource_type: ResourceType, resource_ids: list[str],
) -> dict[str, list[GrantRecord]]:
    if not resource_ids:
        return {}
    query = select(
        ResourceGrant.resource_id, ResourceGrant.scope, ResourceGrant.action, ResourceGrant.group_id,
    ).outerjoin(TenantGroupInfo, (
        (TenantGroupInfo.group_id == ResourceGrant.group_id)
        & (TenantGroupInfo.tenant_id == ResourceGrant.tenant_id)
        & (TenantGroupInfo.delete_flag == "N")
    )).where(
        ResourceGrant.tenant_id == tenant_id,
        ResourceGrant.resource_type == resource_type,
        ResourceGrant.resource_id.in_(resource_ids),
        ResourceGrant.delete_flag == "N",
        or_(ResourceGrant.scope == GrantScope.ALL, TenantGroupInfo.group_id.is_not(None)),
    ).order_by(ResourceGrant.grant_id)
    result: dict[str, list[GrantRecord]] = {}
    for resource_id, scope, action, group_id in session.execute(query):
        result.setdefault(resource_id, []).append(GrantRecord(GrantScope(scope), GrantAction(action), group_id))
    return result


def groups_of_user(session: Session, *, tenant_id: str, user_id: str) -> list[int]:
    """Read direct, active memberships in the resource tenant."""
    return query_group_ids_by_user_in_tenant(user_id, tenant_id, session_factory=lambda: nullcontext(session))


def access(
    session: Session,
    *,
    tenant_id: str,
    resource_type: ResourceType,
    resource_id: str,
    user_id: str,
    created_by: str | None,
    has_full_scope: bool,
) -> GrantAction | None:
    if user_id == created_by or has_full_scope:
        return GrantAction.USE if resource_type == ResourceType.MODEL else GrantAction.EDIT
    records = list_for_resource(session, tenant_id=tenant_id, resource_type=resource_type, resource_id=resource_id)
    group_ids = groups_of_user(session, tenant_id=tenant_id, user_id=user_id) if (
        records and all(record.scope == GrantScope.GROUPS for record in records)
    ) else ()
    return resolve_access(
        user_id=user_id, created_by=created_by, has_full_scope=has_full_scope, group_ids=group_ids, records=records,
    )


def delete(
    session: Session, *, tenant_id: str, resource_type: ResourceType, resource_id: str, actor_id: str | None = None,
) -> None:
    _lock_resource(session, tenant_id, resource_type, resource_id)
    _revoke(session, _resource_filter(tenant_id, resource_type, resource_id), actor_id)


def list_by_group(session: Session, *, tenant_id: str, group_id: int) -> list[GroupResourceGrant]:
    query = select(ResourceGrant.resource_type, ResourceGrant.resource_id, ResourceGrant.action).where(
        *_group_filter(tenant_id, group_id),
        ResourceGrant.delete_flag == "N",
    ).order_by(ResourceGrant.grant_id)
    return [
        GroupResourceGrant(ResourceType(resource_type), resource_id, GrantAction(action))
        for resource_type, resource_id, action in session.execute(query)
    ]


def delete_by_group(session: Session, *, tenant_id: str, group_id: int, actor_id: str | None = None) -> None:
    """Remove direct grants in the same transaction as the group deletion."""
    _revoke(session, _group_filter(tenant_id, group_id), actor_id)
