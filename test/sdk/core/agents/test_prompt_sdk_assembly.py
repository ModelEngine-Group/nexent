# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""D1 cases for SDK-owned main-Agent prompt assembly."""

import pytest

from nexent.core.agents.prompt import AgentPromptBundle, AgentPromptComposer
from nexent.core.prompts import load_prompt


@pytest.mark.parametrize(
    "language,role",
    [(language, role) for language in ("zh", "en") for role in ("manager", "managed")],
)
@pytest.mark.parametrize("portable", [False, True], ids=["compatibility", "portable"])
def test_ut_sdk_fps_025_role_resource_factory_and_override(language, role, portable):
    """UT-SDK-FPS-025: SDK assembles and validates the selected role and protocol."""
    resource = "agent/agent_manager" if role == "manager" else "agent/agent_worker"
    expected = {**load_prompt(language, "agent/common_system"), **load_prompt(language, resource)}
    if not portable:
        code = load_prompt(language, "core/smolagents")
        expected["system_sections"].update(load_prompt(language, "agent/execution_environment"))
        expected["system_sections"].update(code["system_sections"])
        if role == "managed":
            expected["system_sections"].update(code["worker_sections"])
        expected["final_answer"] = code["final_answer"]

    bundle = AgentPromptBundle.from_resource(role=role, language=language, portable=portable)
    assert bundle.template == expected
    assert AgentPromptBundle.from_resource(
        role=role, language=language, template_override=expected, portable=portable,
    ).digest == bundle.digest


@pytest.mark.parametrize("language", ["zh", "en"])
def test_ut_sdk_fps_026_tool_policies_follow_explicit_flags(language):
    """UT-SDK-FPS-026: SDK does not infer policy activation from tool names."""
    composer = AgentPromptComposer(AgentPromptBundle.from_resource(role="manager", language=language))
    disabled = composer.compose_context_inputs(language=language, tools={
        "store_memory": {"description": "available"},
        "create_scheduled_task_proposal": {"description": "available"},
    })
    assert not any(item.id.endswith("_tool_policy") for item in disabled)

    enabled = composer.compose_context_inputs(
        language=language, enable_memory_tool_policy=True, enable_automation_tool_policy=True,
    )
    by_id = {item.id: item for item in enabled}
    assert by_id["system:memory_tool_policy"].content["text"] == load_prompt(
        language, "agent/memory_tool_policy",
    )["policy"]
    assert by_id["system:automation_tool_policy"].content["text"] == load_prompt(
        language, "agent/automation_tool_policy",
    )["policy"]
    assert by_id["system:memory_tool_policy"].metadata["authority"] == "platform"


@pytest.mark.parametrize("language", ["zh", "en"])
def test_ut_sdk_fps_027_structured_knowledge_scope_and_summaries(language):
    """UT-SDK-FPS-027: SDK renders only supplied authorized knowledge data."""
    composer = AgentPromptComposer(AgentPromptBundle.from_resource(role="manager", language=language))
    items = composer.compose_context_inputs(
        language=language,
        knowledge_scope={
            "local_capable": True, "aidp_capable": False,
            "local_disabled": False, "aidp_disabled": False,
            "local_display_names": ["Allowed KB"], "aidp_display_names": [],
        },
        knowledge_base_summaries=[{
            "index_name": "allowed-index", "display_name": "Allowed KB", "summary": "Facts",
        }],
    )
    by_id = {item.id: item for item in items}
    assert by_id["system:knowledge_scope_policy"].content["text"] == load_prompt(
        language, "agent/knowledge_scope",
    )["policy"]
    assert "Allowed KB" in by_id["knowledge_scope:resources"].content["text"]
    assert "Facts" in by_id["knowledge_base:summary"].content["text"]
    assert by_id["knowledge_scope:resources"].content["role"] == "system"
    assert by_id["knowledge_base:summary"].content["role"] == "system"
    assert by_id["knowledge_base:summary"].source == ("knowledge_base:allowed-index",)

    empty = composer.compose_context_inputs(language=language, knowledge_scope={
        "local_capable": False, "aidp_capable": False,
        "local_disabled": False, "aidp_disabled": False,
        "local_display_names": [], "aidp_display_names": [],
    })
    resource = next(item for item in empty if item.id == "knowledge_scope:resources")
    assert load_prompt(language, "agent/knowledge_scope")["resources"]["no_capability"] in resource.content["text"]

    both = composer.compose_context_inputs(language=language, knowledge_scope={
        "local_capable": True, "aidp_capable": True,
        "local_disabled": False, "aidp_disabled": False,
        "local_display_names": ["Local KB"], "aidp_display_names": ["AIDP KB"],
    })
    both_text = next(item for item in both if item.id == "knowledge_scope:resources").content["text"]
    labels = load_prompt(language, "agent/knowledge_scope")["resources"]
    assert labels["local_heading"] in both_text and labels["aidp_heading"] in both_text
    assert "1. Local KB" in both_text and "1. AIDP KB" in both_text

    no_indexes = composer.compose_context_inputs(language=language, knowledge_base_no_indexes=True)
    summary = next(item for item in no_indexes if item.id == "knowledge_base:summary")
    assert labels["no_indexes"] in summary.content["text"]


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("role", ["manager", "managed"])
def test_all_instruction_modules_and_knowledge_are_merged_into_system(language, role):
    from nexent.core.agents.context.models import ContextItem
    from nexent.core.agents.context.rendering import ContextItemRenderer
    from nexent.core.models.message_utils import merge_system_messages

    composer = AgentPromptComposer(AgentPromptBundle.from_resource(role=role, language=language))
    inputs = composer.compose_context_inputs(
        language=language, is_manager=role == "manager", prompt="Test duty\nTest constraint\nTest example",
        enable_planning=True, verification_enabled=True, sandbox_workspace_enabled=True,
        enable_memory_tool_policy=True, enable_automation_tool_policy=True,
        tools={"search": {"name": "search", "description": "Search documents"}},
        skills=[{"name": "test-skill", "description": "Test skill"}],
        memory_list=[{"memory": "Remembered user preference", "memory_level": "user"}],
        worker_agents={"worker": {"name": "worker", "description": "Test worker", "tools": []}},
        external_a2a_agents={"remote": {"agent_id": "remote", "name": "remote", "description": "Test remote"}},
        knowledge_scope={
            "local_capable": True, "aidp_capable": False,
            "local_disabled": False, "aidp_disabled": False,
            "local_display_names": ["Allowed KB"], "aidp_display_names": [],
        },
        knowledge_base_summaries=[{
            "index_name": "allowed-index", "display_name": "Allowed KB", "summary": "Knowledge facts",
        }],
    )
    renderer = ContextItemRenderer()
    items = [ContextItem.from_input(value) for value in inputs]
    rendered = renderer.render(items)
    for item in items:
        if item.type.value == "memory":
            assert renderer.render([item])[0]["role"] == "user"
        else:
            assert all(message["role"] == "system" for message in renderer.render([item])), item.id
    request = {"role": "user", "content": [{"type": "text", "text": "Actual user request"}]}
    merged = merge_system_messages([*rendered, request])
    systems = [message for message in merged if message["role"] == "system"]
    assert len(systems) == 1
    assert len(systems[0]["content"]) == 1
    text = systems[0]["content"][0]["text"]
    for item in items:
        if item.id in {"knowledge_base:summary", "knowledge_scope:resources"}:
            assert item.content["text"] in text
            assert item.metadata["authority"] == "retrieved"
    assert "Knowledge facts" in text and "Allowed KB" in text
    assert "Actual user request" not in text
    assert "Remembered user preference" not in text
    assert merged[-1] == request
