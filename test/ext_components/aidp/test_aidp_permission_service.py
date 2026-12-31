# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for ``aidp_permission_service``.

Access is resolved against a temporary SQLite database that holds the grant
tables and the AIDP registry (fixture ``aidp_grant_db``), so the grant SDK and
the registry helpers run their real SQL. Only the advisory lock, the tenant
role lookup and the PostgreSQL-only column types are replaced.
"""
from __future__ import annotations

import os
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = str(Path(__file__).resolve().parents[3])
BACKEND_ROOT = str(Path(PROJECT_ROOT) / "backend")
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)


# --- Stub nexent SDK and backend.storage.client ----------------------------


if "nexent" not in sys.modules:
    nexent_pkg = types.ModuleType("nexent")
    nexent_pkg.__path__ = []
    sys.modules["nexent"] = nexent_pkg
    nexent_utils_pkg = types.ModuleType("nexent.utils")
    nexent_utils_pkg.__path__ = []
    sys.modules["nexent.utils"] = nexent_utils_pkg
    http_client_mod = types.ModuleType("nexent.utils.http_client_manager")
    http_client_mod.http_client_manager = MagicMock()
    sys.modules["nexent.utils.http_client_manager"] = http_client_mod
    nexent_storage_pkg = types.ModuleType("nexent.storage")
    nexent_storage_pkg.__path__ = []
    sys.modules["nexent.storage"] = nexent_storage_pkg
    storage_factory_mod = types.ModuleType("nexent.storage.storage_client_factory")
    storage_factory_mod.create_storage_client_from_config = MagicMock()

    class _MinIOStorageConfig:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    storage_factory_mod.MinIOStorageConfig = _MinIOStorageConfig
    sys.modules["nexent.storage.storage_client_factory"] = storage_factory_mod

# Force fresh import of the service under test so per-test patching works.
sys.modules.pop("ext_components.aidp.services.aidp_permission_service", None)
sys.modules.pop("ext_components.aidp.database.aidp_permission_db", None)

from contracts.constants.constants import CAN_EDIT_ALL_USER_ROLES  # noqa: E402
from contracts.errors.exceptions import ValidationError  # noqa: E402
from ext_components.aidp.consts.aidp_exceptions import (  # noqa: E402
    AidpGroupValidationError,
    AidpKbNotFoundError,
    AidpKbPermissionDeniedError,
)
from ext_components.aidp.services import aidp_permission_service as svc  # noqa: E402
from infrastructure.rdb.resource_grants import ResourceGrant  # noqa: E402
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope  # noqa: E402

TENANT = "tenant"
OTHER_TENANT = "other"
EDIT = "edit"
VIEW = "view"


# --- Helpers --------------------------------------------------------------


@pytest.fixture
def scene(aidp_grant_db):
    """Groups 1 to 3 of the tenant and one knowledge base created by ``owner``."""
    for group_id in (1, 2, 3):
        aidp_grant_db.group(group_id)
    aidp_grant_db.register("kb-1", owner="owner")
    return aidp_grant_db


def _record(kb_id="kb-1", tenant_id=TENANT):
    return svc.aidp_permission_db.get_permission_by_kb_id(kb_id=kb_id, tenant_id=tenant_id)


def _grant(kb_id, *items, actor="owner"):
    assert svc.replace_grants(kb_id=kb_id, tenant_id=TENANT, grants=list(items), actor_id=actor) is True


def _permission(kb_id, user_id, tenant_id=TENANT):
    return svc._resolve_permission(_record(kb_id, tenant_id), user_id, tenant_id).permission


def _stale_grant(scene, kb_id, group_id, tenant_id=TENANT):
    """Write a grant row the SDK would refuse, for example to a deleted group."""
    scene.write(ResourceGrant, {
        "tenant_id": tenant_id, "resource_type": "aidp_kb", "resource_id": kb_id,
        "scope": "groups", "group_id": group_id, "action": EDIT,
        "created_by": "owner", "updated_by": "owner", "delete_flag": "N",
    })


# --- _resolve_permission ---------------------------------------------------


class TestResolvePermission:
    """Who gets which permission on one knowledge base."""

    def test_creator_is_edit_without_any_grant(self, scene):
        decision = svc._resolve_permission(_record(), "owner", TENANT)

        assert decision == svc.AidpPermissionDecision(
            kb_id="kb-1", tenant_id=TENANT, user_id="owner", permission="EDIT",
        )

    @pytest.mark.parametrize("role", sorted(CAN_EDIT_ALL_USER_ROLES))
    def test_full_scope_role_is_edit_without_any_grant(self, scene, role):
        scene.role("manager", role)
        # Only the role held in the tenant of the knowledge base counts.
        scene.role("manager", "USER", tenant_id=OTHER_TENANT)

        assert _permission("kb-1", "manager") == "EDIT"

    def test_full_scope_permission_point_of_this_resource_type_is_enough(self, scene):
        scene.permissions["OPS"] = {"aidp_kb:full_scope"}
        scene.role("auditor", "OPS")

        assert _permission("kb-1", "auditor") == "EDIT"

    def test_full_scope_permission_point_of_another_resource_type_does_not_apply(self, scene):
        scene.permissions["OPS"] = {"kb:full_scope"}
        scene.role("auditor", "OPS")

        assert _permission("kb-1", "auditor") is None

    @pytest.mark.parametrize("role", ["USER", "DEV", "OPS"])
    def test_ordinary_role_without_grant_has_no_access(self, scene, role):
        scene.role("worker", role)

        assert _permission("kb-1", "worker") is None

    def test_edit_grant_member_is_edit(self, scene):
        scene.member("member", 1)
        _grant("kb-1", (1, EDIT))

        assert _permission("kb-1", "member") == "EDIT"

    def test_view_grant_member_is_read_only(self, scene):
        scene.member("member", 1)
        _grant("kb-1", (1, VIEW))

        assert _permission("kb-1", "member") == "READ_ONLY"

    @pytest.mark.parametrize("action", [EDIT, VIEW])
    def test_non_member_gets_nothing_from_the_grant(self, scene, action):
        scene.member("member", 2)
        _grant("kb-1", (1, action))

        assert _permission("kb-1", "member") is None

    def test_best_matching_grant_wins(self, scene):
        scene.member("member", 1)
        scene.member("member", 2)
        _grant("kb-1", (1, VIEW), (2, EDIT))

        assert _permission("kb-1", "member") == "EDIT"

    def test_group_grant_does_not_depend_on_the_role(self, scene):
        scene.role("member", "UNKNOWN")
        scene.member("member", 1)
        _grant("kb-1", (1, EDIT))

        assert _permission("kb-1", "member") == "EDIT"

    def test_supplied_role_skips_the_role_lookup(self, scene):
        scene.role("manager", "ADMIN")

        with patch.object(svc, "_get_user_role", side_effect=AssertionError("role lookup must be skipped")):
            decision = svc._resolve_permission(_record(), "manager", TENANT, user_role="ADMIN")

        assert decision.permission == "EDIT"

    def test_legacy_columns_are_not_consulted(self, aidp_grant_db):
        aidp_grant_db.group(1)
        aidp_grant_db.member("member", 1)
        # A row written by an earlier release says "EDIT" for group 1.
        aidp_grant_db.register("legacy", owner="owner", legacy=("EDIT", [1]))

        assert _permission("legacy", "member") is None

    def test_missing_record_raises_not_found(self):
        with pytest.raises(AidpKbNotFoundError):
            svc._resolve_permission({}, "member", TENANT)


# --- require_permission ---------------------------------------------------


class TestRequirePermission:
    def test_read_is_allowed_for_a_view_grant_member(self, scene):
        scene.member("member", 1)
        _grant("kb-1", (1, VIEW))

        decision = svc.require_permission("kb-1", "member", TENANT, required="READ")

        assert decision.permission == "READ_ONLY"

    def test_edit_is_denied_for_a_view_grant_member(self, scene):
        scene.member("member", 1)
        _grant("kb-1", (1, VIEW))

        with pytest.raises(AidpKbPermissionDeniedError) as exc:
            svc.require_permission("kb-1", "member", TENANT, required="EDIT")

        assert (exc.value.kb_id, exc.value.user_id, exc.value.required) == ("kb-1", "member", "EDIT")

    def test_edit_is_allowed_for_an_edit_grant_member(self, scene):
        scene.member("member", 1)
        _grant("kb-1", (1, EDIT))

        decision = svc.require_permission("kb-1", "member", TENANT, required="EDIT")

        assert decision.permission == "EDIT"

    @pytest.mark.parametrize("required", ["READ", "EDIT"])
    def test_creator_and_full_scope_role_pass_any_requirement(self, scene, required):
        scene.role("manager", "ADMIN")

        assert svc.require_permission("kb-1", "owner", TENANT, required=required).permission == "EDIT"
        assert svc.require_permission("kb-1", "manager", TENANT, required=required).permission == "EDIT"

    @pytest.mark.parametrize("required", ["READ", "EDIT"])
    def test_user_without_grant_is_denied(self, scene, required):
        with pytest.raises(AidpKbPermissionDeniedError):
            svc.require_permission("kb-1", "stranger", TENANT, required=required)

    def test_missing_record_raises_not_found(self, scene):
        with pytest.raises(AidpKbNotFoundError) as exc:
            svc.require_permission("kb-missing", "member", TENANT, required="READ")

        assert (exc.value.kb_id, exc.value.tenant_id) == ("kb-missing", TENANT)

    def test_registry_row_of_another_tenant_is_not_found_for_its_creator(self, aidp_grant_db):
        aidp_grant_db.register("kb-1", owner="owner", tenant_id=OTHER_TENANT)

        with pytest.raises(AidpKbNotFoundError):
            svc.require_permission("kb-1", "owner", TENANT, required="READ")

    def test_unsupported_required_raises_value_error(self):
        with pytest.raises(ValueError, match="Unsupported required permission"):
            svc.require_permission("kb-1", "owner", TENANT, required="INVALID")


# --- Grant lifecycle -------------------------------------------------------


class TestGrantLifecycle:
    """Grant, revoke and tenant isolation through the public write helpers."""

    def test_grant_takes_effect_at_once(self, scene):
        scene.member("member", 1)
        with pytest.raises(AidpKbPermissionDeniedError):
            svc.require_permission("kb-1", "member", TENANT, required="READ")

        _grant("kb-1", (1, VIEW))

        decision = svc.require_permission("kb-1", "member", TENANT, required="READ")
        assert decision.permission == "READ_ONLY"
        with pytest.raises(AidpKbPermissionDeniedError):
            svc.require_permission("kb-1", "member", TENANT, required="EDIT")

        _grant("kb-1", (1, EDIT))

        decision = svc.require_permission("kb-1", "member", TENANT, required="EDIT")
        assert decision.permission == "EDIT"

    def test_access_ends_when_the_grant_is_revoked(self, scene):
        scene.member("member", 1)
        _grant("kb-1", (1, EDIT))
        assert svc.get_allowed_kds_list("member", TENANT) == ["kb-1"]

        _grant("kb-1")

        with pytest.raises(AidpKbPermissionDeniedError):
            svc.require_permission("kb-1", "member", TENANT, required="READ")
        assert svc.get_allowed_kds_list("member", TENANT) == []
        assert scene.grants("kb-1") == []

    def test_replacing_grants_keeps_only_the_last_submission(self, scene):
        _grant("kb-1", (1, EDIT), (2, VIEW))
        _grant("kb-1", (3, VIEW))

        assert scene.grants("kb-1") == [("groups", 3, "view")]

    def test_cross_tenant_group_is_rejected_and_the_registry_row_is_not_kept(self, scene):
        scene.group(7, tenant_id=OTHER_TENANT)

        with pytest.raises(ValidationError):
            svc.create_permission_with_grants(
                kb_id="kb-2", kds_name="Two", owner_user_id="owner", tenant_id=TENANT,
                grants=[(7, EDIT)], created_by="owner",
            )

        assert _record("kb-2") is None
        assert scene.grants("kb-2") == []

    def test_cross_tenant_group_is_rejected_when_grants_are_replaced(self, scene):
        scene.group(7, tenant_id=OTHER_TENANT)
        _grant("kb-1", (1, VIEW))

        with pytest.raises(ValidationError):
            _grant("kb-1", (7, EDIT), actor="someone-else")

        assert scene.grants("kb-1") == [("groups", 1, "view")]
        assert scene.registry_row("kb-1")["updated_by"] == "owner"

    def test_deleted_group_is_rejected(self, scene):
        scene.group(7, deleted=True)

        with pytest.raises(ValidationError):
            _grant("kb-1", (7, EDIT))

        assert scene.grants("kb-1") == []

    def test_grants_of_another_tenant_are_not_read(self, scene):
        scene.member("member", 1)
        # The same group id, recorded for the same knowledge base under another tenant.
        _stale_grant(scene, "kb-1", 1, tenant_id=OTHER_TENANT)

        assert _permission("kb-1", "member") is None


# --- Grant writes ----------------------------------------------------------


class TestGrantWrites:
    def test_create_writes_the_registry_row_and_its_grants_together(self, scene):
        svc.create_permission_with_grants(
            kb_id="kb-2", kds_name="Two", owner_user_id="owner", tenant_id=TENANT,
            grants=[(1, EDIT), (2, VIEW)], created_by="owner",
        )

        row = _record("kb-2")
        assert (row["owner_user_id"], row["kds_name"], row["resource_status"]) == ("owner", "Two", "CREATING")
        assert scene.grants("kb-2") == [("groups", 1, "edit"), ("groups", 2, "view")]

    def test_create_without_grants_registers_a_knowledge_base_only_its_creator_reaches(self, scene):
        svc.create_permission_with_grants(
            kb_id="kb-2", kds_name="Two", owner_user_id="owner", tenant_id=TENANT,
        )

        assert scene.grants("kb-2") == []
        assert _permission("kb-2", "owner") == "EDIT"
        assert _permission("kb-2", "stranger") is None

    def test_replace_returns_false_for_an_unknown_knowledge_base_and_writes_nothing(self, scene):
        replaced = svc.replace_grants(
            kb_id="kb-missing", tenant_id=TENANT, grants=[(1, EDIT)], actor_id="owner",
        )

        assert replaced is False
        assert scene.grants("kb-missing") == []

    def test_replace_records_the_actor_and_the_new_grants(self, scene):
        _grant("kb-1", (1, EDIT))

        assert svc.replace_grants(
            kb_id="kb-1", tenant_id=TENANT, grants=[(2, VIEW)], actor_id="admin",
        ) is True

        assert scene.registry_row("kb-1")["updated_by"] == "admin"
        assert scene.grants("kb-1") == [("groups", 2, "view")]

    def test_delete_removes_the_row_and_its_grants(self, scene):
        _grant("kb-1", (1, EDIT), (2, VIEW))

        assert svc.delete_permission_with_grants(kb_id="kb-1", tenant_id=TENANT, updated_by="owner") is True

        row = scene.registry_row("kb-1")
        assert (row["delete_flag"], row["resource_status"], row["updated_by"]) == ("Y", "DELETE_PENDING", "owner")
        assert scene.grants("kb-1") == []
        assert _record("kb-1") is None

    def test_delete_removes_grants_that_outlived_the_row(self, scene):
        _grant("kb-1", (1, EDIT))
        svc.soft_delete_permission(kb_id="kb-1", tenant_id=TENANT)

        assert svc.delete_permission_with_grants(kb_id="kb-1", tenant_id=TENANT) is False
        assert scene.grants("kb-1") == []

    def test_delete_in_another_tenant_changes_nothing(self, scene):
        _grant("kb-1", (1, EDIT))

        assert svc.delete_permission_with_grants(kb_id="kb-1", tenant_id=OTHER_TENANT) is False

        assert scene.registry_row("kb-1")["delete_flag"] == "N"
        assert scene.grants("kb-1") == [("groups", 1, "edit")]


# --- Grant summary ---------------------------------------------------------


class TestGrantSummary:
    def test_no_grant_is_private(self, scene):
        assert svc.get_grant_summary("kb-1", TENANT) == {"ingroup_permission": "PRIVATE", "group_ids": []}

    def test_only_edit_grants_are_edit(self, scene):
        _grant("kb-1", (2, EDIT), (1, EDIT))

        assert svc.get_grant_summary("kb-1", TENANT) == {"ingroup_permission": "EDIT", "group_ids": [1, 2]}

    def test_one_view_grant_is_read_only(self, scene):
        _grant("kb-1", (1, VIEW), (2, EDIT))

        assert svc.get_grant_summary("kb-1", TENANT) == {
            "ingroup_permission": "READ_ONLY", "group_ids": [1, 2],
        }

    def test_everyone_scope_rows_are_not_summarized_as_groups(self):
        summary = svc.grant_summary([GrantRecord(GrantScope.ALL, GrantAction.EDIT)])

        assert summary == {"ingroup_permission": "PRIVATE", "group_ids": []}


# --- Lists and whitelists --------------------------------------------------


@pytest.fixture
def catalog(aidp_grant_db):
    """Six knowledge bases of the tenant and one of another tenant."""
    for group_id in (1, 2, 3):
        aidp_grant_db.group(group_id)
    aidp_grant_db.group(4, deleted=True)
    aidp_grant_db.group(7, tenant_id=OTHER_TENANT)
    aidp_grant_db.register("kb-edit", owner="owner")
    aidp_grant_db.register("kb-view", owner="owner")
    aidp_grant_db.register("kb-private", owner="owner")
    aidp_grant_db.register("kb-unnamed", owner="owner", name="")
    aidp_grant_db.register("kb-legacy", owner="owner", legacy=("EDIT", [3]))
    aidp_grant_db.register("kb-stale", owner="owner")
    aidp_grant_db.register("kb-foreign", owner="owner", tenant_id=OTHER_TENANT)
    aidp_grant_db.member("worker", 1)
    aidp_grant_db.member("editor", 2)
    aidp_grant_db.member("ghost", 4)
    aidp_grant_db.member("ghost", 7)
    aidp_grant_db.role("admin", "ADMIN")
    aidp_grant_db.role("worker", "USER")
    aidp_grant_db.role("outsider", "DEV")

    _grant("kb-edit", (1, EDIT))
    _grant("kb-view", (1, VIEW))
    _grant("kb-unnamed", (2, EDIT))
    _stale_grant(aidp_grant_db, "kb-stale", 4)
    return aidp_grant_db


# Registry order: creation time descending, then id descending.
TENANT_KB_IDS = ["kb-stale", "kb-legacy", "kb-unnamed", "kb-private", "kb-view", "kb-edit"]


class TestAccessibleLists:
    @pytest.mark.parametrize(
        "user,expected",
        [
            ("owner", TENANT_KB_IDS),
            ("admin", TENANT_KB_IDS),
            ("worker", ["kb-view", "kb-edit"]),
            ("editor", ["kb-unnamed"]),
            ("ghost", []),
            ("outsider", []),
        ],
    )
    def test_whitelist_follows_the_grants(self, catalog, user, expected):
        assert svc.get_allowed_kds_list(user, TENANT) == expected

    def test_pagination_applies_after_filtering(self, catalog):
        first = svc.get_accessible_kbs("owner", TENANT, page=1, page_size=4)
        second = svc.get_accessible_kbs("owner", TENANT, page=2, page_size=4)

        assert [row["kb_id"] for row in first] == TENANT_KB_IDS[:4]
        assert [row["kb_id"] for row in second] == TENANT_KB_IDS[4:]
        assert svc.count_accessible_kbs("owner", TENANT) == 6

    def test_count_matches_the_visible_rows(self, catalog):
        assert svc.count_accessible_kbs("worker", TENANT) == 2
        assert [row["kb_id"] for row in svc.get_accessible_kbs("worker", TENANT)] == ["kb-view", "kb-edit"]
        assert svc.count_accessible_kbs("ghost", TENANT) == 0

    def test_rows_carry_the_effective_permission_and_the_grant_summary(self, catalog):
        worker = {row["kb_id"]: row for row in svc.get_accessible_kbs("worker", TENANT)}
        admin = {row["kb_id"]: row for row in svc.get_accessible_kbs("admin", TENANT)}

        def summary(row):
            return row["permission"], row["ingroup_permission"], row["group_ids"]

        assert summary(worker["kb-edit"]) == ("EDIT", "EDIT", [1])
        assert summary(worker["kb-view"]) == ("READ_ONLY", "READ_ONLY", [1])
        assert summary(admin["kb-unnamed"]) == ("EDIT", "EDIT", [2])
        assert summary(admin["kb-private"]) == ("EDIT", "PRIVATE", [])
        # The legacy columns of this row still say "EDIT" for group 3.
        assert _record("kb-legacy")["ingroup_permission"] == "EDIT"
        assert summary(admin["kb-legacy"]) == ("EDIT", "PRIVATE", [])
        assert summary(admin["kb-stale"]) == ("EDIT", "PRIVATE", [])

    def test_filter_drops_denied_and_foreign_ids_and_keeps_the_order(self, catalog):
        result = svc.filter_accessible_kds(
            ["kb-private", "kb-edit", "kb-foreign", "kb-view", "kb-unnamed"], "worker", TENANT,
        )

        assert result == ["kb-edit", "kb-view"]

    def test_filter_returns_empty_for_an_empty_input(self, catalog):
        assert svc.filter_accessible_kds([], "worker", TENANT) == []

    def test_intersection_keeps_the_remote_catalog_order(self, catalog):
        remote = [
            {"kds_id": "kb-private", "kds_name": "Remote private"},
            {"kds_id": "kb-edit", "kds_name": "Remote edit"},
            {"kds_id": "kb-foreign", "kds_name": "Remote foreign"},
            {"kds_id": "kb-view", "kds_name": "Remote view"},
        ]

        result = svc.intersect_accessible_kbs(remote, user_id="worker", tenant_id=TENANT)

        assert [item["kds_id"] for item in result] == ["kb-edit", "kb-view"]
        assert [item["kds_name"] for item in result] == ["Remote edit", "Remote view"]
        assert [item["permission"] for item in result] == ["EDIT", "READ_ONLY"]

    def test_name_map_covers_the_whole_tenant_and_skips_empty_names(self, catalog):
        _, name_map = svc.intersect_accessible_kbs_with_name_map(
            [{"kds_id": "kb-view"}], user_id="outsider", tenant_id=TENANT,
        )

        assert name_map == {kb_id: kb_id for kb_id in TENANT_KB_IDS if kb_id != "kb-unnamed"}

    @pytest.mark.parametrize(
        "user,expected",
        [
            ("owner", {kb_id: kb_id for kb_id in TENANT_KB_IDS if kb_id != "kb-unnamed"}),
            ("admin", {kb_id: kb_id for kb_id in TENANT_KB_IDS if kb_id != "kb-unnamed"}),
            ("worker", {"kb-view": "kb-view", "kb-edit": "kb-edit"}),
            ("ghost", {}),
        ],
    )
    def test_tool_name_map_lists_only_accessible_knowledge_bases(self, catalog, user, expected):
        assert svc.get_kds_name_to_id_map(user, TENANT) == expected


class TestBatchResolution:
    def test_batch_results_equal_the_single_resource_resolution(self, catalog):
        rows = svc.aidp_permission_db.list_all_permissions_by_tenant(tenant_id=TENANT)

        for user in ("owner", "admin", "worker", "editor", "ghost", "outsider", "unknown-user"):
            batch = {row["kb_id"]: row["permission"] for row in svc._with_effective_permissions(rows, user, TENANT)}
            for row in rows:
                assert batch.get(row["kb_id"]) == _permission(row["kb_id"], user), (user, row["kb_id"])

    def test_batch_leaves_out_rows_the_user_cannot_read(self, catalog):
        rows = svc._with_effective_permissions(
            svc.aidp_permission_db.list_all_permissions_by_tenant(tenant_id=TENANT), "worker", TENANT,
        )

        assert [row["kb_id"] for row in rows] == ["kb-view", "kb-edit"]

    def test_empty_input_returns_empty_without_reading_the_database(self, scene):
        with patch.object(svc, "get_db_session", side_effect=AssertionError("no database access expected")):
            assert svc._with_effective_permissions([], "worker", TENANT) == []


# --- _validate_group_ids_strict --------------------------------------------


class TestValidateGroupIdsStrict:
    def test_returns_every_id_when_all_belong_to_the_tenant(self, scene):
        assert svc._validate_group_ids_strict([1, 2], TENANT) == [1, 2]

    def test_rejects_a_group_of_another_tenant(self, scene):
        scene.group(7, tenant_id=OTHER_TENANT)

        with pytest.raises(AidpGroupValidationError) as exc:
            svc._validate_group_ids_strict([1, 7], TENANT)

        assert (exc.value.invalid_ids, exc.value.tenant_id) == ([7], TENANT)

    def test_rejects_a_deleted_group(self, scene):
        scene.group(7, deleted=True)

        with pytest.raises(AidpGroupValidationError) as exc:
            svc._validate_group_ids_strict([7], TENANT)

        assert exc.value.invalid_ids == [7]

    def test_empty_returns_empty(self, scene):
        assert svc._validate_group_ids_strict([], TENANT) == []


# --- _parse_group_ids ------------------------------------------------------


class TestParseGroupIds:
    def test_none_returns_empty(self):
        assert svc._parse_group_ids(None) == []

    def test_comma_separated_string(self):
        assert svc._parse_group_ids("1, 2, 3") == [1, 2, 3]

    def test_json_array_normalizes_string_and_numeric_ids(self):
        assert svc._parse_group_ids(["7", 8]) == [7, 8]

    def test_unsupported_type_raises_value_error(self):
        with pytest.raises(ValueError, match="Unsupported group_ids payload"):
            svc._parse_group_ids(12345)


# --- Direct DB passthrough helpers -----------------------------------------


class TestDbPassthroughHelpers:
    def test_create_permission_delegates_to_db(self, monkeypatch):
        mock_create = MagicMock(return_value=42)
        monkeypatch.setattr(svc.aidp_permission_db, "create_permission", mock_create)
        result = svc.create_permission(kb_id="kb-1", owner_user_id="u", tenant_id="t")
        assert result == 42
        mock_create.assert_called_once()

    def test_update_permission_delegates_to_db(self, monkeypatch):
        mock_update = MagicMock(return_value=True)
        monkeypatch.setattr(svc.aidp_permission_db, "update_permission", mock_update)
        result = svc.update_permission(kb_id="kb-1", tenant_id="t", ingroup_permission="EDIT")
        assert result is True
        mock_update.assert_called_once()

    def test_soft_delete_permission_delegates_to_db(self, monkeypatch):
        mock_delete = MagicMock(return_value=True)
        monkeypatch.setattr(svc.aidp_permission_db, "soft_delete_permission", mock_delete)
        result = svc.soft_delete_permission(kb_id="kb-1", tenant_id="t")
        assert result is True
        mock_delete.assert_called_once()

    def test_update_resource_status_delegates_to_db(self, monkeypatch):
        mock_status = MagicMock(return_value=True)
        monkeypatch.setattr(svc.aidp_permission_db, "update_resource_status", mock_status)
        result = svc.update_resource_status(kb_id="kb-1", tenant_id="t", status="ACTIVE")
        assert result is True
        mock_status.assert_called_once()


# --- _get_user_role --------------------------------------------------------


class TestUserLookupHelpers:
    def test_get_user_role_reads_the_tenant_role(self, monkeypatch):
        mock_role = MagicMock(return_value="ADMIN")
        monkeypatch.setattr(svc.account_access, "get_user_role_by_tenant", mock_role)
        result = svc._get_user_role("user-1", "tenant-a")
        assert result == "ADMIN"
        mock_role.assert_called_once_with("user-1", "tenant-a")


# --- _decision_meets -------------------------------------------------------


def _decision(permission):
    return svc.AidpPermissionDecision(kb_id="kb-1", tenant_id="t", user_id="u", permission=permission)


class TestDecisionMeets:
    def test_unsupported_required_raises_value_error(self):
        with pytest.raises(ValueError, match="Unsupported required permission"):
            svc._decision_meets(_decision("EDIT"), required="INVALID")

    @pytest.mark.parametrize("permission,read,edit", [
        ("EDIT", True, True),
        ("READ_ONLY", True, False),
        (None, False, False),
    ])
    def test_required_levels(self, permission, read, edit):
        assert svc._decision_meets(_decision(permission), "READ") is read
        assert svc._decision_meets(_decision(permission), "EDIT") is edit


# --- _intersect_accessible_rows --------------------------------------------


class TestIntersectAccessibleRows:
    """Pure merging of the remote catalog with rows that were already resolved."""

    def test_order_follows_remote_and_merges_protected_fields(self):
        local_rows = [
            {
                "kb_id": "k1", "kds_name": "Local KB 1", "tenant_id": "t",
                "owner_user_id": "owner", "ingroup_permission": "READ_ONLY",
                "creator_name": None, "group_ids": [1], "permission": "READ_ONLY",
            },
            {"kb_id": "k2", "kds_name": "Local KB 2", "owner_user_id": "owner", "permission": "EDIT"},
        ]

        result = svc._intersect_accessible_rows(
            [
                {"kds_id": "k1", "kds_name": "Remote KB 1", "permission": "REMOTE"},
                {"kds_id": "k2", "kds_name": "Remote KB 2"},
            ],
            local_rows,
        )

        assert [item["kds_id"] for item in result] == ["k1", "k2"]
        first, second = result
        assert first["kds_name"] == "Remote KB 1"
        assert first["permission"] == "READ_ONLY"
        assert (first["tenant_id"], first["owner_user_id"], first["creator_name"]) == ("t", "owner", None)
        assert (first["kb_id"], first["kds_id"]) == ("k1", "k1")
        assert second["permission"] == "EDIT"

    def test_skips_entries_without_a_resolved_local_row(self):
        remote = [None, {"kds_name": "no id"}, {"kds_id": "k1"}]
# ---------------------------------------------------------------------------
# require_permission ValueError for unsupported required (line 395)
# ---------------------------------------------------------------------------


class TestRequirePermissionInvalidRequired:
    def test_unsupported_required_raises_value_error(self):
        with pytest.raises(ValueError, match="Unsupported required permission"):
            svc.require_permission("kb-1", "u", "t", required="INVALID")


# ---------------------------------------------------------------------------
# get_kds_name_to_id_map (lines 381-409)
# ---------------------------------------------------------------------------


class TestGetKdsNameToIdMap:
    """Covers get_kds_name_to_id_map: mirrors get_allowed_kds_list but
    returns {kds_name: kb_id} and skips rows with empty kds_name."""

    def test_management_role_includes_shared_rows_with_name(self, catalog):
        accessible = svc.get_kds_name_to_id_map("admin", TENANT)
        assert accessible["kb-edit"] == "kb-edit"
        assert "kb-unnamed" not in accessible


# --- intersect_accessible_kbs -------------------------------------------------


class TestIntersectAccessibleKbs:
    def test_skips_missing_ids_and_permissionless(self):
        with patch.object(
            svc,
            "_compute_accessible_rows_with_name_map",
            return_value=([], {}),
        ):
            remote = [
                None,
                {"kds_name": "no id"},
                {"kds_id": "k1"},  # no local permission
            ]
            assert svc.intersect_accessible_kbs(remote, "u", "t") == []

        assert svc._intersect_accessible_rows(remote, []) == []

    def test_dedupes_remote_ids(self):
        result = svc._intersect_accessible_rows(
            [{"kds_id": "k1", "kds_name": "First"}, {"kds_id": "k1", "kds_name": "Duplicate"}],
            [{"kb_id": "k1", "permission": "EDIT"}],
        )

        assert len(result) == 1
        assert result[0]["kds_name"] == "First"

    @pytest.mark.parametrize("kds_id", [0, 7])
    def test_treats_numeric_ids_as_strings(self, kds_id):
        remote = [{"kds_id": kds_id}]
        result = svc._intersect_accessible_rows(remote, [{"kb_id": str(kds_id), "permission": "EDIT"}])

        assert result[0]["kb_id"] == result[0]["kds_id"] == str(kds_id)
        assert svc._intersect_accessible_rows(remote, []) == []
