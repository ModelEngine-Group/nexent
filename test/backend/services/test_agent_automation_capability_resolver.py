# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from tools.automation import capabilities as automation_capabilities

from types import SimpleNamespace

import pytest

from management.services.automation import capabilities as capability_resolver
from contracts.agent.automation import CapabilityBinding, CapabilityResolution, CapabilityType


def test_binding_helpers_preserve_runtime_identity_and_metadata():
    knowledge_tool = SimpleNamespace(
        class_name="KnowledgeBaseSearchTool",
        name=None,
        params={"index_names": ["kb-a", "kb-b"]},
        metadata={"index_name_to_display_map": {"kb-a": "产品知识"}},
    )
    regular_tool = SimpleNamespace(
        class_name="WebSearchTool",
        name="web_search",
        description="Search the public web",
        metadata=None,
    )

    knowledge = automation_capabilities._tool_binding(knowledge_tool)
    tool = automation_capabilities._tool_binding(regular_tool)
    skill = automation_capabilities._skill_binding({"name": "report", "description": "Write reports"})
    managed = automation_capabilities._agent_binding(
        SimpleNamespace(agent_id=9, description=None),
        CapabilityType.WORKER_AGENT,
    )

    assert knowledge.type == CapabilityType.KNOWLEDGE_BASE
    assert knowledge.name == "kb-a,kb-b"
    assert knowledge.display_name == "产品知识, kb-b"
    assert knowledge.binding_ref == "tool:KnowledgeBaseSearchTool:index:kb-a,kb-b"
    assert tool.binding_ref == "tool:web_search"
    assert tool.reason == "Search the public web"
    assert skill.binding_ref == "skill:report"
    assert managed.name == "9"
    assert automation_capabilities._safe_text("ABC", None) == "abc "
    assert automation_capabilities._flatten_bindings([tool]) == {"tool:web_search": tool}


def test_assessment_collects_all_configured_sources():
    agent_config = SimpleNamespace(
        name="weather-agent",
        description="Weather and knowledge assistant",
        tools=[
            SimpleNamespace(
                class_name="WebSearchTool",
                name="web_search",
                description="联网搜索",
                metadata={},
            ),
            SimpleNamespace(
                class_name="KnowledgeBaseSearchTool",
                name="knowledge",
                params={"index_names": ["project"]},
                metadata={"index_name_to_display_map": {"project": "项目资料"}},
            ),
        ],
        context_components=[
            SimpleNamespace(
                component_type="skills",
                skills=[{"name": "context-skill", "description": "Context skill"}],
            ),
            SimpleNamespace(component_type="memory", skills=[]),
        ],
        worker_agents=[SimpleNamespace(name="researcher", description="Research agent")],
        external_a2a_agents=[SimpleNamespace(name="external", description="External agent")],
    )
    resolution = automation_capabilities.assess_capabilities(
        agent_config, [{"name": "enabled-skill", "description": "Enabled skill"}],
        "联网搜索项目资料", agent_id=7, version_no=3,
        agent_display_name="天气助手",
    )
    assert resolution.executable is True
    assert resolution.missing_capabilities == []
    assert {binding.type for binding in resolution.matched_capabilities} == {
        CapabilityType.TOOL,
        CapabilityType.KNOWLEDGE_BASE,
        CapabilityType.SKILL,
        CapabilityType.WORKER_AGENT,
        CapabilityType.EXTERNAL_A2A_AGENT,
    }
    assert resolution.agent_snapshot == {
        "agent_id": 7,
        "version_no": 3,
        "name": "weather-agent",
        "display_name": "天气助手",
        "description": "Weather and knowledge assistant",
        "tools_count": 2,
        "skills_count": 2,
        "managed_agents_count": 1,
        "external_a2a_agents_count": 1,
        "agent_deleted": False,
    }


def test_assessment_reports_missing_requirements_without_skills():
    agent_config = SimpleNamespace(
        name="plain-agent",
        description="",
        tools=[],
        context_components=[],
        worker_agents=[],
        external_a2a_agents=[],
    )

    resolution = automation_capabilities.assess_capabilities(
        agent_config, [], "搜索知识库资料", agent_id=8, version_no=0,
        agent_display_name=None,
    )
    assert resolution.executable is False
    assert [item["name"] for item in resolution.missing_capabilities] == [
        "web_search",
        "knowledge_base",
    ]
    assert resolution.matched_capabilities == []
    assert resolution.agent_snapshot["display_name"] == "plain-agent"


@pytest.mark.asyncio
async def test_validate_bindings_available_returns_stale_bindings(monkeypatch):
    available = CapabilityBinding(
        type=CapabilityType.TOOL,
        name="web_search",
        display_name="web_search",
        binding_ref="tool:web_search",
    )
    resolution = CapabilityResolution(
        matched_capabilities=[available],
        agent_snapshot={"agent_id": 1},
        executable=True,
    )

    async def fake_resolve(*args, **kwargs):
        return resolution

    monkeypatch.setattr(capability_resolver, "resolve_agent_capabilities", fake_resolve)

    stale = {"binding_ref": "tool:removed", "name": "removed"}
    result = await capability_resolver.validate_bindings_available(
        1,
        "tenant",
        "user",
        "search",
        [available.model_dump(mode="json"), stale, {"name": "legacy-without-ref"}],
    )

    assert result["available"] is False
    assert result["unavailable_bindings"] == [stale]
    assert result["resolution"]["executable"] is True


def test_knowledge_tool_without_readable_indexes_cannot_satisfy_a_knowledge_requirement():
    knowledge = SimpleNamespace(
        class_name="KnowledgeBaseSearchTool",
        name="knowledge_base_search",
        params={"index_names": ["configured"]},
        metadata={"allowed_index_names": []},
    )
    resolution = automation_capabilities.assess_capabilities(
        SimpleNamespace(tools=[knowledge]), [], "查找知识库", agent_id=7, version_no=5, agent_display_name=None,
    )
    assert not resolution.executable
    assert [item["name"] for item in resolution.missing_capabilities] == ["knowledge_base"]
