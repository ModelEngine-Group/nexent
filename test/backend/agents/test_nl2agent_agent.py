# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from jinja2 import UndefinedError
from nexent.core.agents.context import ContextItemInput, ContextManager, ContextManagerConfig
from nexent.core.tools.parallel_executor import ParallelExecutorTool
from pydantic import ValidationError
from smolagents import CodeAgent
from smolagents.memory import TaskStep

from agentos.identity import ServicePrincipal
from tools.nl2agent.draft.fields import AgentDraftFields
from management.services.agent.nl2agent.tools import (
    DISCOVER_REQUIREMENTS_NAME,
    VERIFY_REQUIREMENTS_NAME,
    SHOW_RESOURCE_CARD_NAME,
    READ_CONFIGURATION_NAME,
    SAVE_CONFIGURATION_NAME,
    READ_GENERATION_CONTEXT_NAME,
    NL2A_WRAPPER_NAME,
    RECOMMEND_RESOURCES_NAME,
    SAVE_AGENT_DRAFT_FIELDS_NAME,
    VALIDATE_AGENT_GENERATION_COMPLETE_NAME,
    SEARCH_INSTALLED_RESOURCES_NAME,
    SEARCH_UNINSTALLED_RESOURCES_NAME,
)
from contracts.nl2agent.resource_tools import (
    RecommendResourcesInput,
    RequirementClarificationPayload,
    ResourceCandidate,
    ResourceRequirement,
    SearchInstalledResourcesInput,
    build_nl2a_wrapper,
)
from runtime.agentos.creator.config import (
    build_nl2agent_system_prompt,
    create_nl2agent_agent_config,
)
from runtime.agentos.prepared.agent_creator import _callback_tools
from backend.tools.mcp.local import local_mcp_service


def test_current_wrapper_models_require_existing_agent_id():
    requirement = ResourceRequirement(
        requirement_id="source",
        query="Find reliable source material",
    )
    assert SearchInstalledResourcesInput(requirements=[requirement]).requirements
    candidate = ResourceCandidate(
        candidate_ref="tool:7",
        resource_type="tool",
        source="LOCAL_TOOL",
        name="search",
        requirement_ids=["source"],
        score=0.9,
    )
    assert RecommendResourcesInput(candidates=[candidate]).recommended_refs == []

    wrapped = build_nl2a_wrapper(
        subtype="requirement_clarification",
        agent_id=42,
        questions=[
            {
                "question_id": "output",
                "question_type": "single_choice",
                "title": "What should the Agent produce?",
                "required": True,
                "options": [{"option_id": "report", "label": "A report"}],
                "allow_other": True,
                "other_input_expanded": True,
            }
        ],
    )
    payload = json.loads(wrapped.split("<nl2a>", 1)[1].split("</nl2a>", 1)[0])
    clarification = RequirementClarificationPayload.model_validate(payload)
    assert clarification.agent_id == 42

    with pytest.raises(ValidationError):
        RequirementClarificationPayload(
            questions=[
                {
                    "question_id": "output",
                    "question_type": "text",
                    "title": "What should the Agent produce?",
                }
            ]
        )


def test_installed_resource_binding_wrapper_preserves_verified_contract():
    candidate = ResourceCandidate(
        candidate_ref="skill:12",
        resource_type="skill",
        source="INSTALLED_SKILL",
        name="daily_report",
        description="Create a daily report",
        requirement_ids=["report"],
        score=0.88,
    )
    wrapped = build_nl2a_wrapper(
        subtype="installed_resource_binding",
        agent_id=42,
        resource_result={
            "status": "success",
            "resources": [
                {
                    "candidate": candidate.model_dump(mode="json"),
                    "recommendation": "recommended",
                    "form_kind": "SKILL_CONFIG",
                    "config": [],
                }
            ],
        },
    )
    payload = json.loads(wrapped.split("<nl2a>", 1)[1].split("</nl2a>", 1)[0])

    assert payload["agent_id"] == 42
    assert payload["resources"][0]["candidate"]["candidate_ref"] == "skill:12"

    empty_wrapped = build_nl2a_wrapper(
        subtype="installed_resource_binding",
        agent_id=42,
        resource_result={"status": "success", "resources": []},
    )
    empty_payload = json.loads(empty_wrapped)
    assert empty_payload == {
        "status": "success",
        "subtype": "installed_resource_binding",
        "agent_id": 42,
        "binding_required": False,
        "resources": [],
    }
    assert "<nl2a>" not in empty_wrapped


@pytest.mark.parametrize("configured_steps, expected_steps", [(None, 15), (8, 15), (20, 20)])
def test_create_nl2agent_config_leaves_room_for_multi_step_verification(configured_steps, expected_steps):
    snapshot = None if configured_steps is None else {
        "agent_id": 42, "version_no": 0, "description": "Creator", "max_steps": configured_steps,
    }
    config = create_nl2agent_agent_config("zh", [], snapshot=snapshot)
    assert config.max_steps == expected_steps


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["zh", "en"])
async def test_create_nl2agent_agent_config_has_only_current_runtime_tools(language):
    """UT-BE-DPR-011: ephemeral agents use persisted parallel tool descriptions."""
    actor = ServicePrincipal("user", "tenant")
    tools = list(_callback_tools(SimpleNamespace(run_id="a" * 32, agent_id=42), actor))
    descriptions = {"parallel_executor": ("Parallel desc", "并行描述")}
    with patch(
        "runtime.agentos.creator.config.read_system_tool_descriptions",
        return_value=descriptions,
    ):
        config = create_nl2agent_agent_config(language, tools, tenant_id="tenant")
    assert all(tool.source == "langchain" for tool in config.tools[:-1])
    registered_tools = await local_mcp_service.get_tools()

    assert [tool.name for tool in config.tools] == [
        DISCOVER_REQUIREMENTS_NAME,
        VERIFY_REQUIREMENTS_NAME,
        SHOW_RESOURCE_CARD_NAME,
        READ_CONFIGURATION_NAME,
        SAVE_CONFIGURATION_NAME,
        READ_GENERATION_CONTEXT_NAME,
        SEARCH_INSTALLED_RESOURCES_NAME,
        SEARCH_UNINSTALLED_RESOURCES_NAME,
        RECOMMEND_RESOURCES_NAME,
        SAVE_AGENT_DRAFT_FIELDS_NAME,
        VALIDATE_AGENT_GENERATION_COMPLETE_NAME,
        NL2A_WRAPPER_NAME,
        ParallelExecutorTool.name,
    ]
    assert [tool.description for tool in config.tools[:-1]] == [
        registered_tools[tool.name].description for tool in config.tools[:-1]
    ]
    assert config.tools[-1].description == "Parallel desc"
    assert config.tools[-1].description_zh == "并行描述"
    inputs_by_tool = {tool.name: json.loads(tool.inputs) for tool in config.tools}
    assert inputs_by_tool[SEARCH_INSTALLED_RESOURCES_NAME]["agent_id"] == "int"
    assert inputs_by_tool[SEARCH_UNINSTALLED_RESOURCES_NAME]["agent_id"] == "int"
    assert inputs_by_tool[RECOMMEND_RESOURCES_NAME]["agent_id"] == "int"
    assert "agent_id" not in inputs_by_tool[DISCOVER_REQUIREMENTS_NAME]
    assert "agent_id" not in inputs_by_tool[SAVE_CONFIGURATION_NAME]
    save_inputs = inputs_by_tool[SAVE_AGENT_DRAFT_FIELDS_NAME]
    assert save_inputs["agent_id"] == "int"
    assert set(save_inputs["fields"]) == {
        "enable_protocol_repair_retry",
        "name",
        "description",
        "prompt",
        "greeting_message",
        "example_questions",
    }
    assert inputs_by_tool[VALIDATE_AGENT_GENERATION_COMPLETE_NAME] == {}
    assert set(inputs_by_tool[NL2A_WRAPPER_NAME]) == {
        "subtype",
        "agent_id",
        "resource_result",
        "questions",
    }
    assert config.instructions is None
    assert len(config.context_items) == 1
    prompt_context = config.context_items[0]
    assert prompt_context.id == "system:nl2agent_prompt"
    assert prompt_context.type.value == "system"
    assert prompt_context.source == ("prompt:nl2agent",)
    assert prompt_context.priority == 100
    assert prompt_context.metadata == {
        "authority": "platform",
        "layout_order": -1,
        "creator_tools": {"save_tool_name": SAVE_AGENT_DRAFT_FIELDS_NAME, "wrapper_name": NL2A_WRAPPER_NAME},
    }
    assert prompt_context.content["text"] == build_nl2agent_system_prompt(language)


def test_nl2agent_explicit_system_context_reaches_final_model_messages():
    config = create_nl2agent_agent_config("zh", [])
    runtime_agent = CodeAgent(
        tools=[],
        model=MagicMock(),
        instructions=config.instructions,
    )
    verified_state = ContextItemInput(
        id="system:nl2agent_bound_resources",
        type="system",
        content={"text": "Verified database binding facts: agent_id=42"},
        metadata={"authority": "tenant"},
    )
    manager = ContextManager(ContextManagerConfig(token_threshold=100000))

    run_context = manager.prepare_run_context(
        memory=runtime_agent.memory,
        fallback_system_prompt=runtime_agent.system_prompt,
        items=[*config.context_items, verified_state],
    )
    runtime_agent.memory.steps.append(TaskStep(task="配置这个草稿"))
    final_context = manager.assemble_final_context(
        model=None,
        memory=runtime_agent.memory,
        current_run_start_idx=0,
        run_context=run_context,
    )
    message_texts = [
        "".join(
            part.get("text", "")
            for part in message["content"]
            if isinstance(part, dict)
        )
        for message in final_context.messages
    ]

    assert [item.id for item in run_context.items] == [
        "system:nl2agent_prompt",
        "system:nl2agent_bound_resources",
    ]
    assert all(item.id != "system:fallback" for item in run_context.items)
    assert [message["role"] for message in final_context.messages] == [
        "system",
        "system",
        "user",
    ]
    assert "### 核心职责" in message_texts[0]
    assert "当 `description` 缺失、为空字符串或只包含空白时，该草稿是“空描述草稿”" in message_texts[0]
    assert message_texts[1] == "Verified database binding facts: agent_id=42"
    assert message_texts[2] == "配置这个草稿"


def test_agent_draft_fields_rejects_removed_business_description():
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        AgentDraftFields(
            description="Research help",
            business_description="Verify and summarize sources",
        )
