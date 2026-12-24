# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Assert the published Agent's actual requests, tool action and answer on both cores."""

import asyncio
import json
import threading
from contextlib import nullcontext
from unittest.mock import Mock

import pytest
from smolagents import Tool
from sqlalchemy import insert

import nexent.core.tools as tool_catalog
from nexent.core.agents.orchestration.core_policy import apply_agent_core_policy
from nexent.core.agents.orchestration.builtin_tools import build_automation_proposal_tool, build_parallel_executor_tool_config
from jiuwen_bridge_fixture import profile_for, provider
from jiuwen_bridge_runtime import stop_infrastructure
from jiuwen_context_runtime import context_database
from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.agent_snapshot_records import search_agent_info_by_agent_id
from nexent.core.agents.prompt.context_inputs import build_context_inputs
from nexent.core.agents.prompt.selection import load_agent_prompt_bundle
from nexent.core.agents.contracts.config import AgentConfig, ModelConfig, ToolConfig
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.cores.smolagents import agent as smolagents_runtime
from nexent.core.agents.orchestration.entry import agent_run
from nexent.core.agents.prompt import AgentPromptComposer
from nexent.core.prompts import load_prompt
from nexent.core.utils.observer import MessageObserver


pytestmark = [pytest.mark.case_id("AGENT-CORE-PROMPTS-D3-001"), pytest.mark.stage("D3")]
BUSINESS = "Return a JSON object containing only the numeric total."
MANUAL = "The business payload documentation contains \x60<code>value</code>\x60."
SOURCE = BUSINESS + "\n" + MANUAL
TENANT = "spike-tenant"
MODES = (("smolagents", "code"), ("jiuwen", "native"), ("jiuwen", "text"))


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    stop_infrastructure()


@pytest.fixture
def published(monkeypatch):
    with context_database(monkeypatch) as engine:
        with engine.begin() as connection:
            connection.execute(insert(AgentInfo).values(
                agent_id=42, version_no=1, name="portable_fixture", description="Fixture",
                tenant_id=TENANT, current_version_no=1, created_by="owner", prompt=SOURCE,
            ))
        snapshot = search_agent_info_by_agent_id(42, TENANT, 1)
        assert snapshot["prompt"] == SOURCE
        yield snapshot
        assert search_agent_info_by_agent_id(42, TENANT, 1) == snapshot


async def run_published(monkeypatch, row, core, mode, language, manager, *, scenario="portable", proposal=None):
    async with provider(scenario, mode, scheduled_proposal=proposal) as (url, state):
        class FixtureAddTool(Tool):
            name = "add"
            description = "Add two authorized integers"
            inputs = {
                "a": {"type": "integer", "description": "First value"},
                "b": {"type": "integer", "description": "Second value"},
            }
            output_type = "integer"

            def forward(self, a: int, b: int) -> int:
                state["tool_calls"].append((a, b))
                return a + b

        monkeypatch.setattr(tool_catalog, "FixtureAddTool", FixtureAddTool, raising=False)
        monkeypatch.setattr(smolagents_runtime, "FixtureAddTool", FixtureAddTool, raising=False)
        monitoring = Mock()
        monitoring.trace_llm_request.side_effect = lambda *args, **kwargs: nullcontext(None)
        monkeypatch.setattr("nexent.core.model_service.service.get_monitoring_manager", lambda: monitoring)
        bundle = load_agent_prompt_bundle(language=language, is_manager=manager, portable=True)
        tool = ToolConfig(name="add", class_name="FixtureAddTool", source="local", params={},
                          description=FixtureAddTool.description, inputs=json.dumps(FixtureAddTool.inputs))
        tools = [tool]
        if proposal:
            def create_proposal(request_text):
                state["tool_calls"].append(request_text)
                return {"status": "proposal_ready", "proposal": {"proposal_id": 42}, "user_message": proposal[1]}

            proposal_tool = build_automation_proposal_tool(create_proposal)
            if core == "jiuwen":
                # Simulate a previously saved tool configuration with obsolete protocol guidance.
                legacy = "Wrap the result in <final_answer>legacy</final_answer>."
                proposal_tool = proposal_tool.model_copy(update={"description": legacy, "description_zh": legacy})
            tools.extend((proposal_tool, build_parallel_executor_tool_config(120)))
        context = build_context_inputs(
            prompt=row["prompt"], is_manager=manager, language=language,
            tools={tool.name: tool for tool in tools}, prompt_bundle=bundle,
            enable_automation_tool_policy=proposal is not None,
        )
        assert not any(item.id in {"system:execution_flow", "system:code_norms"} for item in context)
        config = apply_agent_core_policy(AgentConfig(
            agent_id=row["agent_id"], version_no=row["version_no"], name=row["name"],
            description=row["description"], model_name="fixture", max_steps=3,
            tools=tools, prompt_templates=AgentPromptComposer(bundle).portable_stage_templates(),
            context_items=context, provide_run_summary=False,
        ), core)
        profile = profile_for(url, "native" if mode == "native" else "text")
        info = AgentRunInfo(
            tenant_id=TENANT, stop_event=threading.Event(), observer=MessageObserver(lang=language),
            query=proposal[0] if proposal else "Compute 2 plus 3 with the authorized tool.", agent_config=config,
            model_config_list=[ModelConfig(
                cite_name="fixture", model_name=profile.identity.request_model_id,
                url=profile.connection.base_url, api_key="fixture-only", resolved_profile=profile,
                temperature=None, top_p=None,
            )],
        )
        output = [json.loads(event) async for event in agent_run(info)]
    assert not state["server_errors"]
    assert info.thread_future.done()
    return state, output


def public_answer(output):
    answers = [event for event in output if event.get("type") == "final_answer"]
    deltas = "".join(event["content"] for event in answers if event.get("answer_phase") == "delta")
    return deltas or next((event["content"] for event in reversed(answers) if event["content"]), "")


@pytest.mark.parametrize("language", ["en", "zh"])
@pytest.mark.parametrize("manager", [False, True], ids=["worker", "manager"])
def test_published_revision_runs_on_both_cores_without_writes(monkeypatch, published, language, manager):
    shared = load_prompt(language, "agent/common_system")["system_sections"]
    role_instruction = load_prompt(language, "agent/agent_manager")["manager_agent"]["orchestration"]
    jiuwen = load_prompt(language, "cores/jiuwen/chat")
    for core, mode in MODES:
        state, output = asyncio.run(run_published(monkeypatch, published, core, mode, language, manager))
        assert state["tool_calls"] == [(2, 3)], output
        assert len(state["requests"]) == 2
        for request in state["requests"]:
            assert "unapproved_tool" not in json.dumps(request)
        body = state["requests"][0]
        system = "\n".join(str(msg["content"]) for msg in body["messages"] if msg["role"] == "system")
        assert system.count(BUSINESS) == system.count(MANUAL) == system.count(shared["outline_identity"]) == 1
        assert "create_scheduled_task_proposal" not in system
        assert (role_instruction in system) is manager
        if mode == "code":
            final_guidance = load_prompt(language, "cores/smolagents/chat")["system_sections"]["final_answer_guidance"]
            assert system.count(final_guidance) == 1
        else:
            assert system.count(jiuwen[mode]) == 1
            assert jiuwen["parallel"] not in system
            assert shared["available_resources_header"] not in system
            assert "upload_to_s3" not in system and "reference_mark" not in system
            assert "<final_answer>" not in system
        if mode == "native":
            assert {tool["function"]["name"] for tool in body["tools"]} >= {"add"}
            assert "<code>...</code>" not in system
        assert public_answer(output) == '{"total":5}', (core, mode, output)


def test_unregistered_native_tool_is_not_executed(monkeypatch, published):
    state, output = asyncio.run(run_published(
        monkeypatch, published, "jiuwen", "native", "en", False, scenario="portable_unauthorized",
    ))
    assert state["requests"]
    assert all("unapproved_tool" not in json.dumps(body.get("tools", [])) for body in state["requests"])
    assert not state["tool_calls"]
    assert not public_answer(output)
    [terminal] = [json.loads(event["content"]) for event in output if event.get("type") == "run_terminal"]
    assert terminal["status"] == "failed"
    assert terminal["end_reason"] == "JIUWEN_UNAUTHORIZED_TOOL"
    assert terminal["final_content"] == ""


@pytest.mark.parametrize(("language", "request_text", "question"), [
    ("en", "Every Monday at nine, remind me to check the schedule.", "Create this scheduled task?"),
    ("zh", "每周一上午九点提醒我查看日程。", "要创建这个定时任务吗？"),
])
def test_scheduled_proposal_matches_the_model_protocol(monkeypatch, published, language, request_text, question):
    shared = load_prompt(language, "agent/automation_tool_policy")["policy"]
    jiuwen = load_prompt(language, "cores/jiuwen/chat")
    smolagents = load_prompt(language, "cores/smolagents/chat")["builtin_tools"]
    for core, mode in MODES:
        state, output = asyncio.run(run_published(
            monkeypatch, published, core, mode, language, True, proposal=(request_text, question),
        ))
        assert state["tool_calls"] == [request_text], output
        assert public_answer(output) == question
        assert any(event["type"] == "automation_proposal" for event in output)
        assert len(state["requests"]) == 2
        body = state["requests"][0]
        system = "\n".join(str(msg["content"]) for msg in body["messages"] if msg["role"] == "system")
        assert system.count(shared) == 1
        if core == "jiuwen":
            for request in state["requests"]:
                wire = json.dumps([request["messages"], request.get("tools")], ensure_ascii=False)
                assert "<final_answer>" not in wire and "</final_answer>" not in wire
            assert jiuwen["automation_proposal_text" if mode == "native" else "automation_proposal_native"] not in system
        if mode == "native":
            tools = {tool["function"]["name"]: tool["function"] for tool in body["tools"]}
            assert "parallel_executor" not in tools and "parallel_executor(" not in system
            proposal = tools["create_scheduled_task_proposal"]
            assert proposal["parameters"]["required"] == ["request_text"]
            assert not any(token in proposal["description"] for token in ("<code>", "<final_answer>"))
            assert jiuwen["automation_proposal_native"] in system
            assert "result = create_scheduled_task_proposal(" not in system
        elif mode == "text":
            assert not body.get("tools")
            assert jiuwen["automation_proposal_text"] in system
            messages = json.dumps(body["messages"], ensure_ascii=False)
            assert jiuwen["parallel_executor"]["tasks"] in messages
            assert "parallel_executor(tasks=[(" not in messages
        else:
            assert smolagents["automation_proposal"] in system
            assert smolagents["parallel_executor"] in system
