# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""MCP service access, grant writing and grant form options on the unified grant table."""

from unittest.mock import MagicMock

import pytest

import permission.authorization.rbac as rbac
from contracts.constants.constants import (
    CAN_EDIT_ALL_USER_ROLES,
    PERMISSION_EDIT,
    PERMISSION_PRIVATE,
    PERMISSION_READ,
)
from contracts.errors.exceptions import ForbiddenError, McpNotFoundError, ValidationError
from contracts.agent.tool import AddMcpServiceRequest, UpdateMcpServiceRequest
from infrastructure import mcp_access as access
from management.services.mcp import access as entry_checks
from permission.authorization import grant_storage
from permission.authorization.grants import GrantAction, GrantScope, ResourceType, get_grant_config
from test.common.mcp_grants import McpGrants

TENANT = "a"
SERVICE = {"mcp_id": 7, "tenant_id": TENANT, "created_by": "author"}


def service(number, **overrides):
    return {**SERVICE, "mcp_id": number, "created_by": "other", **overrides}


@pytest.fixture(autouse=True)
def grants(mocker, monkeypatch):
    """Serve full scope from an in-memory catalog and grants from memory; the real lookups run."""
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset())
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    return McpGrants(mocker, full_scope_roles=None)


def resolve(subject, user_id, role="USER", **kwargs):
    return access.resolve_mcp_grant(subject, user_id=user_id, user_role=role, **kwargs)


class TestMcpGrantOptions:
    def test_the_form_offers_selected_groups_with_view_and_edit(self):
        config = get_grant_config(ResourceType.MCP)

        assert [scope.code for scope in config.scopes] == [GrantScope.GROUPS, GrantScope.ALL]
        assert [action.code for action in config.actions] == [GrantAction.VIEW, GrantAction.EDIT]
        assert (config.default_scope, config.default_action) == (GrantScope.GROUPS, GrantAction.VIEW)

    def test_tenant_grant_cannot_include_groups(self):
        with pytest.raises(ValidationError, match="cannot contain group entries"):
            grant_storage.replace(
                None, tenant_id=TENANT, resource_type=ResourceType.MCP, resource_id="7",
                actor_id="author", scope=GrantScope.ALL, items=[(7, "edit")],
            )


class TestResolveMcpGrant:
    def test_the_creator_edits_without_a_grant_row(self, grants):
        assert resolve(SERVICE, "author") == GrantAction.EDIT
        grants.list_for_resource.assert_not_called()
        grants.groups_of_user.assert_not_called()

    def test_the_user_id_column_stands_in_for_a_missing_creator(self, grants):
        legacy_row = {"mcp_id": 7, "tenant_id": TENANT, "created_by": None, "user_id": "author"}

        assert access.resolve_mcp_grant(legacy_row, user_id="author", user_role="USER") == GrantAction.EDIT

    @pytest.mark.parametrize("role", sorted(CAN_EDIT_ALL_USER_ROLES))
    def test_roles_that_edit_all_resources_edit_every_service(self, grants, role):
        assert resolve(SERVICE, "reader", role) == GrantAction.EDIT
        # Full scope is decided without reading grants or group memberships.
        grants.open_session.assert_not_called()

    def test_the_mcp_full_scope_permission_point_grants_edit(self, grants, monkeypatch):
        monkeypatch.setattr(
            rbac, "_points_for",
            lambda roles, tenant_id=None: {"mcp:full_scope"} if "USER" in roles else set(),
        )

        assert resolve(SERVICE, "reader", "USER") == GrantAction.EDIT

    def test_a_full_scope_point_of_another_resource_type_does_not_apply(self, grants, monkeypatch):
        monkeypatch.setattr(
            rbac, "_points_for",
            lambda roles, tenant_id=None: {"kb:full_scope", "agent:full_scope"} if "USER" in roles else set(),
        )

        assert resolve(SERVICE, "reader", "USER") is None

    @pytest.mark.parametrize("grant", [GrantAction.VIEW, GrantAction.EDIT])
    def test_a_group_grant_reaches_its_members(self, grants, grant):
        grants.grant(7, grant)

        assert resolve(SERVICE, "reader") == grant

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

        assert resolve(SERVICE, "reader") == expected

    def test_a_grant_to_another_group_gives_no_access(self, grants):
        grants.grant(7, GrantAction.EDIT, group_id=7)

        assert resolve(SERVICE, "stranger") is None
        assert grants.groups_of_user.call_args.kwargs == {"tenant_id": TENANT, "user_id": "stranger"}

    def test_an_empty_grant_list_gives_no_access(self, grants):
        grants.rows[(TENANT, "7")] = []

        assert resolve(SERVICE, "reader") is None
        grants.groups_of_user.assert_not_called()

    @pytest.mark.parametrize("columns", [{"group_ids": None}, {"group_ids": "7", "ingroup_permission": PERMISSION_EDIT}])
    def test_legacy_group_columns_grant_nothing(self, grants, columns):
        """A service that used to be public, or shared with a group, is not visible without a grant row."""
        grants.join("reader", 7)

        assert resolve({**SERVICE, **columns}, "reader") is None

    @pytest.mark.parametrize("grant", [GrantAction.VIEW, GrantAction.EDIT])
    def test_a_tenant_wide_grant_reaches_every_user_of_the_tenant(self, grants, grant):
        grants.share_with_tenant(7, grant)

        assert resolve(SERVICE, "stranger") == grant
        # Nobody's memberships are needed to answer a tenant-wide grant.
        grants.groups_of_user.assert_not_called()

    def test_grants_are_read_for_the_service_and_its_tenant(self, grants):
        grants.grant(7, GrantAction.EDIT)

        assert resolve(SERVICE, "reader") == GrantAction.EDIT
        assert grants.list_for_resource.call_args.kwargs == {
            "tenant_id": TENANT, "resource_type": ResourceType.MCP, "resource_id": "7",
        }

    def test_a_grant_kept_in_another_tenant_does_not_apply(self, grants):
        grants.grant(7, GrantAction.EDIT, tenant_id="b")

        assert resolve(SERVICE, "reader") is None
        assert grants.list_for_resource.call_args.kwargs["tenant_id"] == TENANT

    def test_a_supplied_session_is_used_and_no_session_is_opened(self, grants):
        grants.grant(7)
        session = object()

        assert resolve(SERVICE, "reader", session=session) == GrantAction.VIEW
        grants.open_session.assert_called_once_with(session)
        assert grants.list_for_resource.call_args.args == (session,)
        assert grants.groups_of_user.call_args.args == (session,)

    def test_a_session_is_opened_when_none_is_supplied(self, grants):
        resolve(SERVICE, "reader")

        grants.open_session.assert_called_once_with(None)

    def test_a_failed_grant_lookup_is_not_turned_into_an_answer(self, grants):
        grants.list_for_resource.side_effect = RuntimeError("grant table unavailable")

        with pytest.raises(RuntimeError, match="grant table unavailable"):
            resolve(SERVICE, "reader")


class TestResolveMcpGrants:
    def resolve_all(self, rows, user_id="reader", role="USER"):
        return access.resolve_mcp_grants(rows, tenant_id=TENANT, user_id=user_id, user_role=role)

    def test_the_map_holds_the_access_of_every_service(self, grants):
        grants.grant(8, GrantAction.VIEW)
        grants.grant(9, GrantAction.EDIT)
        grants.share_with_tenant(10, GrantAction.VIEW)
        rows = [{**SERVICE, "created_by": "reader"}, service(8), service(9), service(10), service(11)]

        assert self.resolve_all(rows) == {
            7: GrantAction.EDIT, 8: GrantAction.VIEW, 9: GrantAction.EDIT, 10: GrantAction.VIEW, 11: None,
        }

    def test_full_scope_answers_every_service_without_reading_grants(self, grants):
        assert self.resolve_all([service(7), service(8)], role="ADMIN") == {7: GrantAction.EDIT, 8: GrantAction.EDIT}
        grants.list_for_resources.assert_not_called()
        grants.open_session.assert_not_called()

    def test_the_creators_own_services_are_answered_without_a_grant_read(self, grants):
        grants.grant(8)

        assert self.resolve_all([service(7, created_by="reader"), service(8)]) == {
            7: GrantAction.EDIT, 8: GrantAction.VIEW,
        }
        assert grants.list_for_resources.call_args.kwargs["resource_ids"] == ["8"]

    def test_grants_are_read_once_and_memberships_only_where_group_grants_exist(self, grants):
        grants.grant(9)
        grants.share_with_tenant(10)
        rows = [service(7), service(9), service(10)]

        assert self.resolve_all(rows) == {7: None, 9: GrantAction.VIEW, 10: GrantAction.EDIT}

        reads = grants.list_for_resources.call_args_list
        assert [(read.kwargs["tenant_id"], read.kwargs["resource_ids"]) for read in reads] == [(TENANT, ["7", "9", "10"])]
        assert all(read.kwargs["resource_type"] == ResourceType.MCP for read in reads)
        assert grants.groups_of_user.call_count == 1
        assert grants.groups_of_user.call_args.kwargs == {"tenant_id": TENANT, "user_id": "reader"}

    def test_memberships_are_not_read_when_every_grant_is_tenant_wide(self, grants):
        grants.share_with_tenant(7)
        grants.share_with_tenant(8)

        self.resolve_all([service(7), service(8)])

        grants.groups_of_user.assert_not_called()

    def test_legacy_group_columns_do_not_make_a_service_visible(self, grants):
        grants.join("reader", 7)

        assert self.resolve_all([service(7, group_ids="7", ingroup_permission=PERMISSION_EDIT)]) == {7: None}

    def test_empty_input_opens_no_session(self, grants):
        assert self.resolve_all([]) == {}
        grants.open_session.assert_not_called()

    def test_a_supplied_session_is_used(self, grants):
        grants.grant(7)
        session = object()

        access.resolve_mcp_grants([service(7)], tenant_id=TENANT, user_id="reader", user_role="USER", session=session)

        grants.open_session.assert_called_once_with(session)
        assert grants.list_for_resources.call_args.args == (session,)

    def test_a_failed_grant_lookup_is_not_turned_into_an_empty_map(self, grants):
        grants.list_for_resources.side_effect = RuntimeError("grant table unavailable")

        with pytest.raises(RuntimeError, match="grant table unavailable"):
            self.resolve_all([service(7)])


@pytest.mark.parametrize(
    "grant,expected",
    [
        (GrantAction.EDIT, PERMISSION_EDIT),
        (GrantAction.VIEW, PERMISSION_READ),
        (GrantAction.USE, PERMISSION_READ),
        (None, None),
    ],
)
def test_mcp_permission_from_grant(grant, expected):
    assert access.mcp_permission_from_grant(grant) == expected


class TestMcpGrantItems:
    @pytest.mark.parametrize(
        "source",
        [
            {},
            {"name": "svc", "group_ids": None, "ingroup_permission": None},
            AddMcpServiceRequest(name="svc", server_url="https://srv/mcp"),
            UpdateMcpServiceRequest(mcp_id=7, name="svc", group_ids=None, ingroup_permission=None),
        ],
    )
    def test_a_request_without_grant_information_leaves_grants_untouched(self, source):
        assert access.mcp_grant_items(source) is None

    def test_the_grant_field_wins_over_the_legacy_fields(self):
        source = {
            "grant": {"scope": "groups", "items": [{"group_id": 8, "action": "view"}]},
            "group_ids": "7", "ingroup_permission": "EDIT",
        }

        assert access.mcp_grant_items(source) == [(8, "view")]

    def test_an_empty_grant_removes_every_group_grant(self):
        assert access.mcp_grant_items({"grant": {"scope": "groups", "items": []}}) == []

    @pytest.mark.parametrize(
        "permission,action",
        [("EDIT", "edit"), ("READ_ONLY", "view"), ("", "view"), (None, "view"), ("PRIVATE", None)],
    )
    def test_legacy_fields_are_converted(self, permission, action):
        items = access.mcp_grant_items({"group_ids": "7,8", "ingroup_permission": permission})

        assert items == ([(7, action), (8, action)] if action else [])

    def test_a_legacy_update_with_one_field_is_completed_from_the_record(self):
        record = {"group_ids": "7,8", "ingroup_permission": "READ_ONLY"}

        assert access.mcp_grant_items({"group_ids": "9"}, existing=record) == [(9, "view")]
        assert access.mcp_grant_items({"ingroup_permission": "EDIT"}, existing=record) == [(7, "edit"), (8, "edit")]

    def test_a_legacy_update_without_a_stored_permission_shares_for_viewing(self):
        assert access.mcp_grant_items({"group_ids": "7"}, existing={"group_ids": None}) == [(7, "view")]

    def test_legacy_group_ids_keep_their_order_and_drop_duplicates_and_non_numbers(self):
        source = {"group_ids": "7, 8 ,abc,7", "ingroup_permission": "READ_ONLY"}

        assert access.mcp_grant_items(source) == [(7, "view"), (8, "view")]

    def test_a_request_model_and_a_mapping_give_the_same_items(self):
        grant = {"scope": "groups", "items": [{"group_id": 7, "action": "edit"}]}

        from_model = access.mcp_grant_items(UpdateMcpServiceRequest(mcp_id=7, name="svc", grant=grant))

        assert from_model == [(7, "edit")]
        assert from_model == access.mcp_grant_items({"grant": grant})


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
def test_mcp_grant_summary(items, expected):
    assert access.mcp_grant_summary(items) == expected


class TestMcpGrantWriters:
    SESSION = object()

    def test_group_grants_are_replaced_in_the_callers_transaction(self, mocker):
        replace = mocker.patch.object(access.grant_storage, "replace")

        summary = access.replace_mcp_grant(
            self.SESSION, mcp_id=7, tenant_id=TENANT, actor_id="author", items=[(7, "edit"), (8, "view")],
        )

        assert summary == ("7,8", PERMISSION_READ)
        replace.assert_called_once_with(
            self.SESSION, tenant_id=TENANT, resource_type=ResourceType.MCP, resource_id="7", actor_id="author",
            scope=GrantScope.GROUPS, items=[(7, "edit"), (8, "view")],
        )

    def test_an_empty_replacement_clears_the_summary_columns(self, mocker):
        replace = mocker.patch.object(access.grant_storage, "replace")

        assert access.replace_mcp_grant(self.SESSION, mcp_id=7, tenant_id=TENANT, actor_id="author", items=[]) == (
            "", PERMISSION_PRIVATE,
        )
        replace.assert_called_once()

    def test_an_invalid_grant_is_passed_on_to_the_caller(self, mocker):
        mocker.patch.object(
            access.grant_storage, "replace",
            side_effect=ValidationError("Grant groups must be active and belong to the resource tenant"),
        )

        with pytest.raises(ValidationError, match="belong to the resource tenant"):
            access.replace_mcp_grant(self.SESSION, mcp_id=7, tenant_id=TENANT, actor_id="author", items=[(99, "edit")])

    def test_a_platform_service_is_shared_with_its_whole_tenant(self, mocker):
        share = mocker.patch.object(access.grant_storage, "share_with_tenant")

        access.share_mcp_with_tenant(self.SESSION, mcp_id=7, tenant_id=TENANT, actor_id="installer")

        share.assert_called_once_with(
            self.SESSION, tenant_id=TENANT, resource_type=ResourceType.MCP, resource_id="7", actor_id="installer",
        )


class TestShareWithTenant:
    """``grant_storage.share_with_tenant`` on a fake session; the SQL runs in the D3 case."""

    @pytest.fixture
    def session(self):
        session = MagicMock()
        session.begin_nested.return_value = MagicMock()
        return session

    def call(self, session, **overrides):
        arguments = {
            "tenant_id": TENANT, "resource_type": ResourceType.MCP, "resource_id": "7", "actor_id": "installer",
        }
        return grant_storage.share_with_tenant(session, **{**arguments, **overrides})

    def test_it_replaces_the_grants_by_one_everyone_row(self, session):
        self.call(session)

        statements = [entry.args[0] for entry in session.execute.call_args_list]
        assert len(statements) == 3
        # Lock, then remove every existing grant of the resource, then insert the tenant-wide row.
        assert "pg_advisory_xact_lock" in str(statements[0])
        assert statements[1].is_update
        assert statements[1].compile().params["delete_flag"] == "Y"
        assert statements[1].compile().params["updated_by"] == "installer"
        assert statements[2].is_insert
        rows = session.execute.call_args_list[2].args[1]
        assert rows == [{
            "tenant_id": TENANT, "resource_type": ResourceType.MCP, "resource_id": "7", "scope": GrantScope.ALL,
            "group_id": None, "action": GrantAction.EDIT, "created_by": "installer", "updated_by": "installer",
            "delete_flag": "N",
        }]

    def test_it_runs_inside_a_savepoint_of_the_callers_transaction(self, session):
        self.call(session)

        nested = session.begin_nested.return_value
        nested.__enter__.assert_called_once()
        nested.__exit__.assert_called_once()
        session.commit.assert_not_called()
        session.close.assert_not_called()

    def test_a_failed_write_leaves_the_savepoint_through_its_exit(self, session):
        session.execute.side_effect = [None, None, RuntimeError("insert failed")]

        with pytest.raises(RuntimeError, match="insert failed"):
            self.call(session)

        session.begin_nested.return_value.__exit__.assert_called_once()

    def test_the_requested_action_and_actor_are_written(self, session):
        self.call(session, action=GrantAction.VIEW, actor_id="other")

        row = session.execute.call_args_list[2].args[1][0]
        assert (row["action"], row["created_by"], row["updated_by"]) == (GrantAction.VIEW, "other", "other")


def test_a_service_without_grants_reads_as_no_access_beside_a_granted_one(grants):
    """Regression guard for the batch read: no grant rows means no access, never an error."""
    grants.grant(8)

    result = access.resolve_mcp_grants([service(7), service(8)], tenant_id=TENANT, user_id="reader", user_role="USER")

    assert result == {7: None, 8: GrantAction.VIEW}


class TestEntryChecks:
    """The entry checks of MCP management: visibility, edit right and container visibility.

    The resolver and the grant table behind it are the ones of the tests above;
    only the record read and the role lookup are replaced.
    """

    @pytest.fixture(autouse=True)
    def stored_service(self, mocker):
        self.record = dict(SERVICE)
        self.read_record = mocker.patch.object(
            entry_checks, "get_mcp_record_by_id_and_tenant", return_value=self.record,
        )
        self.read_role = mocker.patch.object(entry_checks, "get_user_role_by_tenant", return_value="USER")

    @pytest.fixture
    def tenant_records(self, mocker):
        return mocker.patch.object(entry_checks, "get_mcp_records_by_tenant")

    def load(self, mcp_id=7, user_id="reader", tenant_id=TENANT):
        return entry_checks.load_visible_mcp_record(mcp_id, tenant_id, user_id)

    def test_a_member_of_a_granted_group_sees_the_service_with_that_grant(self, grants):
        grants.grant(7, GrantAction.VIEW)

        assert self.load() == (self.record, GrantAction.VIEW)

    def test_an_edit_grant_is_returned_as_edit(self, grants):
        grants.grant(7, GrantAction.EDIT)

        assert self.load() == (self.record, GrantAction.EDIT)

    def test_the_role_is_read_for_the_caller_in_the_tenant_of_the_request(self, grants):
        grants.grant(7)

        self.load(user_id="reader")

        self.read_record.assert_called_once_with(mcp_id=7, tenant_id=TENANT)
        self.read_role.assert_called_once_with(user_id="reader", tenant_id=TENANT)

    def test_an_unknown_service_is_not_found_before_any_grant_lookup(self, grants):
        self.read_record.return_value = None

        with pytest.raises(McpNotFoundError, match="MCP record not found"):
            self.load(mcp_id=8)

        self.read_role.assert_not_called()
        grants.list_for_resource.assert_not_called()

    def test_a_service_without_a_grant_is_not_found(self, grants):
        with pytest.raises(McpNotFoundError, match="MCP record not found"):
            self.load()

    def test_the_legacy_group_columns_do_not_make_a_service_visible(self, grants):
        grants.join("reader", 7)
        self.record.update(group_ids="7", ingroup_permission=PERMISSION_EDIT)

        with pytest.raises(McpNotFoundError, match="MCP record not found"):
            self.load()

    @pytest.mark.parametrize("grant", [GrantAction.VIEW, GrantAction.EDIT])
    def test_a_tenant_wide_grant_shows_the_service_to_every_user(self, grants, grant):
        grants.share_with_tenant(7, grant)

        assert self.load(user_id="stranger") == (self.record, grant)

    def test_a_grant_lookup_failure_is_not_turned_into_not_found(self, grants):
        grants.list_for_resource.side_effect = RuntimeError("grant table unavailable")

        with pytest.raises(RuntimeError, match="grant table unavailable"):
            self.load()

    def test_an_editor_gets_the_record_from_the_edit_check(self, grants):
        grants.grant(7, GrantAction.EDIT)

        assert entry_checks.require_mcp_edit(7, TENANT, "reader") == self.record

    def test_the_creator_edits_without_a_grant(self, grants):
        assert entry_checks.require_mcp_edit(7, TENANT, "author") == self.record
        grants.list_for_resource.assert_not_called()

    @pytest.mark.parametrize("role", sorted(CAN_EDIT_ALL_USER_ROLES))
    def test_a_full_scope_role_edits_every_service(self, grants, role):
        self.read_role.return_value = role

        assert entry_checks.require_mcp_edit(7, TENANT, "reader") == self.record
        grants.list_for_resource.assert_not_called()

    def test_a_viewer_is_refused_by_the_edit_check(self, grants):
        grants.grant(7, GrantAction.VIEW)

        with pytest.raises(ForbiddenError, match="No permission to edit this MCP service"):
            entry_checks.require_mcp_edit(7, TENANT, "reader")

    def test_a_service_without_a_grant_is_not_found_by_the_edit_check(self, grants):
        with pytest.raises(McpNotFoundError, match="MCP record not found"):
            entry_checks.require_mcp_edit(7, TENANT, "reader")

    def test_the_container_of_a_visible_service_passes(self, grants, tenant_records):
        grants.grant(7)
        tenant_records.return_value = [{"mcp_id": 7, "container_id": "c1"}]

        entry_checks.require_visible_container(TENANT, "c1", "reader")

        self.read_record.assert_called_once_with(mcp_id=7, tenant_id=TENANT)

    def test_the_container_of_an_invisible_service_is_not_found(self, grants, tenant_records):
        tenant_records.return_value = [{"mcp_id": 7, "container_id": "c1"}]

        with pytest.raises(McpNotFoundError, match="MCP record not found"):
            entry_checks.require_visible_container(TENANT, "c1", "reader")

    def test_the_container_ids_are_compared_as_text(self, grants, tenant_records):
        tenant_records.return_value = [{"mcp_id": 7, "container_id": 42}]

        entry_checks.require_visible_container(TENANT, "42", "author")

        self.read_record.assert_called_once_with(mcp_id=7, tenant_id=TENANT)

    def test_a_container_without_a_service_record_keeps_its_access(self, grants, tenant_records):
        """Only a container with an MCP record is a granted resource."""
        tenant_records.return_value = [{"mcp_id": 7, "container_id": "c1"}]

        entry_checks.require_visible_container(TENANT, "c2", "reader")

        self.read_record.assert_not_called()
        self.read_role.assert_not_called()

    @pytest.mark.parametrize("records", [[], None])
    def test_a_tenant_without_service_records_passes_without_any_lookup(self, grants, tenant_records, records):
        tenant_records.return_value = records

        entry_checks.require_visible_container(TENANT, "c1", "reader")

        self.read_record.assert_not_called()
        self.read_role.assert_not_called()

    def test_a_failed_record_list_is_not_turned_into_access(self, grants, tenant_records):
        tenant_records.side_effect = RuntimeError("record table unavailable")

        with pytest.raises(RuntimeError, match="record table unavailable"):
            entry_checks.require_visible_container(TENANT, "c1", "reader")


def test_mcp_tenant_view_survives_request_conversion(mocker):
    items = access.mcp_grant_items({"grant": {"scope": "all", "items": []}})
    replace = mocker.patch.object(access.grant_storage, "replace")
    summary = access.replace_mcp_grant(None, mcp_id=7, tenant_id=TENANT, actor_id="author", items=items)
    assert summary == ("", "READ_ONLY")
    assert replace.call_args.kwargs["scope"] == GrantScope.ALL
    assert replace.call_args.kwargs["items"] == []
