# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The single access decision and grant writing for skills, shared by lists, forms, selection lists and run entry checks."""

from collections.abc import Mapping, Sequence

from contracts.constants.constants import PERMISSION_EDIT, PERMISSION_PRIVATE, PERMISSION_READ
from permission.authorization import grant_storage
from permission.authorization.full_scope import has_full_scope
from permission.authorization.grants import GrantAction, GrantScope, ResourceType, resolve_access

from infrastructure.rdb.client import get_db_session


def skill_created_by(record) -> str | None:
    """Return the user who created a skill."""
    return record.get("created_by") or None


def is_official_skill(record) -> bool:
    """An official skill belongs to the platform bundle of its tenant."""
    return record.get("source") == "official"


def is_skill_creator(user_id, record) -> bool:
    """Only a known user can be the creator; two missing IDs never match."""
    created_by = skill_created_by(record)
    return bool(user_id) and created_by is not None and str(user_id) == str(created_by)


# Stands in for the creator when the caller has no user id, so that the SDK's
# ``user_id == created_by`` check cannot hold for two missing values.
_NOT_CREATOR = object()


def _created_by_for(user_id, record):
    return skill_created_by(record) if user_id else _NOT_CREATOR


def resolve_skill_grant(skill, *, user_id, user_role, session=None):
    """Return the caller's access to one skill, or ``None`` when it may not see the skill.

    Access comes from the unified grant table; the group columns on the skill
    row are not consulted. The creator and full-scope roles edit, and any
    other access is the caller's grant. A skill without a grant is visible to
    nobody else, with one rule the Skill module has always kept: an official
    skill stays readable for every member of its tenant. ``session`` is used
    as-is when supplied, otherwise a session is opened for the grant reads.
    """
    if has_full_scope(user_role, ResourceType.SKILL, tenant_id=skill.get("tenant_id")):
        return GrantAction.EDIT
    if is_skill_creator(user_id, skill):
        return GrantAction.EDIT
    with get_db_session(session) as owned:
        records = grant_storage.list_for_resource(
            owned,
            tenant_id=skill.get("tenant_id") or "",
            resource_type=ResourceType.SKILL,
            resource_id=str(skill.get("skill_id")),
        )
        group_ids = (
            grant_storage.groups_of_user(owned, tenant_id=skill.get("tenant_id") or "", user_id=user_id)
            if records and all(record.scope == GrantScope.GROUPS for record in records)
            else ()
        )
        grant = resolve_access(
            user_id=user_id,
            created_by=_created_by_for(user_id, skill),
            has_full_scope=False,
            group_ids=group_ids,
            records=records,
        )
    if grant is None and is_official_skill(skill):
        return GrantAction.VIEW
    return grant


def resolve_skill_grants(skills, *, user_id, user_role, session=None) -> dict:
    """Resolve many skills with one grant query per owning tenant.

    Returns a map of ``skill_id`` to the caller's access. A skill the caller
    may not see is left out of the map. Each skill is resolved against the
    grant table of its own tenant, so a global skill (no tenant) is resolved
    without any grant. A failed grant lookup raises, so a list that depends
    on it fails closed.
    """
    results: dict = {}
    pending = []
    for skill in skills:
        if is_skill_creator(user_id, skill) or has_full_scope(
            user_role, ResourceType.SKILL, tenant_id=skill.get("tenant_id"),
        ):
            results[skill.get("skill_id")] = GrantAction.EDIT
        else:
            pending.append(skill)
    if not pending:
        return results
    by_tenant: dict = {}
    for row in pending:
        by_tenant.setdefault(row.get("tenant_id") or "", []).append(row)
    with get_db_session(session) as owned:
        for owner_tenant_id, rows in by_tenant.items():
            records_by_id = grant_storage.list_for_resources(
                owned,
                tenant_id=owner_tenant_id,
                resource_type=ResourceType.SKILL,
                resource_ids=[str(row.get("skill_id")) for row in rows],
            )
            group_ids: set = set()
            groups_loaded = False
            for row in rows:
                row_records = records_by_id.get(str(row.get("skill_id")), [])
                if (
                    row_records
                    and not groups_loaded
                    and all(record.scope == GrantScope.GROUPS for record in row_records)
                ):
                    group_ids = set(grant_storage.groups_of_user(owned, tenant_id=owner_tenant_id, user_id=user_id))
                    groups_loaded = True
                grant = resolve_access(
                    user_id=user_id,
                    created_by=_created_by_for(user_id, row),
                    has_full_scope=False,
                    group_ids=group_ids,
                    records=row_records,
                )
                if grant is None and is_official_skill(row):
                    grant = GrantAction.VIEW
                if grant is not None:
                    results[row.get("skill_id")] = grant
    return results


def skill_permission_from_grant(grant) -> str | None:
    """Map a skill access to the list permission: ``EDIT``, ``READ_ONLY`` or not visible."""
    if grant is None:
        return None
    return PERMISSION_EDIT if grant == GrantAction.EDIT else PERMISSION_READ


def resolve_skill_list_permission(user_role, skill, user_id) -> str | None:
    """Return ``EDIT``, ``READ_ONLY`` or ``None`` for one skill of a detail or tag check."""
    return skill_permission_from_grant(resolve_skill_grant(skill, user_id=user_id, user_role=user_role))


_LEGACY_ACTIONS = {"EDIT": GrantAction.EDIT, "READ_ONLY": GrantAction.VIEW, "": GrantAction.VIEW}


def _field(source, name):
    """Read ``name`` from a request model or a plain mapping."""
    return source.get(name) if isinstance(source, Mapping) else getattr(source, name, None)


def _legacy_group_ids(value) -> list[int]:
    """Keep the order of a comma-separated string or a list of group IDs."""
    raw = value.split(",") if isinstance(value, str) else list(value or [])
    return [int(entry) for entry in (str(item).strip() for item in raw) if entry.isdigit()]


def skill_request_carries_grant(source) -> bool:
    """Return whether a create or update request states its grants in the ``grant`` field."""
    return _field(source, "grant") is not None


def grant_request_items(grant) -> list[tuple[int, str]] | GrantScope:
    """Return the ``(group_id, action)`` pairs of one ``ResourceGrantRequest``."""
    if _field(grant, "scope") == "all":
        return GrantScope.ALL
    return [(_field(item, "group_id"), _field(item, "action")) for item in (_field(grant, "items") or [])]


def skill_grant_items(source, existing=None) -> list[tuple[int, str]] | GrantScope | None:
    """Return the ``(group_id, action)`` pairs a skill create or update request asks for.

    ``GrantScope.ALL`` represents tenant-wide view without a group list.
    ``None`` means the request carries no grant information, so existing grants
    stay untouched. ``grant`` wins over the legacy ``group_ids`` and
    ``ingroup_permission`` fields. A legacy update that sends only one of the
    two fields is completed from ``existing`` (the skill's current columns)
    before conversion, mirroring how the row itself is patched.
    """
    if skill_request_carries_grant(source):
        return grant_request_items(_field(source, "grant"))
    group_ids = _field(source, "group_ids")
    permission = _field(source, "ingroup_permission")
    if group_ids is None and not permission:
        return None
    if group_ids is None and existing is not None:
        group_ids = _field(existing, "group_ids")
    if not permission and existing is not None:
        permission = _field(existing, "ingroup_permission")
    action = _LEGACY_ACTIONS.get(str(permission or "").upper())
    return [(group_id, action) for group_id in dict.fromkeys(_legacy_group_ids(group_ids))] if action else []


def skill_grant_summary(items: Sequence[tuple[int, str]] | GrantScope) -> tuple[str, str]:
    """Return ``(group_ids, ingroup_permission)``, a conservative summary for clients that still read the columns."""
    if items is GrantScope.ALL:
        return "", PERMISSION_READ
    supported = [
        (group_id, action) for group_id, action in items if action in {GrantAction.VIEW, GrantAction.EDIT}
    ]
    if not supported:
        return "", PERMISSION_PRIVATE
    permission = (
        PERMISSION_EDIT if all(action == GrantAction.EDIT for _, action in supported) else PERMISSION_READ
    )
    return ",".join(str(group_id) for group_id, _ in supported), permission


def legacy_skill_grant_summary(record) -> tuple[str, str]:
    """Return the two summary columns of a skill row in the shape :func:`skill_grant_summary` returns."""
    group_ids = record.get("group_ids")
    if not isinstance(group_ids, str):
        group_ids = ",".join(str(group_id) for group_id in (group_ids or []))
    return group_ids, record.get("ingroup_permission") or ""


def same_skill_grant_items(first, second) -> bool:
    """Compare two ``(group_id, action)`` lists regardless of order and of how the IDs are typed."""
    if first is GrantScope.ALL or second is GrantScope.ALL:
        return first is second

    def normalized(items):
        return sorted((int(group_id), str(action)) for group_id, action in (items or []))

    return bool(normalized(first) == normalized(second))


def read_skill_grant_items(session, *, tenant_id: str, skill_id: int) -> list[tuple[int, str]] | GrantScope:
    """Return a skill's group grants as ``(group_id, action)`` pairs, the shape requests are converted to."""
    records = grant_storage.list_for_resource(
        session, tenant_id=tenant_id, resource_type=ResourceType.SKILL, resource_id=str(skill_id),
    )
    if any(record.scope == GrantScope.ALL for record in records):
        return GrantScope.ALL
    return [
        (record.group_id, record.action)
        for record in records
        if record.scope == GrantScope.GROUPS and record.group_id is not None
    ]


def load_skill_grant_items(*, tenant_id: str, skill_id: int) -> list[tuple[int, str]] | GrantScope:
    """Return a skill's group grants, opening a session for the read."""
    with get_db_session() as session:
        return read_skill_grant_items(session, tenant_id=tenant_id, skill_id=skill_id)


def replace_skill_grant(session, *, skill_id: int, tenant_id: str, actor_id, items) -> tuple[str, str]:
    """Write a skill's group grants in the caller's transaction and return the summary columns.

    Access is decided from the grant table only; the two skill columns hold
    the returned summary for older clients.
    """
    grant_storage.replace(
        session,
        tenant_id=tenant_id,
        resource_type=ResourceType.SKILL,
        resource_id=str(skill_id),
        actor_id=actor_id,
        scope=GrantScope.ALL if items is GrantScope.ALL else GrantScope.GROUPS,
        items=[] if items is GrantScope.ALL else items,
    )
    return skill_grant_summary(items)
