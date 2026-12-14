# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""A signed in-process AgentOS deployment, a local OpenAI protocol server and a disposable tenant."""

import asyncio
import json
from contextlib import asynccontextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
from fastapi import FastAPI
from jiuwen_bridge_fixture import profile_for
from jiuwen_context_runtime import context_database

from contracts.constants import environment
from infrastructure.agentos_client import AgentOSClient
from infrastructure.rdb.a2a_execution_records import A2AExternalAgent, A2AExternalAgentRelation
from infrastructure.rdb.account_record import UserAccount, TenantGroupUser, TenantGroupInfo
from infrastructure.rdb.agent_record import AgentInfo, AgentRelation, AgentVersion
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.evaluation_ownership import AgentEvaluation, AgentEvaluationCase
from infrastructure.rdb.mcp_execution_records import McpRecord, ToolInfo, ToolInstance
from infrastructure.rdb.model_record import ModelRecord
from infrastructure.rdb.tenant_config_record import TenantConfig
from infrastructure.rdb.skill_execution_records import SkillInfo, SkillInstance, SkillToolRelation
from management.db.evaluation.models import EvaluationSet, EvaluationSetCase
from management.services.agent import core_policy
from management.services.evolution import execution
from nexent.core.concurrency import LanePolicy, ThreadManager
from nexent.core.model_service.profiles.outlet_storage import encode_resolved_model_profile
from nexent.core.model_service.registry import model_service_references
from runtime.agentos import prepared_evaluation
from runtime.agentos.evaluation import create_evaluation_router
from runtime.agentos.middleware import AgentOSMiddleware
from runtime.executions import LocalExecutionRegistry

TENANT = "spike-tenant"
USER = "owner"
BASE = "Process verified financial transactions."
POLICY = "Separate subtotals by currency."


async def _respond(reader, writer, state):
    try:
        headers = await reader.readuntil(b"\r\n\r\n")
        length = next(int(line.split(b":", 1)[1]) for line in headers.splitlines()
                      if line.lower().startswith(b"content-length:"))
        request = json.loads(await reader.readexactly(length))
        state.requests.append(request)
        text, calls = state.answer(request)
        if state.core == "smolagents" and not text.startswith("<code>"):
            text = "<final_answer>" + text + "</final_answer>"
        message = {"role": "assistant", "content": text}
        if calls:
            message["tool_calls"] = [{"index": i, "type": "function", "id": f"call-{i}",
                                      "function": {"name": name, "arguments": json.dumps(args)}}
                                     for i, (name, args) in enumerate(calls)]
        base = {"id": "fixture", "model": request["model"], "object": "chat.completion"}
        usage = {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30}
        reason = "tool_calls" if calls else "stop"
        if request.get("stream"):
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n")
            for piece, finish in [(message, None), ({}, reason)]:
                chunk = {**base, "object": "chat.completion.chunk",
                         "choices": [{"index": 0, "delta": piece, "finish_reason": finish}]}
                if finish:
                    chunk["usage"] = usage
                writer.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            writer.write(b"data: [DONE]\n\n")
        else:
            data = json.dumps({**base, "choices": [{"index": 0, "message": message, "finish_reason": reason}],
                               "usage": usage}).encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                         + str(len(data)).encode() + b"\r\nConnection: close\r\n\r\n" + data)
        await writer.drain()
    finally:
        writer.close()
        await writer.wait_closed()


def _seed(engine, profile):
    for model in (TenantConfig, UserAccount, TenantGroupUser, TenantGroupInfo, AgentVersion, AgentRelation, ModelRecord,
                  SkillInfo, SkillInstance, SkillToolRelation, A2AExternalAgent, A2AExternalAgentRelation,
                  ToolInstance, ToolInfo, McpRecord, AgentEvaluation, AgentEvaluationCase, EvaluationSet, EvaluationSetCase):
        model.__table__.create(engine, checkfirst=True)
    record = encode_resolved_model_profile(profile, registered_references=model_service_references())
    row = {name: value for name, value in record.items() if name in ModelRecord.__table__.columns}
    row.update(model_id=7, tenant_id=TENANT, api_key="fixture", model_type="llm",
               display_name="spike-outlet", model_name=profile.identity.request_model_id, delete_flag="N")
    with get_db_session() as session:
        session.add(UserAccount(user_id=USER, user_email="owner@example.test", user_roles=["ADMIN"]))
        session.add(ModelRecord(**row))
        for agent in (42, 43):
            for version in (0, 7):
                session.add(AgentInfo(
                    agent_id=agent, version_no=version, name=f"finance_{agent}", description="Financial assistant",
                    tenant_id=TENANT, current_version_no=7, created_by=USER, prompt=BASE,
                    enable_context_manager=False, max_steps=4, model_ids=[7], delete_flag="N",
                ))
                session.flush()
            session.add(AgentVersion(agent_id=agent, tenant_id=TENANT, version_no=7, created_by=USER))


def deployment(monkeypatch, state, core):
    state.core = core
    for module in (environment, prepared_evaluation, core_policy):
        monkeypatch.setattr(module, "NEXENT_AGENT_CORE", core)


@asynccontextmanager
async def deployment_fixture(monkeypatch, tmp_path, core, answer):
    state = SimpleNamespace(requests=[], core=core, answer=answer)
    server = await asyncio.start_server(lambda r, w: _respond(r, w, state), "127.0.0.1", 0)
    async with server:
        profile = profile_for(f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", "native")
        with context_database(monkeypatch) as engine:
            state.engine = engine
            _seed(engine, profile)
            deployment(monkeypatch, state, core)
            monkeypatch.setattr(environment, "JWT_SECRET", "synthetic-evaluation-key")
            monkeypatch.setattr(environment, "NEXENT_SANDBOX_DEFAULT_LEVEL", "local")
            monkeypatch.setattr(prepared_evaluation, "AGENT_WORKSPACE_ROOT", str(tmp_path / "runs"))
            monkeypatch.setattr(prepared_evaluation, "agent_run_manager", LocalExecutionRegistry())
            monitoring = Mock()
            monitoring.trace_llm_request.side_effect = lambda *a, **k: nullcontext(None)
            monkeypatch.setattr("nexent.core.model_service.service.get_monitoring_manager", lambda: monitoring)
            app = FastAPI(root_path="/api")
            app.add_middleware(AgentOSMiddleware)
            app.include_router(create_evaluation_router())
            manager = ThreadManager("fixture", {lane: LanePolicy(lane, 2, 8)
                                    for lane in ("agent-run", "model-tool-io", "control-io", "mcp-session",
                                                 "sandbox", "background-service")})
            manager.start()
            monkeypatch.setattr(prepared_evaluation, "runtime_thread_manager", manager)

            def local_client(**kwargs):
                return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), trust_env=False, **kwargs)

            state.client = AgentOSClient("http://runtime.local", local_client)
            monkeypatch.setattr(execution, "_agentos_client", lambda: state.client)
            try:
                yield state
            finally:
                drained = await manager.shutdown(timeout=5)
                assert not drained.stuck_execution_ids and manager.snapshot().active_count == 0


def row(cid, query, answer, *, turn=0):
    return dict(evaluation_set_case_id=cid, inputs={"query": query}, label={"answer": answer},
                session_id="session" if turn else None, turn_order=turn)


async def freeze(cases, agent_id=42, version=7):
    frozen = await execution.freeze_execution(
        agent_id=agent_id, agent_version_no=version, user_id=USER, tenant_id=TENANT, cases=cases,
    )
    return dict(
        **frozen, cases=cases, case_ids=[case["evaluation_set_case_id"] for case in cases], evaluation_set_id=1,
        primary_evaluator_id=1, required_evaluator_ids=[], evaluators=[dict(
            name="exact", evaluator_id=1, evaluator_type="code",
            code="def evaluate(query, expected, actual, runtime_events):\n"
                 "    return {'score': int(actual == expected), 'reason': actual}",
        )],
    )


async def execute(snapshot, phase="BASELINE", **options):
    return await execution.execute_phase(
        task_id=4, attempt_id=1, phase=phase, snapshot=snapshot, user_id=USER, tenant_id=TENANT, **options,
    )
