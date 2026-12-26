# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Skill access, grant writing and grant form options on the unified grant table."""

from unittest.mock import MagicMock

import pytest

import permission.authorization.rbac as rbac
from contracts.constants.constants import (
    CAN_EDIT_ALL_USER_ROLES,
    PERMISSION_EDIT,
    PERMISSION_PRIVATE,
    PERMISSION_READ,
)
from contracts.errors.exceptions import ValidationError
from contracts.access.resource_grant import ResourceGrantRequest
from contracts.agent.skill import SkillCreateRequest, SkillUpdateRequest
from infrastructure import skill_access as access
from permission.authorization import grant_storage
from permission.authorization.grants import GrantAction, GrantScope, ResourceType, get_grant_config
from test.common.skill_grants import SkillGrants

TENANT = "a"
SKILL = {"skill_id": 7, "tenant_id": TENANT, "created_by": "author", "source": "custom"}


def skill(number, **overrides):
    return {**SKILL, "skill_id": number, "created_by": "other", **overrides}


def official(number, **overrides):
    return skill(number, source="official", **overrides)


@pytest.fixture(autouse=True)
def grants(mocker, monkeypatch):
    """Serve full scope from an in-memory catalog and grants from memory; the real lookups run."""
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset())
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    return SkillGrants(mocker, full_scope_roles=None)


def resolve(subject, user_id, role="USER", **kwargs):
    return access.resolve_skill_grant(subject, user_id=user_id, user_role=role, **kwargs)


class TestSkillGrantOptions:
    def test_the_form_offers_selected_groups_with_view_and_edit(self):
        config = get_grant_config(ResourceType.SKILL)

        assert [scope.code for scope in config.scopes] == [GrantScope.GROUPS, GrantScope.ALL]
        assert [action.code for action in config.actions] == [GrantAction.VIEW, GrantAction.EDIT]
        assert (config.default_scope, config.default_action) == (GrantScope.GROUPS, GrantAction.VIEW)

    @pytest.mark.parametrize("scope", [GrantScope.ALL])
    def test_tenant_grant_cannot_include_groups(self, scope):
        with pytest.raises(ValidationError, match="cannot contain group entries"):
            grant_storage.replace(
                None, tenant_id=TENANT, resource_type=ResourceType.SKILL, resource_id="7",
                actor_id="author", scope=scope, items=[(7, "edit")],
            )


class TestResolveSkillGrant:
    def test_the_creator_edits_without_a_grant_row(self, grants):
        assert resolve(SKILL, "author") == GrantAction.EDIT
        grants.list_for_resource.assert_not_called()
        grants.groups_of_user.assert_not_called()

    @pytest.mark.parametrize("role", sorted(CAN_EDIT_ALL_USER_ROLES))
    def test_roles_that_edit_all_resources_edit_every_skill(self, grants, role):
        assert resolve(SKILL, "reader", role) == GrantAction.EDIT
        # Full scope is decided without reading grants or group memberships.
        grants.open_session.assert_not_called()

    def test_the_skill_full_scope_permission_point_grants_edit(self, grants, monkeypatch):
        monkeypatch.setattr(
            rbac, "_points_for",
            lambda roles, tenant_id=None: {"skill:full_scope"} if "USER" in roles else set(),
        )

        assert resolve(SKILL, "reader", "USER") == GrantAction.EDIT
        grants.open_session.assert_not_called()

    def test_a_full_scope_point_of_another_resource_type_does_not_apply(self, grants, monkeypatch):
        monkeypatch.setattr(
            rbac, "_points_for",
            lambda roles, tenant_id=None: {"kb:full_scope", "mcp:full_scope"} if "USER" in roles else set(),
        )

        assert resolve(SKILL, "reader", "USER") is None

    @pytest.mark.parametrize("grant", [GrantAction.VIEW, GrantAction.EDIT])
    def test_a_group_grant_reaches_its_members(self, grants, grant):
        grants.grant(7, grant)

        assert resolve(SKILL, "reader") == grant

    @pytest.mark.parametrize(
        "first,second,expected",
        [
            (GrantAction.VIEW, GrantAction.EDIT, GrantAction.EDIT),
            (GrantAction.EDIT, GrantAction.VIEW, GrantAction.EDIT),
            (GrantAction.VIEW, GrantAction.VIEW, GrantAction.VIEW),
        ],
    )
    def test_the_best_grant_of_the_members_groups_wins(self, grants, first, second, expected):
        grants.grant(7, first, group_id=7)
        grants.grant(7, second, group_id=8)

        assert resolve(SKILL, "reader") == expected

    def test_a_grant_to_another_group_gives_no_access(self, grants):
        grants.grant(7, GrantAction.EDIT, group_id=7)

        assert resolve(SKILL, "stranger") is None
        assert grants.groups_of_user.call_args.kwargs == {"tenant_id": TENANT, "user_id": "stranger"}

    def test_an_empty_grant_list_gives_no_access(self, grants):
        grants.rows[(TENANT, "7")] = []

        assert resolve(SKILL, "reader") is None
        grants.groups_of_user.assert_not_called()

    @pytest.mark.parametrize("columns", [{"group_ids": None}, {"group_ids": "7", "ingroup_permission": PERMISSION_EDIT}])
    def test_legacy_group_columns_grant_nothing(self, grants, columns):
        """A skill that used to be shared with a group is not visible without a grant row."""
        grants.join("reader", 7)

        assert resolve({**SKILL, **columns}, "reader") is None

    @pytest.mark.parametrize("grant", [GrantAction.VIEW, GrantAction.EDIT])
    def test_a_tenant_wide_grant_reaches_every_user_of_the_tenant(self, grants, grant):
        grants.share_with_tenant(7, grant)

        assert resolve(SKILL, "stranger") == grant
        # Nobody's memberships are needed to answer a tenant-wide grant.
        grants.groups_of_user.assert_not_called()

    def test_grants_are_read_for_the_skill_and_its_own_tenant(self, grants):
        grants.grant(7, GrantAction.EDIT)

        assert resolve(SKILL, "reader") == GrantAction.EDIT
        assert grants.list_for_resource.call_args.kwargs == {
            "tenant_id": TENANT, "resource_type": ResourceType.SKILL, "resource_id": "7",
        }

    def test_a_grant_kept_in_another_tenant_does_not_apply(self, grants):
        grants.grant(7, GrantAction.EDIT, tenant_id="b")

        assert resolve(SKILL, "reader") is None
        assert grants.list_for_resource.call_args.kwargs["tenant_id"] == TENANT

    def test_a_global_skill_is_never_resolved_against_a_tenants_grants(self, grants):
        grants.grant(5, GrantAction.EDIT)

        assert resolve(skill(5, tenant_id=None), "reader") is None
        assert grants.list_for_resource.call_args.kwargs["tenant_id"] == ""

    def test_a_supplied_session_is_used_and_no_session_is_opened(self, grants):
        grants.grant(7)
        session = object()

        assert resolve(SKILL, "reader", session=session) == GrantAction.VIEW
        grants.open_session.assert_called_once_with(session)
        assert grants.list_for_resource.call_args.args == (session,)
        assert grants.groups_of_user.call_args.args == (session,)

    def test_a_session_is_opened_when_none_is_supplied(self, grants):
        resolve(SKILL, "reader")

        grants.open_session.assert_called_once_with(None)

    def test_a_failed_grant_lookup_is_not_turned_into_an_answer(self, grants):
        grants.list_for_resource.side_effect = RuntimeError("grant table unavailable")

        with pytest.raises(RuntimeError, match="grant table unavailable"):
            resolve(SKILL, "reader")


class TestOfficialSkills:
    """The one rule without a grant row: an official skill stays readable for the tenant."""

    def test_an_official_skill_without_a_grant_is_readable(self, grants):
        assert resolve(official(9), "reader") == GrantAction.VIEW

    def test_an_official_skill_of_the_platform_bundle_is_readable_by_every_member(self, grants):
        assert resolve(official(9, tenant_id=None), "reader") == GrantAction.VIEW

    @pytest.mark.parametrize("grant", [GrantAction.VIEW, GrantAction.EDIT])
    def test_a_grant_on_an_official_skill_is_returned_as_granted(self, grants, grant):
        grants.grant(9, grant)

        assert resolve(official(9), "reader") == grant

    def test_the_creator_of_an_official_skill_edits_it(self, grants):
        assert resolve(official(9, created_by="reader"), "reader") == GrantAction.EDIT
        grants.list_for_resource.assert_not_called()

    def test_a_custom_skill_without_a_grant_is_not_visible(self, grants):
        assert resolve(skill(9), "reader") is None

    def test_two_missing_ids_never_match_the_creator_rule(self, grants):
        """A row without a creator and a caller without an id must not be treated as a match."""
        anonymous = official(9, created_by=None)

        assert access.resolve_skill_grant(anonymous, user_id="", user_role="USER") == GrantAction.VIEW
        assert access.resolve_skill_grant(skill(9, created_by=None), user_id="", user_role="USER") is None


class TestResolveSkillGrants:
    def resolve_all(self, rows, user_id="reader", role="USER"):
        return access.resolve_skill_grants(rows, user_id=user_id, user_role=role)

    def test_the_map_holds_the_access_of_every_visible_skill(self, grants):
        grants.grant(8, GrantAction.VIEW)
        grants.grant(9, GrantAction.EDIT)
        grants.share_with_tenant(10, GrantAction.VIEW)
        rows = [skill(7, created_by="reader"), skill(8), skill(9), skill(10), skill(11)]

        assert self.resolve_all(rows) == {7: GrantAction.EDIT, 8: GrantAction.VIEW, 9: GrantAction.EDIT, 10: GrantAction.VIEW}

    def test_a_skill_without_a_grant_is_left_out_of_the_map(self, grants):
        grants.grant(8)

        assert self.resolve_all([skill(7), skill(8)]) == {8: GrantAction.VIEW}

    def test_full_scope_answers_every_skill_without_reading_grants(self, grants):
        rows = [skill(7), skill(8)]

        assert self.resolve_all(rows, role="ADMIN") == {7: GrantAction.EDIT, 8: GrantAction.EDIT}
        grants.list_for_resources.assert_not_called()
        grants.open_session.assert_not_called()

    def test_the_creators_own_skills_are_answered_without_a_grant_read(self, grants):
        grants.grant(8)

        assert self.resolve_all([skill(7, created_by="reader"), skill(8)]) == {7: GrantAction.EDIT, 8: GrantAction.VIEW}
        assert grants.list_for_resources.call_args.kwargs["resource_ids"] == ["8"]

    def test_grants_are_read_once_and_memberships_only_where_group_grants_exist(self, grants):
        grants.grant(9)
        grants.share_with_tenant(10)
        rows = [skill(7), skill(9), skill(10)]

        assert self.resolve_all(rows) == {9: GrantAction.VIEW, 10: GrantAction.EDIT}

        reads = grants.list_for_resources.call_args_list
        assert [(read.kwargs["tenant_id"], read.kwargs["resource_ids"]) for read in reads] == [(TENANT, ["7", "9", "10"])]
        assert all(read.kwargs["resource_type"] == ResourceType.SKILL for read in reads)
        assert grants.groups_of_user.call_count == 1
        assert grants.groups_of_user.call_args.kwargs == {"tenant_id": TENANT, "user_id": "reader"}

    def test_memberships_are_not_read_when_every_grant_is_tenant_wide(self, grants):
        grants.share_with_tenant(7)
        grants.share_with_tenant(8)

        self.resolve_all([skill(7), skill(8)])

        grants.groups_of_user.assert_not_called()

    def test_memberships_are_not_read_when_no_skill_holds_a_grant(self, grants):
        self.resolve_all([skill(7), skill(8)])

        grants.groups_of_user.assert_not_called()

    def test_skills_are_resolved_against_the_grant_table_of_their_own_tenant(self, grants):
        grants.grant(7, GrantAction.EDIT, tenant_id="b")
        grants.grant(8, GrantAction.VIEW, tenant_id="a")
        grants.join("reader", 7, tenant_id="b")

        rows = [skill(7, tenant_id="b"), skill(8, tenant_id="a")]

        assert self.resolve_all(rows) == {7: GrantAction.EDIT, 8: GrantAction.VIEW}
        reads = grants.list_for_resources.call_args_list
        assert [(read.kwargs["tenant_id"], read.kwargs["resource_ids"]) for read in reads] == [("b", ["7"]), ("a", ["8"])]
        memberships = [call.kwargs["tenant_id"] for call in grants.groups_of_user.call_args_list]
        assert memberships == ["b", "a"]

    def test_a_global_skill_gets_no_grant_from_the_tenants_table(self, grants):
        grants.grant(7, GrantAction.EDIT)

        assert self.resolve_all([skill(7, tenant_id=None), official(8, tenant_id=None)]) == {8: GrantAction.VIEW}
        reads = grants.list_for_resources.call_args_list
        assert [(read.kwargs["tenant_id"], read.kwargs["resource_ids"]) for read in reads] == [("", ["7", "8"])]

    def test_official_skills_without_a_grant_are_readable_in_a_batch(self, grants):
        assert self.resolve_all([official(7), official(8), skill(9)]) == {7: GrantAction.VIEW, 8: GrantAction.VIEW}

    def test_legacy_group_columns_do_not_make_a_skill_visible(self, grants):
        grants.join("reader", 7)

        assert self.resolve_all([skill(7, group_ids="7", ingroup_permission=PERMISSION_EDIT)]) == {}

    def test_empty_input_opens_no_session(self, grants):
        assert self.resolve_all([]) == {}
        grants.open_session.assert_not_called()

    def test_only_the_creators_own_skills_opens_no_session(self, grants):
        assert self.resolve_all([skill(7, created_by="reader")]) == {7: GrantAction.EDIT}
        grants.open_session.assert_not_called()

    def test_a_supplied_session_is_used(self, grants):
        grants.grant(7)
        session = object()

        access.resolve_skill_grants([skill(7)], user_id="reader", user_role="USER", session=session)

        grants.open_session.assert_called_once_with(session)
        assert grants.list_for_resources.call_args.args == (session,)

    def test_a_failed_grant_lookup_is_not_turned_into_an_empty_map(self, grants):
        grants.list_for_resources.side_effect = RuntimeError("grant table unavailable")

        with pytest.raises(RuntimeError, match="grant table unavailable"):
            self.resolve_all([skill(7)])


@pytest.mark.parametrize(
    "grant,expected",
    [(GrantAction.EDIT, PERMISSION_EDIT), (GrantAction.VIEW, PERMISSION_READ), (GrantAction.USE, PERMISSION_READ), (None, None)],
)
def test_skill_permission_from_grant(grant, expected):
    assert access.skill_permission_from_grant(grant) == expected


class TestSkillListPermission:
    def test_the_creator_is_answered_as_editor(self, grants):
        assert access.resolve_skill_list_permission("USER", SKILL, "author") == PERMISSION_EDIT

    def test_a_member_of_a_granted_group_is_answered_as_reader(self, grants):
        grants.grant(7)

        assert access.resolve_skill_list_permission("USER", SKILL, "reader") == PERMISSION_READ

    def test_a_skill_without_a_grant_is_answered_as_not_visible(self, grants):
        assert access.resolve_skill_list_permission("USER", SKILL, "reader") is None


class TestSkillGrantItems:
    @pytest.mark.parametrize(
        "source",
        [
            {},
            {"name": "s", "group_ids": None, "ingroup_permission": None},
            SkillCreateRequest(name="s", description="d", content="c"),
            SkillUpdateRequest(description="d", group_ids=None, ingroup_permission=None),
        ],
    )
    def test_a_request_without_grant_information_leaves_grants_untouched(self, source):
        assert access.skill_grant_items(source) is None

    def test_the_grant_field_wins_over_the_legacy_fields(self):
        source = {"grant": {"scope": "groups", "items": [{"group_id": 8, "action": "view"}]}, "group_ids": [7], "ingroup_permission": "EDIT"}

        assert access.skill_grant_items(source) == [(8, "view")]

    def test_an_empty_grant_removes_every_group_grant(self):
        assert access.skill_grant_items({"grant": {"scope": "groups", "items": []}}) == []

    @pytest.mark.parametrize(
        "items",
        [[{"group_id": 7, "action": "edit"}, {"group_id": 8, "action": "view"}], []],
    )
    def test_one_grant_request_is_converted_without_a_request_around_it(self, items):
        """A multipart route parses its ``grant`` field alone and converts the parsed request."""
        request = ResourceGrantRequest(scope="groups", items=items)

        assert access.grant_request_items(request) == [(item["group_id"], item["action"]) for item in items]
        assert access.grant_request_items(request) == access.skill_grant_items({"grant": request})

    @pytest.mark.parametrize(
        "permission,action",
        [("EDIT", "edit"), ("READ_ONLY", "view"), ("", "view"), (None, "view"), ("PRIVATE", None)],
    )
    def test_legacy_fields_are_converted(self, permission, action):
        items = access.skill_grant_items({"group_ids": [7, 8], "ingroup_permission": permission})

        assert items == ([(7, action), (8, action)] if action else [])

    def test_a_legacy_update_with_one_field_is_completed_from_the_record(self):
        record = {"group_ids": "7,8", "ingroup_permission": "READ_ONLY"}

        assert access.skill_grant_items({"group_ids": [9]}, existing=record) == [(9, "view")]
        assert access.skill_grant_items({"ingroup_permission": "EDIT"}, existing=record) == [(7, "edit"), (8, "edit")]

    def test_a_legacy_update_without_a_stored_permission_shares_for_viewing(self):
        assert access.skill_grant_items({"group_ids": "7"}, existing={"group_ids": None}) == [(7, "view")]

    def test_legacy_group_ids_keep_their_order_and_drop_duplicates_and_non_numbers(self):
        source = {"group_ids": "7, 8 ,abc,7", "ingroup_permission": "READ_ONLY"}

        assert access.skill_grant_items(source) == [(7, "view"), (8, "view")]

    def test_a_request_model_and_a_mapping_give_the_same_items(self):
        grant = {"scope": "groups", "items": [{"group_id": 7, "action": "edit"}]}
        from_model = access.skill_grant_items(SkillUpdateRequest(description="d", grant=grant))

        assert from_model == [(7, "edit")]
        assert from_model == access.skill_grant_items({"grant": grant})

    def test_a_mapping_without_a_grant_key_is_not_a_grant_request(self):
        assert access.skill_request_carries_grant({}) is False
        assert access.skill_request_carries_grant({"grant": None}) is False
        assert access.skill_request_carries_grant(SkillUpdateRequest()) is False
        assert access.skill_request_carries_grant({"grant": {"scope": "groups", "items": []}}) is True


@pytest.mark.parametrize(
    "items,expected",
    [
        ([], ("", PERMISSION_PRIVATE)),
        ([(7, "edit"), (8, "edit")], ("7,8", PERMISSION_EDIT)),
        ([(7, "edit"), (8, "view")], ("7,8", PERMISSION_READ)),
        ([(7, "view")], ("7", PERMISSION_READ)),
        ([(7, "use")], ("", PERMISSION_PRIVATE)),
        ([(7, "use"), (8, GrantAction.EDIT)], ("8", PERMISSION_EDIT)),
    ],
)
def test_skill_grant_summary(items, expected):
    assert access.skill_grant_summary(items) == expected


class TestSkillGrantComparison:
    @pytest.mark.parametrize(
        "first,second",
        [
            ([(7, "edit")], [(7, GrantAction.EDIT)]),
            ([(7, "edit"), (8, "view")], [(8, "view"), (7, "edit")]),
            ([], []),
            (None, []),
        ],
    )
    def test_order_and_id_type_do_not_matter(self, first, second):
        assert access.same_skill_grant_items(first, second) is True

    @pytest.mark.parametrize(
        "first,second",
        [
            ([(7, "edit")], [(7, "view")]),
            ([(7, "edit")], [(7, "edit"), (8, "view")]),
            ([(7, "edit")], []),
        ],
    )
    def test_a_different_action_or_group_set_is_a_change(self, first, second):
        assert access.same_skill_grant_items(first, second) is False

    @pytest.mark.parametrize(
        "record,expected",
        [
            ({"group_ids": "7,8", "ingroup_permission": "READ_ONLY"}, ("7,8", "READ_ONLY")),
            ({"group_ids": [7, 8], "ingroup_permission": "EDIT"}, ("7,8", "EDIT")),
            ({"group_ids": None, "ingroup_permission": None}, ("", "")),
            ({}, ("", "")),
        ],
    )
    def test_the_summary_columns_of_a_row_are_read_in_the_summary_shape(self, record, expected):
        assert access.legacy_skill_grant_summary(record) == expected


class TestSkillGrantWriters:
    SESSION = object()

    def test_group_grants_are_replaced_in_the_callers_transaction(self, mocker):
        replace = mocker.patch.object(access.grant_storage, "replace")

        summary = access.replace_skill_grant(
            self.SESSION, skill_id=7, tenant_id=TENANT, actor_id="author", items=[(7, "edit"), (8, "view")],
        )

        assert summary == ("7,8", PERMISSION_READ)
        replace.assert_called_once_with(
            self.SESSION, tenant_id=TENANT, resource_type=ResourceType.SKILL, resource_id="7", actor_id="author",
            scope=GrantScope.GROUPS, items=[(7, "edit"), (8, "view")],
        )

    def test_an_empty_replacement_clears_the_summary_columns(self, mocker):
        replace = mocker.patch.object(access.grant_storage, "replace")

        assert access.replace_skill_grant(self.SESSION, skill_id=7, tenant_id=TENANT, actor_id="author", items=[]) == (
            "", PERMISSION_PRIVATE,
        )
        replace.assert_called_once_with(
            self.SESSION, tenant_id=TENANT, resource_type=ResourceType.SKILL, resource_id="7", actor_id="author",
            scope=GrantScope.GROUPS, items=[],
        )

    def test_an_invalid_grant_is_passed_on_to_the_caller(self, mocker):
        mocker.patch.object(
            access.grant_storage, "replace",
            side_effect=ValidationError("Grant groups must be active and belong to the resource tenant"),
        )

        with pytest.raises(ValidationError, match="belong to the resource tenant"):
            access.replace_skill_grant(self.SESSION, skill_id=7, tenant_id=TENANT, actor_id="author", items=[(99, "edit")])

    def test_the_stored_group_grants_are_read_as_pairs(self, mocker):
        rows = [
            MagicMock(scope=GrantScope.GROUPS, group_id=8, action=GrantAction.VIEW),
            MagicMock(scope=GrantScope.GROUPS, group_id=7, action=GrantAction.EDIT),
        ]
        read = mocker.patch.object(access.grant_storage, "list_for_resource", return_value=rows)

        items = access.read_skill_grant_items(self.SESSION, tenant_id=TENANT, skill_id=7)

        assert items == [(8, GrantAction.VIEW), (7, GrantAction.EDIT)]
        read.assert_called_once_with(
            self.SESSION, tenant_id=TENANT, resource_type=ResourceType.SKILL, resource_id="7",
        )

    def test_loading_the_pairs_opens_a_session_for_the_read(self, mocker):
        session = object()
        read = mocker.patch.object(access, "read_skill_grant_items", return_value=[(7, GrantAction.VIEW)])
        context = MagicMock()
        context.__enter__.return_value = session
        mocker.patch.object(access, "get_db_session", return_value=context)

        assert access.load_skill_grant_items(tenant_id=TENANT, skill_id=7) == [(7, GrantAction.VIEW)]
        read.assert_called_once_with(session, tenant_id=TENANT, skill_id=7)


def test_skill_tenant_view_survives_request_conversion(mocker):
    items = access.skill_grant_items({"grant": {"scope": "all", "items": []}})
    replace = mocker.patch.object(access.grant_storage, "replace")
    summary = access.replace_skill_grant(None, skill_id=7, tenant_id=TENANT, actor_id="author", items=items)
    assert summary == ("", "READ_ONLY")
    assert replace.call_args.kwargs["scope"] == GrantScope.ALL
    assert replace.call_args.kwargs["items"] == []
