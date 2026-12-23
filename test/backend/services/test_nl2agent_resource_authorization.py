# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Current user visibility is enforced before search and candidate disclosure."""

from unittest.mock import AsyncMock

import pytest

from management.services.agent.nl2agent import drafts as service
from tools.nl2agent.resources import flow as shared_flow
from management.services.agent.nl2agent import resource_flow as management_flow
from infrastructure.redis.nl2agent_state import ResourceScope, ResourceStateError
from test.common.mcp_grants import McpGrants


@pytest.fixture
def sources(mocker):
    async def inline(_name, fn, *args, **kwargs):
        kwargs.pop("lane", None)
        kwargs.pop("owner", None)
        return fn(*args, **kwargs)
    mocker.patch.object(service, "run_blocking", side_effect=inline)
    tools = [{"tool_id": i, "name": f"search_{i}", "description": "Search", "source": "mcp",
              "is_available": True, "usage": name, "params": [], "inputs": {}}
             for i, name in enumerate(["shared", "private-a", "private-b", "disabled"], 1)]
    mocker.patch("management.services.tool.configuration.list_all_tools", new=AsyncMock(return_value=tools))
    mocker.patch("management.services.skill.service.SkillService.list_visible_skills", return_value=[])
    from management.services.mcp import service as mcp
    # The group columns are the summary written before this upgrade; they decide nothing.
    mocker.patch.object(mcp, "get_mcp_records_by_tenant", return_value=[
        {"mcp_id": 1, "tenant_id": "tenant", "mcp_name": "shared", "enabled": True, "group_ids": None},
        {"mcp_id": 2, "tenant_id": "tenant", "mcp_name": "private-a", "enabled": True, "group_ids": "",
         "created_by": "a"},
        {"mcp_id": 3, "tenant_id": "tenant", "mcp_name": "private-b", "enabled": True, "group_ids": "",
         "created_by": "b"},
        {"mcp_id": 4, "tenant_id": "tenant", "mcp_name": "disabled", "enabled": False, "group_ids": None},
    ])
    # The catalog is read by an ordinary member of the tenant, so no role widens the result.
    mocker.patch.object(mcp, "get_user_role_by_tenant", return_value=("USER",))
    # The real resolver decides from the grant table; the two public services are shared with the tenant.
    grants = McpGrants(mocker)
    grants.share_with_tenant(1, tenant_id="tenant")
    grants.share_with_tenant(4, tenant_id="tenant")
    return grants


async def test_private_mcp_tools_are_user_scoped_before_retrieval(sources):
    a = await service._load_installed_resource_catalog(tenant_id="tenant", user_id="a")
    b = await service._load_installed_resource_catalog(tenant_id="tenant", user_id="b")
    assert {r["candidate_ref"] for r in a} == {"tool:1", "tool:2"}
    assert {r["candidate_ref"] for r in b} == {"tool:1", "tool:3"}


async def test_a_public_column_without_a_grant_opens_the_catalog_to_nobody(sources):
    """A service that was public before the upgrade leaves every catalog once its grant is gone."""
    sources.revoke(1, tenant_id="tenant")

    a = await service._load_installed_resource_catalog(tenant_id="tenant", user_id="a")
    b = await service._load_installed_resource_catalog(tenant_id="tenant", user_id="b")

    assert {r["candidate_ref"] for r in a} == {"tool:2"}
    assert {r["candidate_ref"] for r in b} == {"tool:3"}


async def test_denylist_excludes_visible_tool_before_retrieval(sources):
    from management.services.tool import configuration

    configuration.list_all_tools.return_value[0]["blocked_by_denylist"] = True
    a = await service._load_installed_resource_catalog(tenant_id="tenant", user_id="a")
    assert {row["candidate_ref"] for row in a} == {"tool:2"}


@pytest.mark.parametrize("lookup", ["role", "grant"])
async def test_permission_lookup_failure_never_uses_tenant_catalog(sources, mocker, lookup):
    """A failing role or grant lookup is raised for the catalog instead of answering with every service."""
    if lookup == "role":
        from management.services.mcp import service as mcp
        mocker.patch.object(mcp, "get_user_role_by_tenant", side_effect=RuntimeError("permissions unavailable"))
    else:
        sources.list_for_resources.side_effect = RuntimeError("permissions unavailable")
    with pytest.raises(RuntimeError, match="permissions unavailable"):
        await service._load_installed_resource_catalog(tenant_id="tenant", user_id="a")


async def test_repository_permission_failure_is_not_converted_to_public_scope(mocker):
    from management.services.repository.mcp import service as repository
    mocker.patch.object(repository, "_get_user_role", return_value="USER")
    mocker.patch.object(repository, "query_group_ids_by_user", side_effect=RuntimeError("groups unavailable"))
    listings = mocker.patch.object(repository, "get_mcp_market_records")
    with pytest.raises(RuntimeError, match="groups unavailable"):
        await repository.list_community_mcp_services(
            tenant_id="tenant", user_id="a", strict_permissions=True)
    listings.assert_not_called()


async def test_anonymous_discovery_is_rejected(sources):
    with pytest.raises(ValueError, match="authenticated"):
        await service._load_installed_resource_catalog(tenant_id="tenant", user_id="")


async def test_cached_batch_is_reauthorized_before_disclosure(mocker):
    scope = ResourceScope("tenant", "a", 1, "c", "r")
    candidate = {"candidate_ref": "tool:private", "resource_type": "tool", "source": "MCP_TOOL",
                 "name": "private", "description": "Private capability", "retrieval_score": .8,
                 "capability_evidence": "installed_declaration"}
    state = {"requirements": {"r1": {"query": "search", "installed": [candidate], "installable": []}},
             "batch": {"id": "b1", "requirements": ["r1"]}}
    mocker.patch.object(service, "_load_installed_resource_catalog", return_value=[])
    with pytest.raises(ResourceStateError, match="resource_evidence_changed"):
        await management_flow._authorized_batch_result(scope, state)


async def test_cached_batch_rejects_changed_alias_or_capability_text(mocker):
    from tools.nl2agent.resources import semantic_retrieval as semantic
    scope = ResourceScope("tenant", "a", 1, "c", "r")
    resource = {"candidate_ref": "tool:1", "resource_type": "tool", "source": "LOCAL_TOOL",
                "name": "search", "description": "Search", "installed": True, "descriptions": ["Old capability"]}
    candidate = shared_flow._candidate(resource, .8)
    state = {"requirements": {"r1": {"query": "search", "installed": [candidate], "installable": [],
        "resource_revisions": {"tool:1": semantic.resource_revision(resource)}}},
        "batch": {"id": "b1", "requirements": ["r1"]}}
    mocker.patch.object(service, "_load_installed_resource_catalog",
                      return_value=[{**resource, "descriptions": ["Changed capability"]}])
    with pytest.raises(ResourceStateError, match="resource_evidence_changed"):
        await management_flow._authorized_batch_result(scope, state)
