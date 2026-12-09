# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Focused qualification and binding tests for trusted official Skill suggestions."""

import pytest

from contracts.constants import environment
from infrastructure.nl2agent_binding_facts import verified_binding_facts
from infrastructure.nl2agent_catalog import build_creator_catalog, recommendation_catalogs
from infrastructure.official_skill_rollout import shared_write_enabled


TOOL = {
    "tool_id": 7, "name": "tavily_search", "source": "local", "is_available": True,
    "description": "Search the public web with Tavily",
    "params": [{"name": "tavily_api_key", "type": "string", "optional": False}],
    "inputs": {"query": {"type": "string"}},
}
OFFICIAL = {
    "skill_id": 15, "name": "search-web-tavily_1", "source": "official",
    "official_package": {"name": "search-web-tavily", "sha256": "a" * 64},
    "official_manifest_available": True, "tool_ids": [7],
}
ARCHIVE = {
    "candidate_ref": "nexent_official_skill:search-web-tavily", "source": "NEXENT_OFFICIAL_SKILL",
    "name": "search-web-tavily", "declared_tool_name": "tavily_search",
}
TENANT = "fixture-tenant"


@pytest.fixture(autouse=True)
def opted_in(monkeypatch):
    scope = f"{TENANT}/search-web-tavily"
    monkeypatch.setattr(environment, "OFFICIAL_SKILL_SHARED_WRITE_SCOPE", scope)
    monkeypatch.setattr(environment, "OFFICIAL_SKILL_RECOMMENDATION_SCOPE", scope)


def project(tools, skills):
    return build_creator_catalog(tools, skills, set(), policy=None, enable_aidp=False)


def refs(rows):
    return {row["candidate_ref"] for row in rows}


@pytest.mark.parametrize("invalid", [
    {"official_package": None}, {"official_manifest_available": False}, {"tool_ids": [7, 8]}, {"tool_ids": []},
])
def test_unverified_or_unavailable_skill_never_suppresses_local_tool(invalid):
    offered, _ = recommendation_catalogs(project([TOOL], [{**OFFICIAL, **invalid}]), [], tenant_id=TENANT)
    assert "tool:7" in refs(offered)
    assert all(row.get("paired_tool_ref") is None for row in offered)


def test_installable_candidate_uses_unique_available_local_tool():
    other_local = {**TOOL, "tool_id": 8, "name": "independent_search"}
    mcp = {**TOOL, "tool_id": 9, "source": "mcp", "usage": "fixture"}
    installed = build_creator_catalog([TOOL, other_local, mcp], [], {"fixture"}, policy=None, enable_aidp=False)
    preferred, installable = recommendation_catalogs(installed, [ARCHIVE], tenant_id=TENANT)
    assert refs(preferred) == {"tool:8", "tool:9"}
    assert refs(installable) == {ARCHIVE["candidate_ref"]}
    assert "tavily_search" in installable[0]["names"]
    duplicate = project([TOOL, {**TOOL, "tool_id": 10}], [])
    preferred, installable = recommendation_catalogs(duplicate, [ARCHIVE], tenant_id=TENANT)
    assert refs(preferred) == {"tool:7", "tool:10"}
    assert installable == []


def test_binding_readiness_follows_the_paired_tool_and_keeps_independent_facts():
    catalog = project([TOOL], [OFFICIAL])
    saved_tool = {"tool_id": 7, "params": {"tavily_api_key": "fixture-key"}}
    saved_skill = {"skill_id": 15, "uses_shared_tool_config": True, "config_values": {}}
    independent = verified_binding_facts(catalog, [saved_tool], [])
    assert [item["resource_type"] for item in independent] == ["tool"]
    preferred, _ = recommendation_catalogs(catalog, [ARCHIVE], tenant_id=TENANT, ready_refs={"tool:7"})
    assert refs(preferred) == {"tool:7"}
    bound = verified_binding_facts(catalog, [saved_tool], [saved_skill])
    assert [item["resource_type"] for item in bound] == ["skill"]
    assert bound[0]["runtime_inputs"][0]["name"] == "query"
    assert "fixture-key" not in str(bound)
    missing = {"tool_id": 7, "params": {}}
    assert verified_binding_facts(catalog, [missing], [saved_skill]) == []
    assert verified_binding_facts(catalog, [], [{**saved_skill, "config_values": saved_tool["params"]}]) == []


def test_recommendation_rollout_keeps_local_tools_and_uses_the_trusted_package_name(monkeypatch):
    installed = project([TOOL], [OFFICIAL])
    preferred, _ = recommendation_catalogs(installed, [], tenant_id=TENANT)
    assert refs(preferred) == {"skill:15"}
    foreign, archives = recommendation_catalogs(installed, [ARCHIVE], tenant_id="elsewhere")
    assert refs(foreign) == {"tool:7"} and archives == []

    monkeypatch.setattr(environment, "OFFICIAL_SKILL_RECOMMENDATION_SCOPE", f"{TENANT}/search-web-exa")
    visible, archives = recommendation_catalogs(installed, [], tenant_id=TENANT)
    assert refs(visible) == {"skill:15", "tool:7"} and archives == []
    without_install, archives = recommendation_catalogs(project([TOOL], []), [ARCHIVE], tenant_id=TENANT)
    assert refs(without_install) == {"tool:7"} and refs(archives) == {ARCHIVE["candidate_ref"]}


@pytest.mark.parametrize(("scope", "tenant", "package", "allowed"), [
    ("", TENANT, "search-web-tavily", False),
    ("another-tenant/*, fixture-tenant/search-web-tavily", TENANT, "search-web-tavily", True),
    ("fixture-tenant/*", TENANT, "search-web-exa", True),
    ("fixture-tenant/search-web-tavily", TENANT, "search-web-tavily_1", False),
    ("*,another-tenant/*", TENANT, "search-web-tavily", False),
    ("*", "all-other-tenants", "search-web-tavily", True),
    ("*", "", "search-web-tavily", False),
    ("*", TENANT, None, False),
])
def test_shared_write_rollout_requires_an_explicit_tenant_and_canonical_package(monkeypatch, scope, tenant, package, allowed):
    monkeypatch.setattr(environment, "OFFICIAL_SKILL_SHARED_WRITE_SCOPE", scope)
    assert shared_write_enabled(tenant, package) is allowed
