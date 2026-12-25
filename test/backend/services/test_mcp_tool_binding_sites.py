# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Every place that enables a tool on an Agent requires a grant for the tool's MCP service.

The check itself is covered by ``test_mcp_tool_binding``; these tests cover
its call sites: the Agent save, the tool update, the tool palette and the
Agent import.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from contracts.agent.requests import ExportAndImportAgentInfo, ToolConfig
from contracts.access.authentication import AuthenticatedIdentity
from contracts.errors.exceptions import ResourceBindingError
from contracts.agent.tool import ToolInstanceInfoRequest
from management.services.agent import configuration as agent_service
from management.services.agent import transfer
from permission.authorization import tool_access as denylist
from management.services.mcp import access as entry_checks
from management.services.mcp import service as mcp_service
from management.services.tool import configuration

TENANT = "tenant"
USER = "reader"
IDENTITY = AuthenticatedIdentity(USER, TENANT)
WEATHER = {"mcp_id": 1, "tenant_id": TENANT, "mcp_name": "weather", "created_by": "author"}


def tool(number, **fields):
    """A tool of the ``weather`` service unless the fields say otherwise."""
    return {
        "tool_id": number, "name": f"tool_{number}", "class_name": f"Tool{number}", "is_available": True,
        "source": "mcp", "usage": "weather", "params": [], "inputs": "{}", **fields,
    }


# A local tool that an export looks up as ``Tool1&local``.
LOCAL_TOOL = tool(3, name="local_tool", class_name="Tool1", source="local", usage=None)
CATALOG = [tool(1), tool(2, usage="files"), LOCAL_TOOL]


def catalog_rows(tool_ids):
    """Answer a catalog read the way the database does: only the rows that were asked for."""
    return [row for row in CATALOG if row["tool_id"] in set(tool_ids)]


@pytest.fixture
def records(mocker):
    """The MCP services of the tenant, read by the check and by the visibility loader alike."""
    read = mocker.Mock(return_value=[WEATHER])
    mocker.patch.object(entry_checks, "get_mcp_records_by_tenant", new=read)
    return read


@pytest.fixture
def visible(mocker):
    """The services the caller can see; by default none."""
    return mocker.patch.object(mcp_service, "load_visible_mcp_records", return_value=([], {}))


class TestAgentSave:
    @pytest.fixture
    def save(self, mocker):
        mocker.patch("management.services.skill.shared_tool.apply_bulk_shared_bindings", return_value=(set(), set()))
        mocker.patch.object(agent_service, "require_agent_draft_edit", return_value={})
        mocker.patch.object(agent_service, "is_system_agent", return_value=False)
        mocker.patch.object(agent_service, "_validate_agent_relationships", return_value=None)
        mocker.patch.object(agent_service, "_normalize_agent_output_reserve")
        mocker.patch.object(agent_service, "search_agent_info_by_agent_id", return_value={})
        mocker.patch.object(agent_service, "get_user_tenant_by_user_id", return_value={})
        mocker.patch.object(agent_service, "roles_from_record", return_value=["ADMIN"])
        mocker.patch.object(agent_service, "resolve_agent_list_permission", return_value="EDIT")
        mocker.patch.object(agent_service, "build_reasoning_snapshot", return_value={})
        mocker.patch.object(
            denylist, "load_tool_denylist", return_value=denylist.ToolDenylist(frozenset(), frozenset())
        )
        mocker.patch.object(agent_service, "query_tools_by_ids", side_effect=catalog_rows)
        instances = mocker.patch.object(agent_service, "query_tool_instances_by_agent_id", return_value=[])
        update = mocker.patch.object(agent_service, "update_agent")
        write = mocker.patch.object(agent_service, "create_or_update_tool_by_tool_info")
        request = SimpleNamespace(
            agent_id=7, example_questions=None, related_external_agent_ids=None, model_fields_set=set(),
            model_params_override=None, enabled_tool_ids=[1], enabled_skill_ids=None, skill_instances=None,
            version_no=0,
        )
        return SimpleNamespace(request=request, update=update, write=write, instances=instances)

    async def save_agent(self, save):
        return await agent_service.update_agent_info_impl(save.request, IDENTITY)

    async def test_a_new_binding_of_an_invisible_service_is_refused_before_any_write(self, save, visible, records):
        with pytest.raises(ResourceBindingError) as refused:
            await self.save_agent(save)

        assert refused.value.code == "resource_not_visible"
        save.update.assert_not_called()
        save.write.assert_not_called()

    async def test_the_check_reads_the_services_of_the_agents_tenant_for_the_caller(self, save, visible, records):
        with pytest.raises(ResourceBindingError):
            await self.save_agent(save)

        records.assert_called_once_with(tenant_id=TENANT)
        visible.assert_called_once_with(TENANT, USER, strict=True)

    async def test_any_grant_for_the_service_allows_the_binding(self, save, visible, records):
        visible.return_value = ([WEATHER], {})

        assert await self.save_agent(save) == {"agent_id": 7}
        save.write.assert_called_once()
        assert save.write.call_args.kwargs["tool_info"].tool_id == 1

    async def test_one_invisible_tool_refuses_the_whole_selection(self, save, visible, records):
        save.request.enabled_tool_ids = [2, 1]
        visible.return_value = ([{**WEATHER, "mcp_name": "files"}], {})

        with pytest.raises(ResourceBindingError, match="resource_not_visible"):
            await self.save_agent(save)
        save.update.assert_not_called()
        save.write.assert_not_called()

    async def test_an_enabled_tool_of_a_service_that_became_invisible_can_stay_and_be_removed(
        self, save, visible, records
    ):
        save.instances.return_value = [{"tool_id": 1, "enabled": True}]

        assert await self.save_agent(save) == {"agent_id": 7}
        # Only a new binding is checked; the Agent keeps its enabled instance.
        visible.assert_not_called()
        assert save.write.call_args.kwargs["tool_info"].enabled is True

        save.write.reset_mock()
        save.request.enabled_tool_ids = []

        assert await self.save_agent(save) == {"agent_id": 7}
        visible.assert_not_called()
        save.write.assert_called_once()
        assert save.write.call_args.kwargs["tool_info"].enabled is False

    async def test_a_tool_that_belongs_to_no_service_needs_no_grant_lookup(self, save, visible, records):
        save.request.enabled_tool_ids = [3]

        assert await self.save_agent(save) == {"agent_id": 7}
        records.assert_not_called()
        visible.assert_not_called()

    async def test_a_failed_grant_lookup_prevents_the_save(self, save, visible, records):
        visible.side_effect = RuntimeError("grant table unavailable")

        with pytest.raises(RuntimeError, match="grant table unavailable"):
            await self.save_agent(save)
        save.update.assert_not_called()
        save.write.assert_not_called()


class TestToolUpdate:
    @pytest.fixture
    def update(self, mocker):
        mocker.patch("management.services.skill.shared_tool.save_scoped_tool", return_value=None)
        mocker.patch.object(configuration, "require_agent_draft_edit")
        mocker.patch.object(configuration, "query_all_tools", return_value=[tool(1), LOCAL_TOOL])
        # Parameter constraints are read from the catalog before the write.
        mocker.patch.object(configuration, "query_tools_by_ids", side_effect=catalog_rows)
        return mocker.patch.object(configuration, "create_or_update_tool_by_tool_info", return_value={"id": 1})

    def update_tool(self, tool_id=1, enabled=True):
        request = ToolInstanceInfoRequest(tool_id=tool_id, agent_id=7, params={}, enabled=enabled)
        return configuration.update_tool_info_impl(request, TENANT, USER)

    def written_tool(self, update):
        """The request the service handed to the write; it is passed positionally."""
        return update.call_args.args[0]

    def test_enabling_a_tool_of_an_invisible_service_is_refused_before_the_write(self, update, visible, records):
        with pytest.raises(ResourceBindingError) as refused:
            self.update_tool()

        assert refused.value.code == "resource_not_visible"
        update.assert_not_called()

    def test_a_tool_of_a_visible_service_is_saved(self, update, visible, records):
        visible.return_value = ([WEATHER], {})

        assert self.update_tool() == {"tool_instance": {"id": 1}}
        update.assert_called_once()

    def test_disabling_a_tool_needs_no_grant(self, update, visible, records):
        assert self.update_tool(enabled=False) == {"tool_instance": {"id": 1}}
        visible.assert_not_called()
        records.assert_not_called()
        assert self.written_tool(update).enabled is False

    def test_a_tool_that_belongs_to_no_service_needs_no_grant_lookup(self, update, visible, records):
        assert self.update_tool(tool_id=3) == {"tool_instance": {"id": 1}}
        visible.assert_not_called()
        records.assert_not_called()

    def test_a_failed_grant_lookup_prevents_the_update(self, update, visible, records):
        visible.side_effect = RuntimeError("grant table unavailable")

        with pytest.raises(RuntimeError, match="grant table unavailable"):
            self.update_tool()
        update.assert_not_called()


class TestToolPalette:
    """``GET /tool/list`` annotates tools instead of hiding them."""

    @pytest.fixture
    def palette(self, mocker):
        mocker.patch("management.services.skill.shared_tool.shared_catalog_tool_ids", return_value=set())
        mocker.patch.object(configuration, "attach_display_text")
        mocker.patch.object(configuration, "attach_editable_flags")
        mocker.patch.object(
            denylist, "load_tool_denylist", return_value=denylist.ToolDenylist(frozenset(), frozenset())
        )
        mocker.patch.object(configuration, "query_all_tools", return_value=[tool(1), LOCAL_TOOL])
        mocker.patch.object(configuration, "get_user_email_map", return_value={})
        mocker.patch.object(configuration, "get_local_tools_description_zh", return_value={})

    async def list_tools(self, user=USER):
        return await configuration.list_all_tools(TENANT, user_id=user)

    async def test_a_tool_of_an_invisible_service_is_marked_and_still_listed(self, palette, visible, records):
        listed = await self.list_tools()

        assert [(item["tool_id"], item["mcp_grant_missing"]) for item in listed] == [(1, True), (3, False)]

    async def test_a_tool_of_a_visible_service_is_not_marked(self, palette, visible, records):
        visible.return_value = ([WEATHER], {})

        assert [item["mcp_grant_missing"] for item in await self.list_tools()] == [False, False]

    async def test_the_caller_is_passed_to_the_check(self, palette, visible, records):
        await self.list_tools()

        # The palette tolerates a failed grant lookup and marks what cannot be confirmed.
        visible.assert_called_once_with(TENANT, USER, strict=False)

    async def test_without_a_caller_nothing_is_marked_and_nothing_is_read(self, palette, visible, records):
        assert [item["mcp_grant_missing"] for item in await self.list_tools(user=None)] == [False, False]
        visible.assert_not_called()
        records.assert_not_called()

    async def test_a_tool_that_belongs_to_no_service_is_not_marked(self, palette, visible, records):
        records.return_value = []

        assert [item["mcp_grant_missing"] for item in await self.list_tools()] == [False, False]
        visible.assert_not_called()


def exported_tool(source="mcp"):
    return ToolConfig(
        class_name="Tool1", name="Tool One", source=source, params={}, metadata={}, description="A tool",
        inputs="input", output_type="output", usage="weather",
    )


def exported_agent(tools):
    return ExportAndImportAgentInfo(
        agent_id=123, name="valid_agent_name", display_name="Valid Agent", description="Imported",
        business_description="Imported", max_steps=5, provide_run_summary=True, prompt='# Responsibilities\nDuty',
        enabled=True, tools=tools, managed_agents=[],
    )


class TestAgentImport:
    @pytest.fixture
    def import_context(self, mocker):
        mocker.patch.object(transfer, "validate_agent_name")
        mocker.patch.object(transfer, "query_all_tools", return_value=[tool(1), LOCAL_TOOL])
        resolve = mocker.patch.object(transfer, "_resolve_model_ids_with_fallback", return_value=[])
        create = mocker.patch.object(transfer, "create_agent", return_value={"agent_id": 456})
        mocker.patch.object(transfer, "create_or_update_tool_by_tool_info")
        publish = mocker.patch.object(transfer, "publish_version_impl", new_callable=AsyncMock)
        return SimpleNamespace(resolve=resolve, create=create, publish=publish)

    async def test_an_agent_that_enables_a_tool_of_an_invisible_service_is_not_created(
        self, import_context, visible, records
    ):
        with pytest.raises(ResourceBindingError) as refused:
            await transfer.import_agent_by_agent_id(exported_agent([exported_tool()]), TENANT, USER)

        assert refused.value.code == "resource_not_visible"
        import_context.resolve.assert_not_called()
        import_context.create.assert_not_called()
        import_context.publish.assert_not_called()

    async def test_an_agent_whose_tools_are_all_usable_is_imported(self, import_context, visible, records):
        visible.return_value = ([WEATHER], {})

        result = await transfer.import_agent_by_agent_id(exported_agent([exported_tool()]), TENANT, USER)

        assert result == 456
        import_context.create.assert_called_once()

    async def test_an_agent_without_mcp_tools_is_imported_without_a_grant_lookup(
        self, import_context, visible, records
    ):
        result = await transfer.import_agent_by_agent_id(exported_agent([exported_tool("local")]), TENANT, USER)

        assert result == 456
        # No MCP tool among the exported tools: neither the services nor the grants are read.
        records.assert_not_called()
        visible.assert_not_called()

    async def test_a_tree_with_one_unusable_tool_is_refused_before_its_first_agent_is_imported(
        self, mocker, visible, records
    ):
        imported = AsyncMock()
        mocker.patch.object(transfer, "import_agent_by_agent_id", new=imported)
        records.return_value = [WEATHER, {**WEATHER, "mcp_id": 2, "mcp_name": "files"}]
        visible.return_value = ([WEATHER], {})
        parent = SimpleNamespace(name="parent", tools=[exported_tool()], managed_agents=[124])
        child = SimpleNamespace(name="child", tools=[exported_tool(), exported_tool()], managed_agents=[])
        child.tools[1] = ToolConfig(**{**exported_tool().model_dump(), "class_name": "Tool2", "usage": "files"})
        bundle = SimpleNamespace(agent_id=123, agent_info={"123": parent, "124": child})
        mocker.patch.object(transfer, "query_all_tools", return_value=[tool(1), tool(2, usage="files")])

        with pytest.raises(ResourceBindingError, match="resource_not_visible"):
            await transfer.import_agent_impl(bundle, IDENTITY)

        imported.assert_not_called()

    async def test_a_tree_without_mcp_tools_reads_no_tool_catalog(self, mocker, visible, records):
        imported = AsyncMock()
        mocker.patch.object(transfer, "import_agent_by_agent_id", new=imported)
        catalog = mocker.patch.object(transfer, "query_all_tools")
        agent = SimpleNamespace(name="solo", tools=[exported_tool("local")], managed_agents=[])

        await transfer.import_agent_impl(SimpleNamespace(agent_id=123, agent_info={"123": agent}), IDENTITY)

        imported.assert_awaited_once()
        catalog.assert_not_called()
