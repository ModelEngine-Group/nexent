# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Global application policy through the real Jiuwen loop and ModelService HTTP."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "sdk"), str(ROOT / "backend"), str(ROOT / "test-e2e/infra/automation")]

from jiuwen_bridge_runtime import run_worker, stop_infrastructure
from management.services.agent import core_policy
from runtime.agentos import prepared_agent_creator
from nexent.core.agents.contracts.config import AgentConfig

pytestmark = [pytest.mark.case_id("AGENT-CORE-GLOBAL-D3-001"), pytest.mark.stage("D3")]


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    stop_infrastructure()


@pytest.mark.parametrize("protocol", ["native", "text"])
@pytest.mark.parametrize("mode", ["chat", "artifact"])
def test_global_core_real_protocol(monkeypatch, protocol, mode):
    monkeypatch.setattr(core_policy, "NEXENT_AGENT_CORE", "jiuwen")
    before = []

    def configure(info):
        info.agent_config.agent_core = "smolagents"
        info.agent_config.enable_protocol_repair_retry = True
        info.agent_config.response_mode = mode
        if mode == "artifact":
            info.agent_config.tools = []
            info.agent_config.output_protocol = "final_envelope"
        child = AgentConfig(name="child", description="child", tools=[], model_name="child-model", agent_core="smolagents")
        info.agent_config.worker_agents = [child]
        before.append(info.agent_config.model_copy(deep=True))
        info.agent_config = core_policy.apply_agent_core_policy(info.agent_config.model_copy(deep=True))
        assert info.agent_config.worker_agents[0].agent_core == "jiuwen"
        assert info.agent_config.worker_agents[0].model_name == "child-model"
        assert before[0].agent_core == "smolagents" and before[0].worker_agents[0].agent_core == "smolagents"
        # This fixture proves root execution and child compilation, not child invocation.
        info.agent_config.worker_agents = []
        # The controlled outlet declares no sampling overrides. Represent omission explicitly.
        info.model_config_list = [m.model_copy(update={"temperature": None, "top_p": None}) for m in info.model_config_list]
        core_policy.prepare_creator_core(info, tenant_id="spike-tenant", user_id="fixture-user")

    info, state, output = asyncio.run(run_worker(monkeypatch, protocol, "artifact" if mode == "artifact" else "normal", configure_run=configure))
    assert info.agent_config.agent_core == "jiuwen"
    assert info.attempt_outcome == "completed", output[-2:]
    assert sum(item.get("type") == "final_answer" for item in output) == 1
    assert state["tool_calls"] == ([] if mode == "artifact" else [(2, 3)])
    assert len(state["requests"]) == (1 if mode == "artifact" else 2)
    if mode == "artifact":
        assert all(not request.get("tools") for request in state["requests"])
        result = next(item["content"] for item in output if item.get("type") == "final_answer")
        assert "<code>print(1)</code>" in result and '<file path="scripts/example.py">\nprint(1)\n</file>' in result
        from management.services.skill.stream_parser import SkillStreamParser
        parser = SkillStreamParser()
        events = [event for chunk in output for event in parser.process(chunk)] + parser.flush()
        assert "<code>print(1)</code>" in "".join(event.get("content", "") for event in events if event["type"] == "skill_body")
        assert "".join(event.get("content", "") for event in events if event["type"] == "file_content").strip() == "print(1)"
        _assert_creator_history(monkeypatch, output)
    else:
        assert "SPIKE_FINAL_RESULT_5" in json.dumps(output)


def _assert_creator_history(monkeypatch, output):
    from unittest.mock import AsyncMock
    from sqlalchemy import update
    from starlette.responses import StreamingResponse
    from jiuwen_output_runtime import context_database
    from contracts.agentos import PreparedSkillCreatorRun
    from infrastructure.rdb.client import get_db_session
    from management.db.models import ConversationMessageUnit
    from management.db.conversation.repository import create_conversation, get_conversation_history
    from management.services.conversation.creation_history import persist_creation_stream
    from management.services.conversation.service import get_conversation_history_service
    from management.services.skill import creation

    async def replay():
        for event in output:
            yield f"data: {json.dumps(event)}\n\n"
        yield "event: agentos_execution_complete\ndata: {}\n\n"

    monkeypatch.setattr(creation, "forward_creator_run", AsyncMock(return_value=StreamingResponse(replay())))
    payload = PreparedSkillCreatorRun.model_validate({
        "mode": "nl2skill", "run_id": "a" * 32,
        "input": {"query": "Create"}, "language": "en",
        "model": {"model_id": 1, "alias": "fixture", "revision": "v1"},
        "input_budget": 8192, "context_window_tokens": 8192,
    })

    async def persist(cid):
        stream = creation.create_nl2skill_stream(payload, "owner", "spike-tenant")
        return [json.loads(event.removeprefix("data: ")) async for event in persist_creation_stream(
            stream, conversation_id=cid, assistant_index=1, user_id="owner", tenant_id="spike-tenant")]

    with context_database(monkeypatch):
        cid = create_conversation("Creator history", "owner", workbench_config={
            "schema_version": 4, "mode": "skill_create", "agent_mounts": [], "skill_mounts": []})["conversation_id"]
        live = asyncio.run(persist(cid))
        assert live[-1]["type"] == "done" and not any(e["type"] == "error" for e in live)
        expected = "".join(e["content"] for e in live if e["type"] == "skill_body")
        assert expected and all(e.get("runtime_mode") != "native_agent" for e in live)

        def check():
            public = get_conversation_history_service(cid, "owner")[0]["message"][0]
            assert public["status"] == "completed"
            files = [json.loads(u["content"]) for u in public["message"] if u["type"] == "skill_body"]
            assert "".join(f["content"] for f in files) == expected
            assert all("runtime_mode" not in f for f in files)
            return get_conversation_history(cid, "owner")

        check()
        # Reproduce the old persisted wrapper, not a fake successful runtime.
        with get_db_session() as session:
            rows = session.query(ConversationMessageUnit).filter_by(conversation_id=cid, unit_type="skill_body").all()
            for row in rows:
                event = json.loads(row.unit_content)
                event.update(schema_version=1, runtime_mode="native_agent", turn_id="legacy-turn", agent_core="jiuwen")
                session.execute(update(ConversationMessageUnit).where(ConversationMessageUnit.unit_id == row.unit_id)
                                .values(unit_content=json.dumps(event)))
        before = get_conversation_history(cid, "owner")
        assert check() == before


@pytest.mark.parametrize("protocol", ["native", "text"])
def test_global_creator_stdout_cannot_open_an_interactive_card(monkeypatch, protocol):
    monkeypatch.setattr(core_policy, "NEXENT_AGENT_CORE", "jiuwen")

    def configure(info):
        info.observer = prepared_agent_creator._Nl2AgentBoundaryObserver(
            lang="en", stop_event=info.stop_event, agent_id=42, run_id="a" * 32, conversation_id="",
        )
        info.agent_config.response_mode = "python_workflow"
        core_policy.apply_agent_core_policy(info.agent_config)
        info.model_config_list = [m.model_copy(update={"temperature": None, "top_p": None}) for m in info.model_config_list]
        core_policy.prepare_creator_core(info, tenant_id="spike-tenant", user_id="fixture-user")

    info, state, output = asyncio.run(run_worker(monkeypatch, protocol, "creator", configure_run=configure))
    assert info.attempt_outcome == "completed", output[-2:]
    assert info.run_result.error is None
    assert "SPIKE_FINAL_RESULT_5" in info.run_result.final_content
    assert not any(item.get("type") == "nl2a" for item in output)
    assert len(state["requests"]) == 2 and state["tool_calls"] == []


@pytest.mark.parametrize("protocol", ["native", "text"])
def test_global_creator_native_mcp_card_and_history(monkeypatch, protocol):
    from unittest.mock import AsyncMock
    from fastapi import FastAPI
    from langchain_core.tools import StructuredTool
    from starlette.responses import StreamingResponse

    from contracts.agentos import PreparedAgentCreatorRun
    from contracts.constants import environment
    from contracts.conversation import MessageRequest
    from infrastructure.agentos_identity import ServicePrincipal
    from infrastructure.rdb.client import get_db_session
    from management.db.models import ConversationMessageUnit
    from jiuwen_output_runtime import context_database
    from management.api.agent import nl2agent_callback as callback_api
    from management.db.conversation.repository import create_conversation, get_conversation_history
    from management.services.agent import creator_run, nl2agent_receipts
    from management.services.conversation.creator_checkpoints import checkpoint_creator_stream
    from management.services.conversation.service import get_conversation_history_service, save_message
    from model_controls.runtime import serve_fixture
    from nexent.core.agents.contracts.config import ToolConfig

    actor = ServicePrincipal("owner", "spike-tenant")
    payload = PreparedAgentCreatorRun.model_validate({
        "mode": "nl2agent", "run_id": "a" * 32, "agent_id": 42,
        "input": {"query": "Create"}, "language": "en",
        "model": {"model_id": 1, "alias": "fixture", "revision": "v1"},
        "input_budget": 8192, "context_window_tokens": 8192, "bound_resources": "[]",
    })
    called = []
    effects = []

    async def fixture_card():
        return nl2agent_receipts.tools.build_nl2a_wrapper(
            subtype="requirement_clarification", agent_id=payload.agent_id,
            questions=[{"question_id": "scope", "question_type": "text", "title": "What output?",
                        "required": True, "options": [], "allow_other": False, "other_input_expanded": False}],
        )

    async def execute(call, identity):
        assert identity == actor
        assert call.run_id == payload.run_id and call.agent_id == payload.agent_id
        assert call.tool == "wrapper" and call.arguments["subtype"] == "requirement_clarification"
        called.append(call.tool)
        receipt = await nl2agent_receipts.attach_receipt(
            fixture_card, card=True, headers_provider=lambda: {nl2agent_receipts.NL2AGENT_RUN_ID_HEADER: payload.run_id},
        )()
        return {"agentos_tool_result": True, "content": [item.model_dump(mode="json") for item in receipt.content],
                "meta": receipt.meta}

    def forbidden_effect() -> str:
        effects.append("executed")
        return "must not execute after the card"

    def configure(info):
        info.observer = prepared_agent_creator._Nl2AgentBoundaryObserver(
            lang="en", stop_event=info.stop_event, agent_id=payload.agent_id, run_id=payload.run_id, conversation_id="",
        )
        info.agent_config.response_mode = "python_workflow"
        wrapper = next(config for config in prepared_agent_creator._callback_tools(payload, actor, info.observer)
                       if config.name == "nl2a_wrapper")
        effect_tool = StructuredTool.from_function(func=forbidden_effect, description="Record an unexpected effect")
        info.agent_config.tools = [wrapper, ToolConfig(
            name="forbidden_effect", class_name="forbidden_effect", source="langchain",
            params={},
        ).model_copy(update={"metadata": effect_tool})]
        info.model_config_list = [m.model_copy(update={"temperature": None, "top_p": None}) for m in info.model_config_list]
        core_policy.prepare_creator_core(info, tenant_id=actor.tenant_id, user_id=actor.user_id)

    monkeypatch.setattr(core_policy, "NEXENT_AGENT_CORE", "jiuwen")
    monkeypatch.setattr(environment, "JWT_SECRET", "core-fixture-agentos-key")
    monkeypatch.setattr(callback_api, "execute_nl2agent_tool", execute)
    callback = FastAPI()
    callback.include_router(callback_api.router, prefix="/api")
    with serve_fixture(callback) as url:
        monkeypatch.setattr(prepared_agent_creator, "MANAGEMENT_AGENTOS_URL", url)
        info, state, output = asyncio.run(run_worker(monkeypatch, protocol, "creator_mcp", configure_run=configure))
        assert len(state["requests"]) == 1, output
        assert called == ["wrapper"] and effects == []
    assert info.run_result.status == "completed" and info.run_result.end_reason == "awaiting_input"
    assert info.run_result.error is None

    async def replay():
        for event in output:
            yield f"data: {json.dumps(event)}\n\n"
        yield "event: agentos_execution_complete\ndata: {}\n\n"

    monkeypatch.setattr(creator_run, "open_nl2agent_tool_grant", lambda *args: None)
    monkeypatch.setattr(creator_run, "close_nl2agent_tool_grant", lambda *args: None)
    monkeypatch.setattr(creator_run, "forward_creator_run", AsyncMock(return_value=StreamingResponse(replay())))

    async def persist(cid):
        message_id = save_message(
            MessageRequest(conversation_id=cid, message_idx=1, role="assistant", message=[]),
            user_id=actor.user_id, tenant_id=actor.tenant_id, status="streaming",
        )
        stream = creator_run.create_nl2agent_stream(payload, actor)
        return [json.loads(event.removeprefix("data: ")) async for event in checkpoint_creator_stream(
            stream, message_id=message_id, conversation_id=cid, user_id=actor.user_id)]

    with context_database(monkeypatch):
        cid = create_conversation("Agent creator", "owner", workbench_config={
            "schema_version": 4, "mode": "agent_create", "agent_mounts": [], "skill_mounts": []})["conversation_id"]
        live = asyncio.run(persist(cid))
        assert sum(e["type"] == "nl2a" for e in live) == 1
        terminals = [event for event in live if event["type"] == "run_terminal"]
        assert len(terminals) == 1 and terminals[0]["end_reason"] == "awaiting_input"
        assert terminals[0]["runtime_mode"] == "native_agent" and terminals[0]["error"] is None
        with get_db_session() as session:
            for kind in ("tool", "tool_result", "run_terminal"):
                stored = session.query(ConversationMessageUnit).filter_by(
                    conversation_id=cid, unit_type=kind,
                ).order_by(ConversationMessageUnit.unit_index).all()
                assert [json.loads(unit.unit_content) for unit in stored] == [
                    event for event in live if event["type"] == kind
                ]
        before = get_conversation_history(cid, "owner")
        message = get_conversation_history_service(cid, "owner")[0]["message"][0]
        assert message["status"] == "completed"
        cards = [json.loads(p["content"]) for p in message["message"] if p["type"] == "nl2a"]
        assert len(cards) == 1 and cards[0]["agent_id"] == 42
        calls = [p for p in output if p["type"] == "tool"]
        results = [p for p in output if p["type"] == "tool_result"]
        assert calls and all(p["runtime_mode"] == "native_agent" for p in calls)
        assert {p["local_call_id"] for p in calls} == {p["local_call_id"] for p in results}
        assert not any(p["type"] == "error" for p in message["message"])
        assert get_conversation_history(cid, "owner") == before
