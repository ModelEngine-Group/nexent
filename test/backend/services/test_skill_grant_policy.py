# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Skill access policy and the boundary between editing a skill's content and changing its grants.

The policy module, the service and the grant resolver are the real ones; the
grant table is an in-memory copy.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import permission.authorization.rbac as rbac
from contracts.errors.exceptions import ForbiddenError, SkillException, ValidationError
from management.services.skill import files, local_config
from management.services.skill import permission as policy
from management.services.skill import service as module
from tools.skill.cache import SkillYamlCache
from permission.authorization.grants import GrantAction
from test.common.skill_grants import SkillGrants

TENANT = "a"
EXISTING = {
    "skill_id": 7,
    "name": "shared",
    "tenant_id": TENANT,
    "created_by": "owner",
    "source": "custom",
    "description": "Old",
    "content": "# Old",
    "tags": [],
    "group_ids": [7, 8],
    "ingroup_permission": "EDIT",
    "config_schemas": [],
    "config_values": {},
}
SAME_GRANTS = {"scope": "groups", "items": [{"group_id": 8, "action": "edit"}, {"group_id": 7, "action": "edit"}]}
OTHER_GRANTS = {"scope": "groups", "items": [{"group_id": 9, "action": "view"}]}
NO_GRANTS = {"scope": "groups", "items": []}


def grant_of(*pairs):
    return {"scope": "groups", "items": [{"group_id": group_id, "action": action} for group_id, action in pairs]}


@pytest.fixture(autouse=True)
def grants(mocker, monkeypatch):
    """Serve full scope from an in-memory catalog and grants from memory; the real lookups run."""
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset())
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    mocker.patch.object(policy, "get_user_role_by_tenant", return_value="USER")
    return SkillGrants(mocker, full_scope_roles=None)


@pytest.fixture
def service(tmp_path, monkeypatch):
    """A service whose local skill directory is an empty temporary folder."""
    # The repository is in memory here. Exercise grant writes inside the catalog callback.
    monkeypatch.setattr("management.services.skill.versions.save_catalog",
                        lambda service, tenant, user, operation, **kwargs: operation())
    monkeypatch.setattr(files, "CONTAINER_SKILLS_PATH", str(tmp_path))
    monkeypatch.setattr(local_config, "CONTAINER_SKILLS_PATH", str(tmp_path))
    monkeypatch.setattr(module, "skill_yaml_cache", SkillYamlCache())
    manager = Mock()
    manager.resolve_tenant_dir.return_value = str(tmp_path)
    value = module.SkillService(skill_manager=manager, tenant_id=TENANT)
    monkeypatch.setattr(value, "_resolve_local_skills_dir_for_overlay", lambda: str(tmp_path))
    return value


class TestAccessPolicy:
    def test_the_callers_role_is_looked_up_in_the_tenant_that_owns_the_skill(self, grants, mocker):
        lookup = mocker.patch.object(policy, "get_user_role_by_tenant", return_value="USER")
        grants.grant(7, GrantAction.VIEW, tenant_id=TENANT, user_id="reader")

        assert policy.skill_access(EXISTING, "reader") == GrantAction.VIEW
        lookup.assert_called_once_with(user_id="reader", tenant_id=TENANT)

    def test_a_role_held_in_another_tenant_grants_nothing(self, mocker):
        mocker.patch.object(
            policy, "get_user_role_by_tenant", side_effect=lambda user_id, tenant_id: "ADMIN" if tenant_id == "other" else "USER"
        )

        assert policy.skill_access(dict(EXISTING, tenant_id="other"), "reader") == GrantAction.EDIT
        assert policy.skill_access(EXISTING, "reader") is None

    def test_many_skills_are_resolved_against_the_grant_table_of_their_own_tenant(self, grants):
        grants.grant(7, GrantAction.VIEW, user_id="reader")
        grants.grant(8, GrantAction.EDIT, user_id="reader")
        # Kept for the caller's tenant, but named for a skill that is global: it opens nothing.
        grants.grant(10, GrantAction.EDIT, user_id="reader")
        # Kept for another tenant, whose own skill it opens.
        grants.grant(11, GrantAction.VIEW, tenant_id="other", user_id="reader")
        global_row = {key: value for key, value in EXISTING.items() if key != "tenant_id"}
        rows = [
            EXISTING,
            dict(EXISTING, skill_id=8),
            dict(EXISTING, skill_id=9),
            dict(global_row, skill_id=10),
            dict(EXISTING, skill_id=11, tenant_id="other"),
        ]

        assert policy.skill_access_map(rows, user_id="reader", tenant_id=TENANT) == {
            7: GrantAction.VIEW,
            8: GrantAction.EDIT,
            11: GrantAction.VIEW,
        }

    def test_no_user_sees_no_skill_in_a_list(self):
        assert policy.skill_access_map([EXISTING], user_id=None, tenant_id=TENANT) == {}


class TestAccessChanges:
    def test_an_update_without_grant_information_changes_no_access(self):
        assert policy._has_skill_access_changes(EXISTING, {"description": "New"}) is False
        assert policy._resolve_skill_access_update(EXISTING, {"description": "New"}, "editor") is None

    def test_a_request_that_repeats_the_stored_grants_is_not_an_access_change(self, grants):
        grants.grant(7, GrantAction.EDIT, group_id=7, tenant_id=TENANT, user_id="editor")
        grants.grant(7, GrantAction.EDIT, group_id=8, tenant_id=TENANT, user_id="editor")

        # Order and wording do not matter: the grants equal the stored ones.
        assert policy._has_skill_access_changes(EXISTING, {"grant": SAME_GRANTS}) is False
        assert policy._resolve_skill_access_update(EXISTING, {"grant": SAME_GRANTS}, "editor") is None

    def test_a_request_that_differs_from_the_stored_grants_is_an_access_change(self, grants):
        grants.grant(7, GrantAction.EDIT, group_id=7, tenant_id=TENANT, user_id="editor")
        grants.grant(7, GrantAction.EDIT, group_id=8, tenant_id=TENANT, user_id="editor")

        assert policy._has_skill_access_changes(EXISTING, {"grant": OTHER_GRANTS}) is True
        assert policy._has_skill_access_changes(EXISTING, {"grant": NO_GRANTS}) is True
        # The summary columns are not asked: they may round a mixed grant up.
        assert policy._has_skill_access_changes(EXISTING, {"group_ids": [7, 8], "ingroup_permission": "EDIT"}) is False

    def test_a_legacy_request_is_compared_with_the_summary_columns(self):
        same = {"group_ids": [8, 7], "ingroup_permission": "EDIT"}
        changed = {"group_ids": [7], "ingroup_permission": "EDIT"}

        assert policy._has_skill_access_changes(EXISTING, same) is False
        assert policy._resolve_skill_access_update(EXISTING, same, "editor") is None
        assert policy._has_skill_access_changes(EXISTING, changed) is True
        with pytest.raises(ForbiddenError, match="Not authorized to update skill access"):
            policy._resolve_skill_access_update(EXISTING, changed, "editor")
        assert policy._resolve_skill_access_update(EXISTING, changed, "owner") == [(7, "edit")]

    def test_an_edit_grant_holder_cannot_change_the_grants(self, grants):
        grants.grant(7, GrantAction.EDIT, tenant_id=TENANT, user_id="editor")

        with pytest.raises(ForbiddenError, match="Not authorized to update skill access"):
            policy._resolve_skill_access_update(EXISTING, {"grant": OTHER_GRANTS}, "editor")

    def test_the_creator_changes_the_grants(self, grants):
        for group_id in (7, 8):
            grants.grant(7, GrantAction.EDIT, group_id=group_id, tenant_id=TENANT)

        assert policy._resolve_skill_access_update(EXISTING, {"grant": OTHER_GRANTS}, "owner") == [(9, "view")]
        assert policy._resolve_skill_access_update(EXISTING, {"grant": NO_GRANTS}, "owner") == []

    def test_removing_grants_that_nobody_holds_writes_nothing(self):
        """The grant table, not the summary columns, states what is stored."""
        assert policy._resolve_skill_access_update(EXISTING, {"grant": NO_GRANTS}, "owner") is None

    def test_a_full_scope_role_of_the_owning_tenant_changes_the_grants(self, mocker):
        lookup = mocker.patch.object(policy, "get_user_role_by_tenant", return_value="ADMIN")

        assert policy._resolve_skill_access_update(EXISTING, {"grant": OTHER_GRANTS}, "admin") == [(9, "view")]
        lookup.assert_called_with(user_id="admin", tenant_id=TENANT)

    def test_a_trusted_call_without_a_user_is_not_refused(self):
        assert policy._resolve_skill_access_update(EXISTING, {"grant": OTHER_GRANTS}, None) == [(9, "view")]


class TestCreateSkill:
    @pytest.fixture
    def create(self, mocker, grants):
        """A stand-in for the repository write that keeps the grants the way the grant table would."""
        mocker.patch.object(module.skill_db, "get_skill_by_name", return_value=None)

        def store(data, tenant_id, *, grant_items):
            for group_id, action in grant_items:
                grants.grant(41, action, group_id=group_id, tenant_id=tenant_id, user_id=f"member-{group_id}")
            return {
                "skill_id": 41, "name": data["name"], "tenant_id": tenant_id, "created_by": data["created_by"],
                "source": "custom", "description": "A skill", "content": "# Content", "tags": [], "tool_ids": [],
                "config_schemas": [], "config_values": {},
            }

        return mocker.patch.object(module.skill_db, "create_skill", side_effect=store)

    def test_a_new_skill_is_visible_to_the_groups_of_its_grant_only(self, service, create, grants):
        request = {"name": "new", "description": "A skill", "content": "# Content", "grant": grant_of((7, "view"), (8, "edit"))}

        created = service.create_skill(request, TENANT, "author")

        # The grant takes effect: a member of a granted group sees the skill with the granted action.
        assert policy.skill_access(created, "member-7") == GrantAction.VIEW
        assert policy.skill_access(created, "member-8") == GrantAction.EDIT
        assert policy.skill_access(created, "stranger") is None
        # A grant of another tenant opens nothing.
        assert policy.skill_access(dict(created, tenant_id="other"), "member-8") is None
        # A revoked grant closes the skill again; the creator keeps editing it.
        grants.revoke(41, tenant_id=TENANT)
        assert policy.skill_access(created, "member-8") is None
        assert policy.skill_access(created, "author") == GrantAction.EDIT

    @pytest.mark.parametrize(
        ("fields", "expected"),
        [
            ({}, []),
            ({"group_ids": [7], "ingroup_permission": "READ_ONLY"}, [(7, "view")]),
            ({"grant": NO_GRANTS}, []),
            ({"grant": OTHER_GRANTS, "group_ids": [7], "ingroup_permission": "EDIT"}, [(9, "view")]),
        ],
        ids=["nothing", "legacy-fields", "empty-grant", "grant-wins"],
    )
    def test_the_grants_of_a_new_skill_come_from_its_request(self, service, mocker, fields, expected):
        create = mocker.patch.object(module.skill_db, "create_skill", return_value=dict(EXISTING, skill_id=41))
        mocker.patch.object(module.skill_db, "get_skill_by_name", return_value=None)
        body = {"name": "new", "description": "A skill", "content": "# Content", **fields}

        service.create_skill(body, TENANT, "author")

        create.assert_called_once()
        assert create.call_args.kwargs["grant_items"] == expected

    def test_the_explicit_grant_items_override_the_request(self, service, mocker):
        create = mocker.patch.object(module.skill_db, "create_skill", return_value=dict(EXISTING, skill_id=41))
        mocker.patch.object(module.skill_db, "get_skill_by_name", return_value=None)
        body = {"name": "new", "description": "A skill", "content": "# Content", "grant": NO_GRANTS}

        service.create_skill(body, TENANT, "author", grant_items=[(9, "edit")])

        assert create.call_args.kwargs["grant_items"] == [(9, "edit")]

    def test_a_rejected_grant_leaves_no_local_skill_file(self, service, mocker):
        """A grant the grant service refuses keeps its validation answer and stores no file."""
        message = "Grant groups must be active and belong to the resource tenant"
        create = mocker.patch.object(module.skill_db, "create_skill", side_effect=ValidationError(message))
        mocker.patch.object(module.skill_db, "get_skill_by_name", return_value=None)

        with pytest.raises(ValidationError, match=message):
            service.create_skill(
                {"name": "new", "description": "A skill", "content": "# Content", "grant": grant_of((99, "view"))},
                TENANT,
                "author",
            )

        create.assert_called_once()
        service.skill_manager.save_skill.assert_not_called()

    def test_a_rejected_grant_of_an_update_keeps_its_validation_answer(self, service, mocker):
        """The creator's change of the grants is refused by the grant service, not reported as a failed update."""
        message = "Grant groups must be active and belong to the resource tenant"
        mocker.patch.object(module.skill_db, "get_skill_by_name", return_value=dict(EXISTING))
        update = mocker.patch.object(module.skill_db, "update_skill", side_effect=ValidationError(message))
        sync = mocker.patch.object(service, "_sync_updated_skill_files")

        with pytest.raises(ValidationError, match=message):
            service.update_skill("shared", {"description": "New", "grant": OTHER_GRANTS}, TENANT, "owner")

        update.assert_called_once()
        sync.assert_not_called()


class TestUpdateBoundary:
    # The grants the fixture stores: two editing groups and one viewing group.
    STORED_GRANTS = {"scope": "groups", "items": [
        {"group_id": 9, "action": "view"}, {"group_id": 8, "action": "edit"}, {"group_id": 7, "action": "edit"},
    ]}

    @pytest.fixture
    def persisted(self, service, mocker, grants):
        mocker.patch.object(module.skill_db, "get_skill_by_name", return_value=dict(EXISTING))
        mocker.patch.object(module.skill_db, "get_skill_by_id", return_value=dict(EXISTING))
        mocker.patch.object(module.skill_db, "get_tool_names_by_skill_name", return_value=[])
        for group_id in (7, 8):
            grants.grant(7, GrantAction.EDIT, group_id=group_id, tenant_id=TENANT, user_id="editor")
        grants.grant(7, GrantAction.VIEW, group_id=9, tenant_id=TENANT, user_id="viewer")
        updated = dict(EXISTING, description="New")
        return SimpleNamespace(
            by_name=mocker.patch.object(module.skill_db, "update_skill", return_value=dict(updated)),
            by_id=mocker.patch.object(module.skill_db, "update_skill_by_id", return_value=dict(updated)),
        )

    def test_an_edit_grant_holder_changes_the_content_and_leaves_the_grants_alone(self, service, persisted):
        result = service.update_skill("shared", {"description": "New", "grant": self.STORED_GRANTS}, TENANT, "editor")

        assert result["description"] == "New"
        # The grant fields never reach the row as they come in, and equal grants are not written again.
        persisted.by_name.assert_called_once_with(
            "shared", {"description": "New"}, TENANT, updated_by="editor", grant_items=None
        )

    @pytest.mark.parametrize(
        ("update", "persist", "change"),
        [
            ("update_skill", "by_name", {"description": "New", "grant": NO_GRANTS}),
            ("update_skill", "by_name", {"description": "New", "group_ids": [7], "ingroup_permission": "EDIT"}),
            ("update_skill_by_id", "by_id", {"grant": OTHER_GRANTS}),
            ("update_skill_by_id", "by_id", {"group_ids": [8], "ingroup_permission": "EDIT"}),
        ],
    )
    def test_an_edit_grant_holder_cannot_change_who_may_use_the_skill(
        self, service, persisted, update, persist, change
    ):
        identifier = 7 if update.endswith("by_id") else "shared"

        with pytest.raises(ForbiddenError, match="Not authorized to update skill access"):
            getattr(service, update)(identifier, change, TENANT, "editor")

        getattr(persisted, persist).assert_not_called()
        service.skill_manager.save_skill.assert_not_called()

    def test_a_view_grant_holder_cannot_change_the_content(self, service, persisted):
        with pytest.raises(ForbiddenError, match="Not authorized to update this skill"):
            service.update_skill("shared", {"description": "New"}, TENANT, "viewer")
        with pytest.raises(ForbiddenError, match="Not authorized to update this skill"):
            service.update_skill_by_id(7, {"description": "New"}, TENANT, "viewer")

        persisted.by_name.assert_not_called()
        persisted.by_id.assert_not_called()

    def test_a_view_grant_holder_cannot_replace_the_content_from_a_file(self, service, persisted):
        service._save_skill_upload = Mock()

        with pytest.raises(ForbiddenError, match="Not authorized to update this skill"):
            service.update_skill_from_file("shared", b"---\nname: shared\n---\n# New", "md", TENANT, "viewer")

        service._save_skill_upload.assert_not_called()

    def test_a_user_without_a_grant_is_answered_as_not_found(self, service, persisted):
        with pytest.raises(SkillException, match="Skill not found: shared"):
            service.update_skill("shared", {"description": "New"}, TENANT, "stranger")
        with pytest.raises(SkillException, match="Skill not found: 7"):
            service.update_skill_by_id(7, {"description": "New"}, TENANT, "stranger")

        persisted.by_name.assert_not_called()
        persisted.by_id.assert_not_called()

    def test_an_update_by_id_needs_a_user(self, service, persisted):
        with pytest.raises(SkillException, match="Skill not found: 7"):
            service.update_skill_by_id(7, {"description": "New"}, TENANT)

        persisted.by_id.assert_not_called()

    def test_an_official_skill_is_read_only_for_tenant_members_without_a_grant(self, service, persisted, mocker):
        mocker.patch.object(module.skill_db, "get_skill_by_id", return_value=dict(EXISTING, source="official"))

        with pytest.raises(ForbiddenError, match="Not authorized to update this skill"):
            service.update_skill_by_id(7, {"description": "New"}, TENANT, "member")

    def test_the_creator_changes_the_content_and_the_grants(self, service, persisted):
        service.update_skill("shared", {"grant": OTHER_GRANTS}, TENANT, "owner")
        service.update_skill_by_id(7, {"description": "New", "grant": NO_GRANTS}, TENANT, "owner")

        persisted.by_name.assert_called_once_with(
            "shared", {}, TENANT, updated_by="owner", grant_items=[(9, "view")]
        )
        persisted.by_id.assert_called_once_with(
            7, {"description": "New"}, TENANT, updated_by="owner", grant_items=[]
        )

    def test_a_full_scope_role_of_the_owning_tenant_changes_the_grants(self, service, persisted, mocker):
        mocker.patch.object(policy, "get_user_role_by_tenant", return_value="ADMIN")

        service.update_skill_by_id(7, {"grant": OTHER_GRANTS}, TENANT, "admin")

        persisted.by_id.assert_called_once_with(7, {}, TENANT, updated_by="admin", grant_items=[(9, "view")])

    def test_a_trusted_internal_update_by_name_may_change_the_grants(self, service, persisted):
        service.update_skill("shared", {"description": "New", "grant": OTHER_GRANTS}, TENANT)

        persisted.by_name.assert_called_once_with(
            "shared", {"description": "New"}, TENANT, updated_by=None, grant_items=[(9, "view")]
        )

    def test_a_failed_grant_lookup_fails_the_update(self, service, persisted, grants):
        grants.list_for_resource.side_effect = RuntimeError("grant table unavailable")

        # The request states grants, so the stored ones are read before anything is written.
        with pytest.raises(SkillException, match="grant table unavailable"):
            service.update_skill("shared", {"description": "New", "grant": OTHER_GRANTS}, TENANT, "editor")

        persisted.by_name.assert_not_called()

    def test_replacing_the_content_from_a_file_leaves_the_grants_alone(self, service, persisted):
        service._save_skill_upload = Mock(return_value=dict(EXISTING, content="# New"))

        service.update_skill_from_file("shared", b"---\nname: shared\n---\n# New", "md", TENANT, "editor")

        # No ``grant_items`` is stated, so the pipeline writes no grant.
        service._save_skill_upload.assert_called_once_with(
            b"---\nname: shared\n---\n# New",
            "shared",
            "md",
            tenant_id=TENANT,
            user_id="editor",
            update=True,
            rewrite_name=False,
            bundle_name=None,
            existing_official_config=None,
        )


class TestDeleteSkill:
    @pytest.fixture
    def removal(self, service, mocker, grants):
        grants.grant(7, GrantAction.EDIT, group_id=7, tenant_id=TENANT, user_id="editor")
        grants.grant(7, GrantAction.VIEW, group_id=9, tenant_id=TENANT, user_id="viewer")
        mocker.patch.object(module.skill_db, "get_skill_by_name", return_value=dict(EXISTING))
        mocker.patch.object(module.skill_db, "require_unpinned_skill", return_value=None)
        remove = mocker.patch.object(module.skill_db, "delete_skill", return_value=True)
        # The service imports the tag library inside the delete, so the class attribute is replaced.
        cleanup = mocker.patch(
            "management.services.tag.library.TagManagementService.cleanup_resource_assignments"
        )
        return SimpleNamespace(remove=remove, cleanup=cleanup)

    @pytest.mark.parametrize("caller", ["editor", "viewer", "stranger", None])
    def test_a_grant_does_not_allow_a_delete(self, service, removal, caller):
        with pytest.raises(ForbiddenError, match="Not authorized to delete this skill"):
            service.delete_skill("shared", TENANT, caller)

        removal.remove.assert_not_called()

    @pytest.mark.parametrize("caller", ["owner", "admin"])
    def test_the_creator_and_a_full_scope_role_delete_the_skill(self, service, removal, mocker, caller):
        mocker.patch.object(policy, "get_user_role_by_tenant", return_value="ADMIN" if caller == "admin" else "USER")

        assert service.delete_skill("shared", TENANT, caller) is True

        removal.remove.assert_called_once_with("shared", TENANT, updated_by=caller)
        removal.cleanup.assert_called_once_with(TENANT, "skill", "7", caller)

    def test_an_unknown_skill_is_answered_as_not_deleted(self, service, removal, mocker):
        mocker.patch.object(module.skill_db, "get_skill_by_name", return_value=None)

        assert service.delete_skill("missing", TENANT, "owner") is False

        removal.remove.assert_not_called()
