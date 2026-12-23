# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""D1 cases for SDK-owned main-Agent prompt assembly."""

from threading import Event
from types import SimpleNamespace

import pytest

from nexent.core.agents.context import ContextItemRenderer
from nexent.core.agents.context.models import normalize_context_inputs
from nexent.core.agents.contracts.config import AgentConfig, AgentVerificationConfig
from nexent.core.agents.cores.smolagents.agent import NexentAgent
from nexent.core.agents.cores.smolagents.prompt import (
    assemble_portable_prompt, with_builtin_tool_protocols, with_collaboration_tools,
)
from nexent.core.agents.prompt import AgentPromptBundle, AgentPromptComposer
from nexent.core.agents.prompt.policies import with_automation_tool_policy
from nexent.core.agents.resources.subagents import SubAgentDefinition
from nexent.core.prompts import load_prompt, render_prompt_text
from nexent.core.tools.create_scheduled_task_tool import CreateScheduledTaskProposalTool
from nexent.core.tools.parallel_executor import ParallelExecutorTool
from nexent.core.utils.observer import MessageObserver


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
        code = load_prompt(language, "cores/smolagents/chat")
        code["system_sections"]["planning_guidance"] = load_prompt(language, "agent/planning")["guidance"]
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
    from nexent.memory.length import AGENT_MEMORY_TARGET_CHARS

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
    assert by_id["system:memory_tool_policy"].content["text"] == render_prompt_text(
        load_prompt(language, "agent/memory_tool_policy")["policy"],
        {"max_chars": AGENT_MEMORY_TARGET_CHARS},
    )
    assert by_id["system:automation_tool_policy"].content["text"] == load_prompt(
        language, "agent/automation_tool_policy",
    )["policy"]
    assert by_id["system:memory_tool_policy"].metadata["authority"] == "platform"


@pytest.mark.parametrize("execution", [None, "Call the native proposal tool alone."])
def test_old_automation_policy_is_replaced_only_if_the_tool_is_visible(execution):
    composer = AgentPromptComposer(AgentPromptBundle.from_resource(role="manager", language="en"))
    items = composer.compose_context_inputs(language="en", enable_automation_tool_policy=True)
    old = next(item for item in items if item.id == "system:automation_tool_policy")
    legacy = old.model_copy(update={"content": {"text": "<code>print(legacy_proposal)</code>"}})

    projected = with_automation_tool_policy([legacy], "en", execution)

    assert legacy.content["text"] == "<code>print(legacy_proposal)</code>"
    if execution is None:
        assert projected == []
    else:
        [current] = projected
        assert current.id == old.id
        assert current.content["text"] == f'{old.content["text"]}\n\n{execution}'


def test_smolagents_builtin_guidance_preserves_the_default_system_prompt():
    proposal = CreateScheduledTaskProposalTool(create_proposal=None)
    parallel = ParallelExecutorTool()

    assert with_builtin_tool_protocols([], "en", [proposal, parallel]) == []
    assert "Remind me to check email" in proposal.description
    assert "parallel_executor(tasks=[(" in parallel.description
    assert "<code>" not in CreateScheduledTaskProposalTool.description
    assert "parallel_executor(tasks=[(" not in ParallelExecutorTool.description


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


@pytest.mark.parametrize("portable", [False, True], ids=["compatibility", "portable"])
def test_role_override_rejects_protocol_sections_from_the_wrong_bundle(portable):
    role, language = "manager", "en"
    common = load_prompt(language, "agent/common_system")
    role_prompt = load_prompt(language, "agent/agent_manager")
    template = {**common, **role_prompt}
    if portable:
        template["system_sections"]["execution_flow"] = "Core-specific instruction"
        expected = "system_sections are incomplete"
    else:
        code = load_prompt(language, "cores/smolagents/chat")
        code["system_sections"]["planning_guidance"] = load_prompt(language, "agent/planning")["guidance"]
        template["system_sections"].update(load_prompt(language, "agent/execution_environment"))
        template["system_sections"].update(code["system_sections"])
        template["final_answer"] = {"post_messages": "{{task}}"}
        expected = "final_answer is incomplete"

    with pytest.raises(ValueError, match=expected):
        AgentPromptBundle.from_resource(
            role=role, language=language, template_override=template, portable=portable,
        )


@pytest.mark.parametrize(("role", "language"), [("manager", "en"), ("managed", "zh")])
def test_smolagents_executes_portable_stage_configuration(mocker, role, language):
    composer = AgentPromptComposer(AgentPromptBundle.from_resource(role=role, language=language, portable=True))
    items = composer.compose_context_inputs(
        prompt="Keep the saved duty", language=language, is_manager=role == "manager",
        enable_planning=True, verification_enabled=True,
    )
    stage_templates = composer.portable_stage_templates()
    config = AgentConfig(
        name="portable", description="A configured Agent", model_name="fixture", tools=[],
        prompt_templates=stage_templates, context_items=items, enable_planning=True,
        verification_config=AgentVerificationConfig(enabled=True),
    )
    resources = NexentAgent(observer=MessageObserver(lang=language), model_config_list=[], stop_event=Event())
    mocker.patch.object(resources, "create_model")
    agent = resources.create_single_agent(config)
    sections = {item.id: item.content["text"] for item in agent.context_runtime.items}
    expected = load_prompt(language, "cores/smolagents/chat")

    assert agent.prompt_templates["final_answer"] == expected["final_answer"]
    assert agent.prompt_templates["managed_agent"] == {
        "task": stage_templates[f"{role}_agent"]["task"], "report": stage_templates[f"{role}_agent"]["report"],
    }
    assert sections["system:self_verification_guidance"] == expected["system_sections"]["self_verification_guidance"]
    assert load_prompt(language, "agent/planning")["guidance"] in sections["system:execution_flow"]
    assert "Keep the saved duty" in sections["system:duty"]
    assert "final_answer" not in config.prompt_templates
    assert "system:execution_flow" not in {item.id for item in items}


@pytest.mark.parametrize("language", ["en", "zh"])
@pytest.mark.parametrize("include_worker", [True, False])
def test_smolagents_renders_the_registered_collaboration_contract(language, include_worker):
    composer = AgentPromptComposer(AgentPromptBundle.from_resource(role="manager", language=language, portable=True))
    shared = composer.compose_context_inputs(
        language=language, worker_agents={
            "worker": {"description": "Internal review"}, "stale": {"description": "Stale worker"},
        },
        external_a2a_agents={"remote": {"name": "old_remote", "description": "Remote review"}},
        tools={"search": {"name": "search", "description": "Search"}},
    )
    worker = SubAgentDefinition("review_worker", "Internal review")
    remote = SimpleNamespace(
        name="a2a_agent_42", display_name="Remote reviewer", output_type="string",
        inputs={**worker.inputs, "additional_args": {"type": "object", "nullable": True}},
    )
    decorated = with_collaboration_tools(
        shared, language, {"worker": worker} if include_worker else {}, {"remote": remote}, include_example=True,
    )
    renderer = ContextItemRenderer()

    def rendered_text(items):
        return "\n".join(
            str(part["text"]) for message in renderer.render(normalize_context_inputs(items))
            for part in message["content"]
        )

    before, after = rendered_text(shared), rendered_text(decorated)
    assert "Task to execute." not in before
    assert after.count("Task to execute.") == (2 if include_worker else 1)
    assert "a2a_agent_42 (Remote reviewer)" in after
    assert "old_remote" not in after and "Stale worker" not in after and "additional_args" not in after
    assert after.count("result = ") == 1
    example_name = worker.name if include_worker else remote.name
    assert f"result = {example_name}(task=" in after
    assert "call_example" not in next(item for item in shared if item.id == "worker_agent:worker").content


@pytest.mark.parametrize(("mode", "templates"), [
    ("chat", {"system_prompt": "Explicit caller prompt"}),
    ("artifact", {"managed_agent": {"task": "{{task}}", "report": "{{final_answer}}"}}),
])
def test_smolagents_preserves_templates_outside_portable_chat(mode, templates):
    config = AgentConfig(
        name="custom", description="Explicit caller configuration", model_name="fixture", tools=[],
        response_mode=mode, prompt_templates=templates,
    )
    items = AgentPromptComposer(AgentPromptBundle.from_resource(
        role="managed", language="en", portable=True,
    )).compose_context_inputs(language="en", is_manager=False)

    actual, context = assemble_portable_prompt(config, items, "en")

    assert actual is config.prompt_templates
    assert context is items
