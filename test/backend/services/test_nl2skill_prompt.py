# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Regressions for localized skill-creator system context and output instructions."""

from threading import Event
from unittest.mock import MagicMock

import pytest

from contracts.agentos import PreparedSkillCreatorRun
from infrastructure.agentos_identity import ServicePrincipal
from nexent.core.agents.contracts.config import ModelConfig
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
from nexent.core.agents.cores.nl2skill_prompt import nl2skill_protocol
from nexent.core.agents.cores.smolagents.agent import NexentAgent
from nexent.core.agents.cores.smolagents.prompt import skill_creator_stage_templates
from nexent.core.prompts import load_prompt
from nexent.core.utils.observer import MessageObserver
from runtime.agentos import prepared_skill_creator as runtime
from runtime.agentos.prepared_skill_creator import create_nl2skill_agent_config
from runtime.agentos.prepared_skill_creator import get_nl2skill_prompt_template


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("targeted", [False, True])
def test_skill_creator_uses_only_localized_system_context(mocker, language, targeted):
    mocker.patch.object(runtime, "NEXENT_AGENT_CORE", "smolagents")
    draft = {
        "name": "report-builder", "description": "Create reports", "tags": [],
        "content": "Keep {{ customer_name }} and {% if enabled %} literally.",
    }
    prompt = get_nl2skill_prompt_template(
        language, existing_skill=draft, user_request="Update the report",
        target_files=["scripts/report.py"] if targeted else [],
    )["system_prompt"]
    config = create_nl2skill_agent_config(prompt, "selected-model")
    resources = NexentAgent(observer=MessageObserver(lang=language), model_config_list=[], stop_event=Event())
    mocker.patch.object(resources, "create_model", return_value=MagicMock())
    agent = resources.create_single_agent(config)
    context = agent.context_runtime.context_manager.prepare_run_context(
        memory=agent.memory, fallback_system_prompt=agent.system_prompt, items=agent.context_runtime.items,
    )
    system_texts = [
        part["text"] for message in context.item_messages if message["role"] == "system"
        for part in message["content"]
    ]

    protocol = load_prompt(language, "cores/shared/artifact")["termination"]
    assert protocol.count("<final_answer>") == protocol.count("</final_answer>") == 1
    assert "\n".join(system_texts).count(protocol) == 1
    assert "\n".join(system_texts).count(prompt) == 1
    assert "<skill_metadata>" in prompt
    assert config.prompt_templates is None
    assert config.instructions is None
    assert agent.prompt_templates["system_prompt"] == ""
    assert agent.enable_protocol_repair_retry is True
    assert "{{ customer_name }}" in system_texts[0]
    assert "{% if enabled %}" in system_texts[0]
    assert "You are an expert assistant who can solve any task using code blobs" not in system_texts[0]
    assert "create the requested file with controlled Python" not in "\n".join(system_texts)


def test_skill_protocol_requires_platform_creator_context():
    config = create_nl2skill_agent_config("body", "model")
    [item] = config.context_items
    assert nl2skill_protocol([], "zh") is None
    assert nl2skill_protocol([item.model_copy(update={"metadata": {"authority": "user"}})], "zh") is None
    assert nl2skill_protocol([item.model_copy(update={"id": "system:ordinary"})], "zh") is None


@pytest.mark.parametrize("prompt", ["", " \n\t"])
def test_skill_creator_rejects_empty_system_prompt(prompt):
    with pytest.raises(ValueError, match="system prompt must not be empty"):
        create_nl2skill_agent_config(prompt, "model")


@pytest.mark.parametrize("language", ["zh", "en"])
def test_skill_creator_output_contract_keeps_targeted_and_full_updates_separate(language):
    full = get_nl2skill_prompt_template(language, user_request="Create a report skill")
    targeted = get_nl2skill_prompt_template(
        language, user_request="Update the script", target_files=["scripts/report.py"],
    )

    for prompts in (full, targeted):
        for text in prompts.values():
            assert "<final_answer>" not in text
            assert "</final_answer>" not in text
        assert "<skill_metadata>" in prompts["system_prompt"]
        assert "<skill_metadata>" in prompts["user_prompt"]
        assert "<summary>" in prompts["system_prompt"]
        assert "<summary>" in prompts["user_prompt"]
        assert "the Agent must use Chinese format" not in prompts["system_prompt"]

    full_example = "### 单文件场景" if language == "zh" else "### Single-File Scenario"
    assert full_example in full["system_prompt"]
    assert full_example not in targeted["system_prompt"]
    assert '<file path="scripts/report.py">' in targeted["system_prompt"]
    only_skill = "只输出 `<skill>` 块" if language == "zh" else "output only the `<skill>` block"
    assert only_skill not in full["user_prompt"]


@pytest.mark.parametrize("language", ["zh", "en"])
def test_skill_creator_language_guidance_respects_requested_artifact_language(language):
    prompt = get_nl2skill_prompt_template(language)["system_prompt"]
    expected = (
        "用户明确指定产物语言时" if language == "zh"
        else "If the user explicitly requests an artifact language"
    )
    assert expected in prompt


def test_skill_creator_context_and_templates_are_request_scoped():
    first = create_nl2skill_agent_config("first system", "first model")
    second = create_nl2skill_agent_config("second system", "second model")
    stages = skill_creator_stage_templates()
    stages["final_answer"]["pre_messages"] = "changed"
    first.context_items[0].content["text"] = "changed"

    assert skill_creator_stage_templates()["final_answer"]["pre_messages"] == ""
    assert second.context_items[0].content["text"] == "second system"


@pytest.mark.parametrize("language", ["zh", "en"])
def test_skill_run_info_keeps_selected_language_system_prompt(mocker, language):
    mocker.patch.object(runtime, "_materialize_model", return_value=ModelConfig(
        cite_name="model", model_name="primary", api_key="test", url="https://provider.invalid",
    ))
    query = "Create a report skill"
    payload = PreparedSkillCreatorRun.model_validate({
        "mode": "nl2skill", "run_id": "a" * 32, "language": language,
        "input": {"query": query}, "model": {"model_id": 5, "alias": "model", "revision": "v1"},
        "input_budget": 8192, "context_window_tokens": 8192,
    })
    result = runtime.prepare_skill_creator_run(payload, ServicePrincipal("owner", "tenant"))
    expected = get_nl2skill_prompt_template(language, user_request=query)

    assert result.observer.lang == language
    assert result.query == expected["user_prompt"]
    assert result.agent_config.context_items[0].content["text"] == expected["system_prompt"]


@pytest.mark.parametrize("core", ["smolagents", "jiuwen"])
@pytest.mark.parametrize("platform_owned", [False, True], ids=["user-context", "platform-context"])
def test_skill_termination_is_only_injected_for_platform_creator(mocker, core, platform_owned):
    observer = MessageObserver(lang="zh")
    config = create_nl2skill_agent_config("Keep literal {{expression}}.", "test-model")
    config.prompt_templates = skill_creator_stage_templates()
    if not platform_owned:
        [item] = config.context_items
        config.context_items = [item.model_copy(update={"metadata": {"authority": "user"}})]

    if core == "jiuwen":
        adapter = JiuwenAdapter(AgentRunInfo(
            query="Generate the skill.", agent_config=config, observer=observer,
            stop_event=Event(), model_config_list=[],
        ))
        system_text = adapter._compile_context()
    else:
        resources = NexentAgent(observer=observer, model_config_list=[], stop_event=Event())
        mocker.patch.object(resources, "create_model")
        agent = resources.create_single_agent(config)
        system_text = "\n".join(
            item.content["text"] for item in agent.context_runtime.items if item.type.value == "system"
        )

    protocol = load_prompt("zh", "cores/shared/artifact")["termination"]
    assert system_text.count(protocol) == int(platform_owned)
    assert system_text.count("Keep literal {{expression}}.") == 1
