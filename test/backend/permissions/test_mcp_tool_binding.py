# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Binding a tool to an Agent needs a grant for the MCP service the tool belongs to.

The resolver, the full-scope rule and ``resolve_access`` are the real ones;
only the record read, the role lookup and the grant table are replaced.
"""

from unittest.mock import MagicMock

import pytest

import permission.authorization.rbac as rbac
from contracts.errors.exceptions import ResourceBindingError
from contracts.monitoring.events import LOCAL_MCP_NAME
from management.services.mcp import access as entry_checks
from management.services.mcp import service as mcp_service
from permission.authorization.grants import GrantAction
from test.common.mcp_grants import McpGrants

TENANT = "a"


def service(number, name, **overrides):
    """An MCP record as the database returns it."""
    return {"mcp_id": number, "tenant_id": TENANT, "mcp_name": name, "created_by": "author", **overrides}


def api_service(number, name, **overrides):
    return service(number, name, config_json={"openapi": "3.0.0"}, **overrides)


def tool(number, **fields):
    """A tool row of the ``weather`` service unless ``usage`` says otherwise."""
    return {"tool_id": number, "name": f"tool_{number}", "source": "mcp", "usage": "weather", **fields}


def api_tool(number, name):
    """A tool served by the tenant MCP server; the server reports the raw name."""
    return tool(number, usage=LOCAL_MCP_NAME, name=name, origin_name=name)


@pytest.fixture(autouse=True)
def grants(mocker, monkeypatch):
    """Serve full scope from an in-memory catalog and grants from memory; the real lookups run."""
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset())
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    return McpGrants(mocker, full_scope_roles=None)


@pytest.fixture
def tenant(mocker):
    """The MCP records of the tenant, read by the check and by the visibility loader alike."""
    read = MagicMock(return_value=[])
    mocker.patch.object(entry_checks, "get_mcp_records_by_tenant", new=read)
    mocker.patch.object(mcp_service, "get_mcp_records_by_tenant", new=read)
    self_role = mocker.patch.object(mcp_service, "get_user_role_by_tenant", return_value="USER")
    read.role_of = self_role
    return read


class TestToolOwners:
    """Which MCP services a tool belongs to; no database is involved."""

    RECORDS = [service(1, "weather"), service(2, "weather_api"), api_service(3, "news"), service(4, "files")]

    def owners(self, row, records=None):
        return entry_checks.mcp_tool_owner_names(row, self.RECORDS if records is None else records)

    @pytest.mark.parametrize(
        "row",
        [
            {"tool_id": 1, "source": "local", "usage": None},
            {"tool_id": 1, "source": "langchain", "usage": None},
            {"tool_id": 1, "source": "mcp", "usage": None},
            {"tool_id": 1, "source": "mcp", "usage": ""},
        ],
    )
    def test_a_tool_without_a_service_belongs_to_no_service(self, row):
        assert self.owners(row) == set()

    def test_a_tool_scanned_from_a_service_belongs_to_that_service(self):
        assert self.owners(tool(1)) == {"weather"}
        assert self.owners(tool(1, usage="weather_api")) == {"weather_api"}

    def test_the_tool_of_a_service_that_no_longer_exists_belongs_to_no_service(self):
        assert self.owners(tool(1, usage="removed")) == set()

    def test_an_api_tool_belongs_to_the_service_that_names_its_prefix(self):
        assert self.owners(api_tool(1, "news_headlines")) == {"news"}

    def test_an_api_tool_of_a_nested_service_name_belongs_to_every_matching_service(self):
        records = [api_service(1, "weather"), api_service(2, "weather_api")]

        assert self.owners(api_tool(1, "weather_api_forecast"), records) == {"weather", "weather_api"}
        assert self.owners(api_tool(1, "weather_forecast"), records) == {"weather"}

    def test_the_service_name_alone_is_not_a_prefix(self):
        assert self.owners(api_tool(1, "weatherapi_forecast")) == set()
        assert self.owners(api_tool(1, "news")) == set()

    def test_a_platform_tool_of_the_tenant_server_belongs_to_no_service(self):
        assert self.owners(api_tool(1, "knowledge_base_search")) == set()

    def test_a_regular_service_does_not_own_the_api_tools_that_start_with_its_name(self):
        assert self.owners(api_tool(1, "files_upload")) == set()

    def test_a_service_is_an_api_service_only_when_its_configuration_holds_a_spec(self):
        records = [service(3, "news", config_json={"mcpServers": {}}), service(5, "notes", config_json=None)]

        assert self.owners(api_tool(1, "news_headlines"), records) == set()
        assert self.owners(api_tool(1, "notes_headlines"), records) == set()

    def test_an_older_row_without_the_raw_name_is_matched_by_its_sanitised_prefix(self):
        records = [api_service(3, "My Service-1"), api_service(4, "Other")]

        assert self.owners(tool(1, usage=LOCAL_MCP_NAME, name="MyService_1_get_users"), records) == {
            "My Service-1"
        }

    def test_an_older_row_of_a_service_name_with_leading_digits_is_matched(self):
        assert self.owners(tool(1, usage=LOCAL_MCP_NAME, name="_123_tool"), [api_service(3, "123")]) == {"123"}

    def test_an_older_row_is_not_matched_through_a_prefix_without_a_name_in_it(self):
        assert self.owners(tool(1, usage=LOCAL_MCP_NAME, name="_123_tool"), [api_service(3, "...")]) == set()

    def test_the_raw_name_decides_when_a_row_keeps_it(self):
        records = [api_service(3, "MyService")]

        assert self.owners(
            tool(1, usage=LOCAL_MCP_NAME, name="MyService_1_get_users", origin_name="My Service-1_get_users"), records
        ) == set()


class TestToolsWithoutGrant:
    def check(self, user="reader", **options):
        return entry_checks.mcp_tools_without_grant(options.pop("tools", [tool(1)]), TENANT, user, **options)

    def test_nothing_is_read_unless_an_mcp_tool_is_among_the_tools(self, tenant):
        rows = [{"tool_id": 1, "source": "local", "usage": None}, tool(2, usage=None)]

        assert self.check(tools=rows) == set()
        tenant.assert_not_called()

    def test_a_tool_whose_service_is_gone_needs_no_grant_lookup(self, tenant, grants):
        tenant.return_value = [service(2, "other")]

        assert self.check() == set()
        grants.open_session.assert_not_called()

    def test_the_creator_of_the_service_may_bind_its_tools(self, tenant, grants):
        tenant.return_value = [service(1, "weather", created_by="reader")]

        assert self.check() == set()
        grants.list_for_resources.assert_not_called()

    @pytest.mark.parametrize("grant", [GrantAction.VIEW, GrantAction.EDIT])
    def test_any_grant_for_the_service_allows_binding_its_tools(self, tenant, grants, grant):
        tenant.return_value = [service(1, "weather")]
        grants.grant(1, grant)

        assert self.check() == set()

    def test_a_tenant_wide_grant_allows_binding_the_tools(self, tenant, grants):
        tenant.return_value = [service(1, "weather")]
        grants.share_with_tenant(1, GrantAction.VIEW)

        assert self.check() == set()

    def test_a_user_without_a_grant_may_not_bind_the_tools(self, tenant, grants):
        tenant.return_value = [service(1, "weather")]

        assert self.check() == {1}
        assert grants.list_for_resources.call_args.kwargs["resource_ids"] == ["1"]

    def test_a_revoked_grant_no_longer_allows_binding(self, tenant, grants):
        tenant.return_value = [service(1, "weather")]
        grants.grant(1)
        assert self.check() == set()

        grants.revoke(1)

        assert self.check() == {1}

    def test_a_grant_kept_in_another_tenant_does_not_apply(self, tenant, grants):
        tenant.return_value = [service(1, "weather")]
        grants.grant(1, GrantAction.EDIT, tenant_id="b")

        assert self.check() == {1}

    def test_a_grant_for_another_service_does_not_apply(self, tenant, grants):
        tenant.return_value = [service(1, "weather"), service(2, "files")]
        grants.grant(2)

        assert self.check(tools=[tool(1), tool(2, usage="files")]) == {1}

    def test_the_tools_of_an_api_service_follow_its_grant(self, tenant, grants):
        tenant.return_value = [api_service(3, "news")]
        rows = [api_tool(1, "news_headlines"), api_tool(2, "news_details")]

        assert self.check(tools=rows) == {1, 2}
        grants.grant(3, GrantAction.EDIT)
        assert self.check(tools=rows) == set()

    def test_every_service_of_a_nested_api_tool_name_must_be_visible(self, tenant, grants):
        tenant.return_value = [api_service(2, "weather"), api_service(3, "weather_api")]
        grants.grant(3)

        assert self.check(tools=[api_tool(1, "weather_api_forecast")]) == {1}
        grants.grant(2, GrantAction.VIEW)
        assert self.check(tools=[api_tool(1, "weather_api_forecast")]) == set()

    def test_a_platform_tool_of_the_tenant_server_needs_no_grant(self, tenant, grants):
        tenant.return_value = [api_service(3, "news")]

        assert self.check(tools=[api_tool(1, "knowledge_base_search")]) == set()
        grants.open_session.assert_not_called()

    def test_the_inventory_read_is_not_used_to_decide_a_binding(self, tenant, grants):
        """Without a user every governed tool is refused; the inventory read would show every service."""
        tenant.return_value = [service(1, "weather")]

        assert self.check(user=None) == {1}
        tenant.role_of.assert_not_called()

    def test_the_inventory_permission_point_does_not_allow_a_binding(self, tenant, monkeypatch, grants):
        """OPS lists every service of its tenant; listing is not a grant."""
        tenant.return_value = [service(1, "weather")]
        tenant.role_of.return_value = "OPS"
        monkeypatch.setattr(
            rbac, "_points_for",
            lambda roles, tenant_id=None: {"resource.inventory:read"} if "OPS" in roles else set(),
        )

        assert self.check() == {1}

    def test_a_role_with_full_scope_may_bind_the_tools_of_every_service(self, tenant, grants):
        tenant.return_value = [service(1, "weather")]
        tenant.role_of.return_value = "ADMIN"

        assert self.check() == set()
        grants.list_for_resources.assert_not_called()

    def test_a_failed_lookup_marks_every_governed_tool_but_those_of_the_callers_own_services(self, tenant, grants):
        tenant.return_value = [service(1, "weather", created_by="reader"), service(2, "files")]
        grants.list_for_resources.side_effect = RuntimeError("grant table unavailable")

        assert self.check(tools=[tool(1), tool(2, usage="files")]) == {2}

    def test_a_failed_lookup_propagates_when_the_caller_needs_a_reliable_answer(self, tenant, grants):
        tenant.return_value = [service(1, "weather")]
        grants.list_for_resources.side_effect = RuntimeError("grant table unavailable")

        with pytest.raises(RuntimeError, match="grant table unavailable"):
            self.check(strict=True)


class TestRequireVisibleMcpTools:
    def require(self, tenant, **options):
        tenant.return_value = [service(1, "weather")]
        return entry_checks.require_visible_mcp_tools(options.pop("tools", [tool(1)]), TENANT, "reader", **options)

    def test_a_tool_of_an_invisible_service_is_refused_as_not_visible(self, tenant):
        with pytest.raises(ResourceBindingError) as refused:
            self.require(tenant)

        assert refused.value.code == "resource_not_visible"

    def test_a_visible_tool_passes(self, tenant, grants):
        grants.grant(1)

        self.require(tenant)

    def test_an_ungoverned_tool_passes(self, tenant):
        self.require(tenant, tools=[
            {"tool_id": 9, "source": "local", "usage": None}, api_tool(8, "knowledge_base_search"),
        ])

    def test_a_failed_lookup_never_becomes_a_permission(self, tenant, grants):
        grants.list_for_resources.side_effect = RuntimeError("grant table unavailable")

        with pytest.raises(RuntimeError, match="grant table unavailable"):
            self.require(tenant)
