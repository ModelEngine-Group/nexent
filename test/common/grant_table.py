# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Serve resource grants in unit tests without the RBAC cache or the grant table.

The resolver of the resource type under test stays in play: its creator rule,
its full-scope rule and ``permission.authorization.grants.resolve_access`` all run
unchanged. Only the storage reads behind them are replaced by an in-memory
table.
"""

from contextlib import nullcontext

from permission.authorization.grants import GrantAction, GrantRecord, GrantScope


class InMemoryGrants:
    """In-memory stand-in for the grant table and the group memberships it is joined with.

    ``resolver`` is the module that holds the resource type's access functions;
    it must look up ``has_full_scope``, ``get_db_session`` and ``grant_storage``
    as module attributes.
    """

    def __init__(self, mocker, resolver, *, full_scope_roles=("ADMIN", "SU")):
        """``full_scope_roles=None`` keeps the real full-scope lookup in play."""
        self.resolver = resolver
        self.rows: dict[tuple[str, str], list[GrantRecord]] = {}
        self.user_groups: dict[tuple[str, str], set[int]] = {}
        self.full_scope_roles = None if full_scope_roles is None else set(full_scope_roles)
        if full_scope_roles is not None:
            mocker.patch.object(resolver, "has_full_scope", side_effect=self._has_full_scope)
        self.open_session = mocker.patch.object(
            resolver, "get_db_session", side_effect=lambda session=None: nullcontext(session),
        )
        storage = resolver.grant_storage
        self.list_for_resource = mocker.patch.object(
            storage, "list_for_resource", side_effect=self._list_for_resource,
        )
        self.list_for_resources = mocker.patch.object(
            storage, "list_for_resources", side_effect=self._list_for_resources,
        )
        self.groups_of_user = mocker.patch.object(storage, "groups_of_user", side_effect=self._groups_of_user)

    def grant(
        self, resource_id, action=GrantAction.VIEW, *, group_id=7, tenant_id="a", user_id="reader",
    ) -> GrantRecord:
        """Grant ``action`` on one resource to ``group_id`` and make ``user_id`` a member of that group."""
        record = GrantRecord(GrantScope.GROUPS, action, group_id)
        self.rows.setdefault((tenant_id, str(resource_id)), []).append(record)
        self.user_groups.setdefault((tenant_id, user_id), set()).add(group_id)
        return record

    def share_with_tenant(self, resource_id, action=GrantAction.EDIT, *, tenant_id="a") -> GrantRecord:
        """Replace the grants of one resource by a single tenant-wide grant."""
        record = GrantRecord(GrantScope.ALL, action)
        self.rows[(tenant_id, str(resource_id))] = [record]
        return record

    def revoke(self, resource_id, *, tenant_id="a") -> None:
        """Remove every grant of one resource."""
        self.rows.pop((tenant_id, str(resource_id)), None)

    def join(self, user_id, group_id, *, tenant_id="a") -> None:
        """Add one direct group membership."""
        self.user_groups.setdefault((tenant_id, user_id), set()).add(group_id)

    def _has_full_scope(self, role, _resource_type, *, tenant_id=None) -> bool:
        if self.full_scope_roles is None:
            raise AssertionError("this helper keeps the real full-scope lookup")
        roles = {role} if isinstance(role, str) else set(role or ())
        return bool(roles & self.full_scope_roles)

    def _list_for_resource(self, _session, *, tenant_id, resource_type, resource_id) -> list[GrantRecord]:
        return list(self.rows.get((tenant_id, resource_id), ()))

    def _list_for_resources(self, _session, *, tenant_id, resource_type, resource_ids) -> dict[str, list[GrantRecord]]:
        return {resource_id: self.rows[(tenant_id, resource_id)] for resource_id in resource_ids
                if (tenant_id, resource_id) in self.rows}

    def _groups_of_user(self, _session, *, tenant_id, user_id) -> list[int]:
        return sorted(self.user_groups.get((tenant_id, user_id), ()))
