# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Agent access, grant writing and the run check on the unified grant table."""

import pytest

import permission.authorization.rbac as rbac
from contracts.agent.requests import AgentInfoRequest
from contracts.constants.constants import (
    ASSET_OWNER_ROLE,
    ASSET_OWNER_TENANT_ID,
    CAN_EDIT_ALL_USER_ROLES,
    PERMISSION_EDIT,
    PERMISSION_PRIVATE,
    PERMISSION_READ,
)
from contracts.errors.exceptions import AgentNotFoundError, ForbiddenError, WorkbenchError
from permission.authorization import agent_debug as access
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope, ResourceType
from test.common.agent_grants import AgentGrants

TENANT = "a"
AGENT = {"agent_id": 7, "tenant_id": TENANT, "created_by": "author"}
ASSET_AGENT = {**AGENT, "tenant_id": ASSET_OWNER_TENANT_ID}
BUILTIN_AGENT = {**ASSET_AGENT, "agent_origin": "SYSTEM"}


def agent(number, **overrides):
    return {**AGENT, "agent_id": number, "created_by": "other", **overrides}


@pytest.fixture(autouse=True)
def grants(mocker, monkeypatch):
    """Serve full scope from an in-memory catalog and grants from memory; the real lookups run."""
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset())
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    return AgentGrants(mocker, full_scope_roles=None)


def resolve(subject, user_id, role="USER", **kwargs):
    return access.resolve_agent_grant(subject, user_id=user_id, user_role=role, **kwargs)


class TestResolveAgentGrant:
    def test_the_creator_edits_without_a_grant_row(self, grants):
        assert resolve(AGENT, "author") == GrantAction.EDIT
        grants.list_for_resource.assert_not_called()
        grants.groups_of_user.assert_not_called()

    @pytest.mark.parametrize("role", sorted(CAN_EDIT_ALL_USER_ROLES))
    def test_roles_that_edit_all_resources_edit_every_agent(self, grants, role):
        assert resolve(AGENT, "reader", role) == GrantAction.EDIT
        # Full scope is decided without reading grants or group memberships.
        grants.open_session.assert_not_called()

    def test_the_agent_full_scope_permission_point_grants_edit(self, grants, monkeypatch):
        monkeypatch.setattr(
            rbac, "_points_for",
            lambda roles, tenant_id=None: {"agent:full_scope"} if "R1" in roles and tenant_id == TENANT else set(),
        )
        assert resolve(AGENT, "reader", "R1") is None
        grants.grant(AGENT["agent_id"], user_id="other")
        assert resolve(AGENT, "reader", "R1") == GrantAction.EDIT

    def test_a_full_scope_point_of_another_resource_type_does_not_apply(self, grants, monkeypatch):
        monkeypatch.setattr(
            rbac, "_points_for",
            lambda roles, tenant_id=None: {"kb:full_scope", "mcp:full_scope", "aidp_kb:full_scope"} if "USER" in roles else set(),
        )

        assert resolve(AGENT, "reader", "USER") is None

    @pytest.mark.parametrize("grant", [GrantAction.VIEW, GrantAction.EDIT])
    def test_a_group_grant_reaches_its_members(self, grants, grant):
        grants.grant(7, grant)

        assert resolve(AGENT, "reader") == grant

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

        assert resolve(AGENT, "reader") == expected

    def test_a_grant_to_another_group_gives_no_access(self, grants):
        grants.grant(7, GrantAction.EDIT, group_id=7)

        assert resolve(AGENT, "stranger") is None
        assert grants.groups_of_user.call_args.kwargs == {"tenant_id": TENANT, "user_id": "stranger"}

    def test_an_empty_grant_list_gives_no_access(self, grants):
        grants.rows[(TENANT, "7")] = []

        assert resolve(AGENT, "reader") is None
        # Without a grant row there is nothing to match a membership against.
        grants.groups_of_user.assert_not_called()

    def test_legacy_group_columns_grant_nothing(self, grants):
        grants.join("reader", 7)
        legacy = {**AGENT, "group_ids": "7", "ingroup_permission": PERMISSION_EDIT}

        assert resolve(legacy, "reader") is None

    def test_grants_are_read_in_the_tenant_of_the_agent(self, grants):
        grants.grant(7, GrantAction.EDIT)

        assert resolve({**AGENT, "tenant_id": "b"}, "reader") is None
        assert grants.list_for_resource.call_args.kwargs == {
            "tenant_id": "b", "resource_type": ResourceType.AGENT, "resource_id": "7",
        }

    @pytest.mark.parametrize("builtin", [{"agent_origin": "SYSTEM"}, {"system_key": "workbench_main"}])
    @pytest.mark.parametrize("role", ["USER", "ADMIN"])
    def test_builtin_agents_are_read_only_without_reading_grants(self, grants, builtin, role):
        assert resolve({**ASSET_AGENT, **builtin}, "reader", role) == GrantAction.VIEW
        grants.open_session.assert_not_called()

    @pytest.mark.parametrize("role", ["ADMIN", "USER"])
    def test_asset_tenant_agents_stay_read_only_for_every_role_but_the_asset_owner(self, grants, role):
        grants.grant(7, GrantAction.EDIT, tenant_id=ASSET_OWNER_TENANT_ID)

        # ADMIN holds full scope and USER holds an editing grant; both are capped.
        assert resolve(ASSET_AGENT, "reader", role) == GrantAction.VIEW

    def test_the_asset_owner_edits_asset_tenant_agents(self, grants):
        assert resolve(ASSET_AGENT, "reader", ASSET_OWNER_ROLE) == GrantAction.EDIT

    def test_a_creator_without_the_asset_owner_role_only_reads_an_asset_tenant_agent(self, grants):
        assert resolve(ASSET_AGENT, "author", "USER") == GrantAction.VIEW

    def test_a_supplied_session_is_used_and_no_session_is_opened(self, grants):
        grants.grant(7)
        session = object()

        assert resolve(AGENT, "reader", session=session) == GrantAction.VIEW
        grants.open_session.assert_called_once_with(session)
        assert grants.list_for_resource.call_args.args == (session,)
        assert grants.groups_of_user.call_args.args == (session,)

    def test_a_session_is_opened_when_none_is_supplied(self, grants):
        resolve(AGENT, "reader")

        grants.open_session.assert_called_once_with(None)

    def test_a_failed_grant_lookup_is_not_turned_into_an_answer(self, grants):
        grants.list_for_resource.side_effect = RuntimeError("grant table unavailable")

        with pytest.raises(RuntimeError, match="grant table unavailable"):
            resolve(AGENT, "reader")


class TestResolveAgentGrants:
    def test_the_map_holds_the_access_of_every_agent(self, grants):
        grants.grant(8, GrantAction.VIEW)
        grants.grant(9, GrantAction.EDIT)
        agents = [
            {**AGENT, "created_by": "reader"}, agent(8), agent(9), agent(10), BUILTIN_AGENT | {"agent_id": 11},
        ]

        result = access.resolve_agent_grants(agents, user_id="reader", user_role="USER")

        assert result == {
            7: GrantAction.EDIT, 8: GrantAction.VIEW, 9: GrantAction.EDIT, 10: None, 11: GrantAction.VIEW,
        }

    def test_full_scope_answers_every_agent_without_reading_grants(self, grants):
        result = access.resolve_agent_grants([agent(7), agent(8)], user_id="reader", user_role="ADMIN")

        assert result == {7: GrantAction.EDIT, 8: GrantAction.EDIT}
        grants.list_for_resources.assert_not_called()
        grants.open_session.assert_not_called()

    def test_grants_are_read_once_per_tenant_and_memberships_only_where_grants_exist(self, grants):
        grants.grant(9)
        rows = [agent(7), agent(8, tenant_id="b"), agent(9)]

        result = access.resolve_agent_grants(rows, user_id="reader", user_role="USER")

        assert result == {7: None, 8: None, 9: GrantAction.VIEW}
        assert [
            (read.kwargs["tenant_id"], read.kwargs["resource_ids"]) for read in grants.list_for_resources.call_args_list
        ] == [(TENANT, ["7", "9"]), ("b", ["8"])]
        assert all(read.kwargs["resource_type"] == ResourceType.AGENT for read in grants.list_for_resources.call_args_list)
        # Tenant "b" has no grant rows, so no membership is read for it.
        assert grants.groups_of_user.call_count == 1
        assert grants.groups_of_user.call_args.kwargs == {"tenant_id": TENANT, "user_id": "reader"}

    def test_memberships_are_read_once_for_a_tenant(self, grants):
        grants.grant(7)
        grants.grant(8)

        access.resolve_agent_grants([agent(7), agent(8)], user_id="reader", user_role="USER")

        grants.groups_of_user.assert_called_once()

    def test_builtin_agents_are_not_part_of_the_grant_query(self, grants):
        grants.grant(7)

        result = access.resolve_agent_grants([agent(7), {**BUILTIN_AGENT, "agent_id": 11}], user_id="reader", user_role="USER")

        assert result == {7: GrantAction.VIEW, 11: GrantAction.VIEW}
        assert grants.list_for_resources.call_args.kwargs["resource_ids"] == ["7"]

    def test_asset_tenant_agents_are_capped_in_lists(self, grants):
        grants.grant(7, GrantAction.EDIT, tenant_id=ASSET_OWNER_TENANT_ID)

        result = access.resolve_agent_grants([{**agent(7), "tenant_id": ASSET_OWNER_TENANT_ID}], user_id="reader", user_role="USER")

        assert result == {7: GrantAction.VIEW}

    def test_empty_input_opens_no_session(self, grants):
        assert access.resolve_agent_grants([], user_id="reader", user_role="USER") == {}
        grants.open_session.assert_not_called()

    def test_a_failed_grant_lookup_is_not_turned_into_an_empty_list(self, grants):
        grants.list_for_resources.side_effect = RuntimeError("grant table unavailable")

        with pytest.raises(RuntimeError, match="grant table unavailable"):
            access.resolve_agent_grants([agent(7)], user_id="reader", user_role="USER")


@pytest.mark.parametrize(
    "grant,expected", [(GrantAction.EDIT, PERMISSION_EDIT), (GrantAction.VIEW, PERMISSION_READ), (None, None)]
)
def test_agent_permission_from_grant(grant, expected):
    assert access.agent_permission_from_grant(grant) == expected


class TestResolveAgentListPermission:
    """The rule the Agent module keeps: the asset tenant answers before any grant is read."""

    @pytest.mark.parametrize("role", ["USER", "DEV", "ADMIN", "SU"])
    def test_an_asset_tenant_agent_is_read_only_for_every_role_but_the_asset_owner(self, grants, role):
        permission = access.resolve_agent_list_permission(role, ASSET_AGENT, "reader")

        assert permission == PERMISSION_READ
        # The kept rule answers without reading a grant or a membership.
        grants.open_session.assert_not_called()

    def test_the_asset_owner_edits_an_asset_tenant_agent_without_a_grant(self, grants):
        permission = access.resolve_agent_list_permission(ASSET_OWNER_ROLE, ASSET_AGENT, "reader")

        assert permission == PERMISSION_EDIT

    def test_every_other_agent_follows_the_grant(self, grants):
        grants.grant(7, GrantAction.EDIT)

        assert access.resolve_agent_list_permission("USER", agent(7), "reader") == PERMISSION_EDIT
        assert access.resolve_agent_list_permission("USER", agent(8), "reader") is None

    def test_lists_still_leave_out_an_asset_tenant_agent_without_a_grant(self, grants):
        """Lists follow the grant table alone, as they did before the grant table existed."""
        result = access.resolve_agent_grants(
            [{**agent(7), "tenant_id": ASSET_OWNER_TENANT_ID}], user_id="reader", user_role="USER",
        )

        assert result == {7: None}


class TestRequireAgentRunnable:
    @pytest.mark.parametrize("grant", [GrantAction.VIEW, GrantAction.EDIT])
    def test_any_grant_allows_the_run(self, grants, grant):
        grants.grant(7, grant)

        assert access.require_agent_runnable(AGENT, user_id="reader", user_role="USER") is None

    def test_the_creator_runs_without_a_grant(self, grants):
        access.require_agent_runnable(AGENT, user_id="author", user_role="USER")

        grants.list_for_resource.assert_not_called()

    def test_a_builtin_agent_can_be_run(self, grants):
        access.require_agent_runnable(BUILTIN_AGENT, user_id="reader", user_role="USER")

    def test_no_grant_denies_the_run(self, grants):
        with pytest.raises(WorkbenchError) as error:
            access.require_agent_runnable(AGENT, user_id="reader", user_role="USER")

        assert error.value.code == "AGENT_NOT_RUNNABLE"
        assert error.value.status_code == 403

    def test_a_grant_on_another_agent_does_not_allow_the_run(self, grants):
        grants.grant(8)

        with pytest.raises(WorkbenchError, match="AGENT_NOT_RUNNABLE"):
            access.require_agent_runnable(AGENT, user_id="reader", user_role="USER")


class TestAgentGrantItems:
    @pytest.mark.parametrize("source", [{}, {"display_name": "Agent"}, AgentInfoRequest(display_name="Agent")])
    def test_a_request_without_grant_information_leaves_grants_untouched(self, source):
        assert access.agent_grant_items(source) is None

    def test_the_grant_field_wins_over_the_legacy_fields(self):
        source = {
            "grant": {"scope": "groups", "items": [{"group_id": 8, "action": "view"}]},
            "group_ids": [7], "ingroup_permission": "EDIT",
        }

        assert access.agent_grant_items(source) == [(8, "view")]

    def test_an_empty_grant_removes_every_group_grant(self):
        assert access.agent_grant_items({"grant": {"scope": "groups", "items": []}}) == []

    @pytest.mark.parametrize(
        "permission,action",
        [("EDIT", "edit"), ("READ_ONLY", "view"), ("", "view"), ("PRIVATE", None)],
    )
    def test_legacy_fields_are_converted(self, permission, action):
        source = {"group_ids": [7, 8], "ingroup_permission": permission}

        items = access.agent_grant_items(source)

        assert items == ([(7, action), (8, action)] if action else [])

    def test_a_legacy_update_with_one_field_is_completed_from_the_agent_row(self):
        row = {"group_ids": "7,8", "ingroup_permission": "READ_ONLY"}

        assert access.agent_grant_items({"group_ids": [9]}, existing=row) == [(9, "view")]
        assert access.agent_grant_items({"ingroup_permission": "EDIT"}, existing=row) == [(7, "edit"), (8, "edit")]

    def test_legacy_group_ids_keep_their_order_and_drop_duplicates(self):
        source = {"group_ids": "7, 8 ,abc,7", "ingroup_permission": "READ_ONLY"}

        assert access.agent_grant_items(source) == [(7, "view"), (8, "view")]

    def test_a_request_model_and_a_mapping_give_the_same_items(self):
        grant = {"scope": "groups", "items": [{"group_id": 7, "action": "edit"}]}

        from_model = access.agent_grant_items(AgentInfoRequest(display_name="Agent", grant=grant))
        assert from_model == [(7, "edit")]
        assert from_model == access.agent_grant_items({"grant": grant})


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
def test_agent_grant_summary(items, expected):
    assert access.agent_grant_summary(items) == expected


class TestAgentGrantStorage:
    def test_items_are_read_for_the_agent_and_its_tenant(self, grants):
        grants.grant(7, GrantAction.EDIT)
        session = object()

        items = access.read_agent_grant_items(session, tenant_id=TENANT, agent_id=7)

        assert items == [{"group_id": 7, "action": "edit"}]
        assert grants.list_for_resource.call_args.args == (session,)
        assert grants.list_for_resource.call_args.kwargs == {
            "tenant_id": TENANT, "resource_type": ResourceType.AGENT, "resource_id": "7",
        }

    def test_tenant_scope_takes_precedence_over_group_items(self, grants):
        grants.rows[(TENANT, "7")] = [
            GrantRecord(GrantScope.ALL, GrantAction.VIEW), GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 7),
        ]

        assert access.read_agent_grant_items(None, tenant_id=TENANT, agent_id=7) is GrantScope.ALL

    def test_grants_are_replaced_in_the_callers_transaction(self, mocker):
        replace = mocker.patch.object(access.grant_storage, "replace")
        session = object()

        summary = access.replace_agent_grant(
            session, agent_id=7, tenant_id=TENANT, actor_id="author", items=[(7, "edit"), (8, "view")],
        )

        assert summary == ("7,8", PERMISSION_READ)
        replace.assert_called_once_with(
            session, tenant_id=TENANT, resource_type=ResourceType.AGENT, resource_id="7", actor_id="author",
            scope=GrantScope.GROUPS, items=[(7, "edit"), (8, "view")],
        )

    def test_an_empty_replacement_clears_the_summary_columns(self, mocker):
        replace = mocker.patch.object(access.grant_storage, "replace")

        assert access.replace_agent_grant(None, agent_id=7, tenant_id=TENANT, actor_id="author", items=[]) == (
            "", PERMISSION_PRIVATE,
        )
        replace.assert_called_once()


class TestAuthorizeDebugVersion:
    @pytest.fixture(autouse=True)
    def lookups(self, mocker):
        self.row = mocker.patch.object(access, "search_agent_info_by_agent_id", return_value=dict(AGENT))
        self.role = mocker.patch.object(access, "get_user_role_by_tenant", return_value="USER")

    def test_the_creator_debugs_the_draft(self):
        assert access.authorize_debug_version(7, 0, "author", TENANT) == AGENT
        assert self.role.call_args.kwargs == {"user_id": "author", "tenant_id": TENANT}
        self.row.assert_called_once_with(7, TENANT, 0)

    def test_an_editor_debugs_the_draft(self, grants):
        grants.grant(7, GrantAction.EDIT)

        assert access.authorize_debug_version(7, 0, "reader", TENANT) == AGENT

    def test_a_viewer_cannot_debug_the_draft(self, grants):
        grants.grant(7, GrantAction.VIEW)

        with pytest.raises(ForbiddenError, match="debug this draft"):
            access.authorize_debug_version(7, 0, "reader", TENANT)

    def test_a_viewer_runs_a_published_version(self, grants):
        grants.grant(7, GrantAction.VIEW)

        assert access.authorize_debug_version(7, 2, "reader", TENANT) == AGENT

    def test_an_agent_without_a_grant_is_not_accessible(self):
        with pytest.raises(ForbiddenError, match="not accessible"):
            access.authorize_debug_version(7, 2, "reader", TENANT)

    def test_an_agent_of_another_tenant_is_not_found(self):
        self.row.return_value = {**AGENT, "tenant_id": "b"}

        with pytest.raises(AgentNotFoundError, match="agent not found"):
            access.authorize_debug_version(7, 2, "author", TENANT)
        self.role.assert_not_called()


def test_agent_tenant_view_survives_request_conversion(mocker):
    items = access.agent_grant_items({"grant": {"scope": "all", "items": []}})
    replace = mocker.patch.object(access.grant_storage, "replace")
    summary = access.replace_agent_grant(None, agent_id=7, tenant_id=TENANT, actor_id="author", items=items)
    assert summary == ("", "READ_ONLY")
    assert replace.call_args.kwargs["scope"] == GrantScope.ALL
    assert replace.call_args.kwargs["items"] == []
