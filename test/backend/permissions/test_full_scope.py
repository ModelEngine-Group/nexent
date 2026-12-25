# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Full-scope lookup shared by the resource types that use resource grants."""

import pytest

import permission.authorization.rbac as rbac
from contracts.constants.constants import CAN_EDIT_ALL_USER_ROLES
from permission.authorization.full_scope import has_full_scope
from permission.authorization.grants import ResourceType

# A built-in role that does not edit every resource of its tenant.
ORDINARY = "OPS"


@pytest.fixture(autouse=True)
def permission_catalog(monkeypatch):
    """Serve the lookup from an in-memory catalog instead of the role tables."""
    catalog = {}
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset().union(*(catalog.get(role, ()) for role in roles)))
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    return catalog


@pytest.mark.parametrize("resource_type", list(ResourceType))
def test_permission_point_of_the_resource_type_gives_full_scope(permission_catalog, resource_type):
    permission_catalog[ORDINARY] = {f"{resource_type}:full_scope"}

    assert has_full_scope(ORDINARY, resource_type)


def test_permission_point_of_another_resource_type_does_not_transfer(permission_catalog):
    permission_catalog[ORDINARY] = {"kb:full_scope", "mcp:full_scope"}

    assert has_full_scope(ORDINARY, ResourceType.KB)
    assert has_full_scope(ORDINARY, ResourceType.MCP)
    assert not has_full_scope(ORDINARY, ResourceType.AIDP_KB)
    assert not has_full_scope(ORDINARY, ResourceType.AGENT)


@pytest.mark.parametrize("role", sorted(CAN_EDIT_ALL_USER_ROLES))
def test_roles_that_edit_all_resources_have_full_scope_without_a_permission_point(permission_catalog, role):
    assert has_full_scope(role, ResourceType.AIDP_KB)


@pytest.mark.parametrize("role", ["DEV", "USER", ORDINARY, ["DEV", "USER"], None])
def test_other_roles_have_no_full_scope_without_the_permission_point(permission_catalog, role):
    assert not has_full_scope(role, ResourceType.AIDP_KB)


def test_one_role_of_a_combined_identity_is_enough(permission_catalog):
    permission_catalog["USER"] = {"aidp_kb:full_scope"}

    assert has_full_scope(["DEV", "USER"], ResourceType.AIDP_KB)


def test_unknown_or_retired_role_never_has_full_scope(permission_catalog):
    # A role code that is no longer built in is rejected before the catalog is read.
    permission_catalog["AUDITOR"] = {"aidp_kb:full_scope"}

    assert not has_full_scope("AUDITOR", ResourceType.AIDP_KB)
    assert not has_full_scope(["ADMIN", "AUDITOR"], ResourceType.AIDP_KB)
