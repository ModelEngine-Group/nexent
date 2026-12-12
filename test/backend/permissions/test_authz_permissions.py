# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorization SDK, permission catalog and role helper contract tests."""

import pytest

from contracts.roles import normalize_roles
from nexent.authz import Access, PermissionResult, access, roles, table
from permissions import rbac
from permissions.catalog import (
    ACTIONS,
    MENUS,
    PERMISSION_POINTS,
    PERMISSION_POINT_CODES,
    RESOURCE_TYPES,
    is_valid_permission,
    permission_catalog_payload,
)


@pytest.fixture(autouse=True)
def reset_table():
    table.reset()
    yield
    table.reset()


def _rows(*items):
    return [
        {
            "user_role": role,
            "permission_category": "RESOURCE",
            "permission_type": resource,
            "permission_subtype": action,
            "tenant_id": tenant,
        }
        for role, resource, action, tenant in items
    ]


def test_catalog_defines_seven_actions_in_display_order():
    assert [action.code for action in ACTIONS] == [
        "view",
        "use",
        "create",
        "edit",
        "delete",
        "audit",
        "full_scope",
    ]


def test_catalog_has_seventeen_resources_and_76_unique_points():
    assert len(RESOURCE_TYPES) == 17
    assert len(PERMISSION_POINTS) == 76
    assert len(PERMISSION_POINT_CODES) == 76
    assert all(point.code == f"{point.resource_key}:{point.action}" for point in PERMISSION_POINTS)
    assert is_valid_permission("kb:view")
    assert not is_valid_permission("kb:read")
    assert not is_valid_permission("user:create")
    assert is_valid_permission("model:use")
    assert is_valid_permission("model:full_scope")
    points = {point.code: point for point in PERMISSION_POINTS}
    assert "model:use" in points["agent:create"].requires
    assert "model:use" in points["kb:create"].requires
    assert "model:use" in points["aidp_kb:create"].requires
    assert points["aidp_ontology:delete"].requires == ("aidp_ontology:view",)
    assert "agent:view" in points["agent:create"].requires
    assert "view" not in points["agent:create"].requires


def test_catalog_payload_groups_by_menu_and_keeps_order():
    payload = permission_catalog_payload(aidp_enabled=True)
    assert [action["code"] for action in payload["actions"]] == [
        "view",
        "use",
        "create",
        "edit",
        "delete",
        "audit",
        "full_scope",
    ]
    assert [page["key"] for page in payload["pages"]] == [menu.key for menu in MENUS]
    kb_page = next(page for page in payload["pages"] if page["key"] == "kb")
    assert [resource["key"] for resource in kb_page["resources"]] == ["kb", "aidp_kb"]
    assert kb_page["route"] == "/knowledges"
    memory_page = next(page for page in payload["pages"] if page["key"] == "memory")
    assert memory_page["fixed"] is True
    point = kb_page["resources"][0]["points"][0]
    assert set(point) == {"code", "name_zh", "name_en", "description_zh", "description_en", "requires"}


def test_catalog_payload_hides_aidp_when_disabled():
    payload = permission_catalog_payload(aidp_enabled=False)
    kb_page = next(page for page in payload["pages"] if page["key"] == "kb")
    assert [resource["key"] for resource in kb_page["resources"]] == ["kb"]
    assert all(page["key"] != "ontology" for page in payload["pages"])
    assert not any(
        resource["key"] == "aidp_kb"
        for page in payload["pages"]
        for resource in page["resources"]
    )


def test_normalize_roles_accepts_custom_ids_after_builtin_roles():
    assert normalize_roles(["user", "R10001", "ADMIN"]) == ("ADMIN", "USER", "R10001")
    assert normalize_roles(["R2"]) == ("R2",)
    with pytest.raises(ValueError):
        normalize_roles(["UNKNOWN"])
    with pytest.raises(ValueError):
        normalize_roles(["SU", "R2"])


def test_table_resolves_tenant_layer_then_builtin_layer():
    table.configure(
        lambda: _rows(
            ("ADMIN", "kb", "view", ""),
            ("R10001", "kb", "edit", "tenant-a"),
        )
    )
    table.refresh()
    assert table.permissions_for(["ADMIN"], "tenant-a") == frozenset({"kb:view"})
    assert table.permissions_for(["R10001"], "tenant-a") == frozenset({"kb:edit"})
    assert table.permissions_for(["R10001"], "tenant-b") == frozenset()


def test_table_loads_once_for_concurrent_first_checks():
    calls = []

    def loader():
        calls.append(1)
        return _rows(("USER", "kb", "view", ""))

    table.configure(loader)
    for _ in range(5):
        table.permissions_for(["USER"], "tenant-a")
    assert len(calls) == 1


def test_table_refresh_swaps_snapshot_and_keeps_old_on_failure():
    rows = _rows(("USER", "kb", "view", ""))
    table.configure(lambda: list(rows))
    table.refresh()
    first = table._TABLE
    assert first is not None

    rows.append({"user_role": "USER", "permission_category": "RESOURCE",
                 "permission_type": "kb", "permission_subtype": "edit", "tenant_id": ""})
    table.refresh()
    assert table.permissions_for(["USER"], "") == frozenset({"kb:view", "kb:edit"})
    assert first.permissions_for(["USER"], "") == frozenset({"kb:view"})

    def broken():
        raise RuntimeError("db down")

    table.configure(broken)
    with pytest.raises(RuntimeError):
        table.refresh()
    assert table.permissions_for(["USER"], "") == frozenset({"kb:view", "kb:edit"})


def test_first_load_failure_fails_closed_and_retries():
    calls = []

    def broken():
        calls.append(1)
        raise RuntimeError("db down")

    table.configure(broken)
    assert table.permissions_for(["USER"], "") == frozenset()
    assert table.permissions_for(["USER"], "") == frozenset()
    assert len(calls) == 2


def test_three_state_access():
    table.configure(
        lambda: _rows(
            ("R10001", "kb", "view", "tenant-a"),
            ("ADMIN", "kb", "view", ""),
            ("ADMIN", "kb", "edit", ""),
            ("ADMIN", "kb", "full_scope", ""),
        )
    )
    table.refresh()
    assert access.check(["R10001"], "kb:view", "tenant-a") is Access.SCOPED
    assert access.check(["R10001"], "kb:edit", "tenant-a") is Access.NONE
    assert access.check(["ADMIN"], "kb:edit", "tenant-a") is Access.FULL_SCOPE
    # A full-scope point for one resource does not affect another resource.
    assert access.check(["ADMIN"], "agent:edit", "tenant-a") is Access.NONE


def test_super_admin_bypasses_the_table():
    table.configure(lambda: [])
    table.refresh()
    assert access.check(["SU"], "kb:edit") is Access.FULL_SCOPE
    assert access.has_permission(["SU"], "kb:edit") is True
    assert access.allows(["SU"], "anything:at:all") is True


def test_resolve_only_attaches_groups_for_scoped_results():
    table.configure(lambda: _rows(("R10001", "kb", "view", "tenant-a")))
    table.refresh()
    scoped = access.resolve(["R10001"], "kb:view", groups=[3, 4], tenant_id="tenant-a")
    assert scoped == PermissionResult(access=Access.SCOPED, groups=(3, 4))
    full = access.resolve(["SU"], "kb:view", groups=[3], tenant_id="tenant-a")
    assert full.groups == ()
    none = access.resolve(["R10001"], "kb:edit", groups=[3], tenant_id="tenant-a")
    assert none.access is Access.NONE and none.groups == ()


def test_permission_point_objects_match_code_strings():
    table.configure(lambda: _rows(("R10001", "kb", "view", "tenant-a")))
    table.refresh()
    kb_view = next(point for point in PERMISSION_POINTS if point.code == "kb:view")
    assert access.check(["R10001"], kb_view, "tenant-a") is Access.SCOPED
    assert access.check(["R10001"], "kb:view", "tenant-a") is Access.SCOPED
    assert access.has_permission(["R10001"], kb_view, "tenant-a") is True


def test_has_permission_unions_multiple_roles():
    table.configure(
        lambda: _rows(
            ("R1", "kb", "view", "tenant-a"),
            ("R2", "agent", "view", "tenant-a"),
        )
    )
    table.refresh()
    assert access.has_permission(["R1", "R2"], "kb:view", "tenant-a")
    assert access.has_permission(["R1", "R2"], "agent:view", "tenant-a")


def test_role_helpers_match_builtin_identities():
    assert roles.is_super_admin(["SU"])
    assert not roles.is_super_admin(["ADMIN"])
    assert roles.is_tenant_admin(["ADMIN"]) and roles.is_tenant_admin(["SU"])
    assert not roles.is_tenant_admin(["DEV", "R10001"])
    assert roles.is_operations_only(["OPS"])
    assert not roles.is_operations_only(["OPS", "DEV"])
    assert roles.is_operations_or_super_admin(["OPS", "DEV"])
    assert roles.is_asset_owner(["ASSET_OWNER"])
    assert not roles.is_asset_owner(["ADMIN"])
    assert roles.is_su_or_asset_owner(["ASSET_OWNER"])
    assert roles.can_access_tenant(["SU"], "a", "b")
    assert roles.can_access_tenant(["ADMIN"], "a", "a")
    assert not roles.can_access_tenant(["ADMIN"], "a", "b")


def test_rbac_binary_and_three_state_helpers(monkeypatch):
    monkeypatch.setattr(
        rbac,
        "_points_for",
        lambda roles_arg, tenant_id=None: frozenset({"kb:view", "kb:full_scope"}),
    )
    assert rbac.has_permission(["ADMIN"], "KB:VIEW") is True
    assert rbac.has_permission(["ADMIN"], "kb:edit") is False
    assert rbac.check_permission(["ADMIN"], "kb:view") is Access.FULL_SCOPE
    assert rbac.check_permission(["ADMIN"], "agent:edit") is Access.NONE
    assert rbac.get_role_permissions(["ADMIN"]) == {"kb:view", "kb:full_scope"}


def test_rbac_super_admin_holds_whole_catalog(monkeypatch):
    monkeypatch.setattr(rbac, "_points_for", lambda roles_arg, tenant_id=None: frozenset())
    assert rbac.get_role_permissions(["SU"]) == set(PERMISSION_POINT_CODES)
    assert rbac.has_permission(["SU"], "anything:at:all") is True


def test_alternative_and_full_scope_respect_tenant():
    table.configure(lambda: _rows(("R1", "kb", "view", "t"), ("R1", "kb", "full_scope", "t")))
    assert access.require(["R1"], "kb:view", tenant_id="t")
    assert access.require(["R1"], "kb:edit", alternative="kb:view", tenant_id="t")
    assert not access.require(["R1"], "kb:edit", alternative="kb:view", tenant_id="other")
    assert access.can_access_full_scope(["R1"], "KB", tenant_id="t")
    assert not access.can_access_full_scope(["R1"], "", tenant_id="t")
    assert rbac.permissions_for_roles([], "t") == set()
    assert rbac.permissions_for_roles(["SU"], "t") == set(PERMISSION_POINT_CODES)
    assert rbac.permissions_for_roles(["R1"], "t") == {"kb:view", "kb:full_scope"}
    assert rbac.check_permission(["R1"], "", tenant_id="t") is Access.NONE
    assert rbac.check_permission(["SU"], "kb:view") is Access.FULL_SCOPE
