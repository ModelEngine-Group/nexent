# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
from uuid import UUID
from unittest.mock import AsyncMock

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts.agentos import EvaluationAgentResult, EvaluationAgentRun, PreparedEvaluationRun
from contracts.constants import environment
from gateway.identity.downstream import IDENTITY_HEADER, sign_identity
from gateway.identity.middleware import GatewayIdentityMiddleware
from infrastructure.agentos_client import AgentOSClient
from infrastructure.agentos_identity import ServicePrincipal
from management.api.agent import evaluation_trial_ingress
from management.services.evaluation import execution, runs
from runtime.api import evaluation_trial

PATH = "/api/agent-evaluations/trial-run"
ACTOR = ServicePrincipal("actor", "tenant")


def test_runtime_trial_executes_once_then_sends_the_observations_to_signed_management(monkeypatch, mocker):
    monkeypatch.setattr(environment, "JWT_SECRET", "signed-evaluation-trial-test")
    management = FastAPI(root_path="/api")
    management.include_router(evaluation_trial_ingress.router)
    runtime = FastAPI(root_path="/api")
    runtime.include_router(evaluation_trial.router)
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)
    manager = AgentOSClient(
        "http://management", lambda **options: httpx.AsyncClient(transport=httpx.ASGITransport(app=management), **options),
    )
    monkeypatch.setattr(evaluation_trial, "_management_client", lambda: manager)

    async def offload(_task, fn, *args, lane, owner, **kwargs):
        assert (lane, owner) == ("evaluation", "management")
        return await asyncio.to_thread(fn, *args, **kwargs)

    snapshot = PreparedEvaluationRun.model_validate({
        "mode": "nexent",
        "resource": {"agent_id": 7, "version_no": 2, "name": "agent", "description": "", "prompt_templates": {}},
        "models": {"llm": {"model_id": 11, "alias": "llm", "revision": "rev"}},
        "input": {"query": "question"},
    })
    events = [{"type": "final_answer", "content": "answer"}]
    run = AsyncMock(return_value=EvaluationAgentResult(answer="answer", events=events))
    prepare = AsyncMock(return_value=snapshot)
    monkeypatch.setattr(evaluation_trial, "execute_prepared_evaluation", run)
    monkeypatch.setattr(evaluation_trial_ingress, "prepare_evaluation_snapshot", prepare)
    monkeypatch.setattr(evaluation_trial_ingress, "run_blocking", offload)
    evaluate = {"status": "PUBLISHED", "name": "judge"}
    lookup = mocker.patch.object(runs, "get_evaluator", return_value=evaluate)
    score = mocker.patch.object(execution, "_score_with_evaluators", return_value=({"judge": 1.0}, {"judge": "matched"}))
    remote_run = mocker.patch.object(execution, "_run_agent_to_final_answer", new_callable=AsyncMock)

    identity = {"kind": "session", "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id}
    body = {"agent_id": 7, "agent_version_no": 2, "query": "question", "judge_model_id": 9, "evaluator_ids": [5]}
    with TestClient(runtime) as client:
        assert client.post(PATH, json=body).status_code == 401
        headers = {IDENTITY_HEADER: sign_identity(identity, "runtime", "POST", PATH, b"")}
        response = client.post(PATH, json=body, headers=headers)

    assert response.status_code == 200
    run_id = response.headers["X-AgentOS-Run-ID"]
    assert UUID(run_id).hex == run_id
    assert response.json() == {"message": "Success", "data": {
        "query": "question", "answer": "answer", "scores": {"judge": 1.0}, "reasons": {"judge": "matched"},
    }}
    prepare.assert_awaited_once_with(EvaluationAgentRun(agent_id=7, version_no=2, query="question"), "actor", "tenant")
    run.assert_awaited_once_with(snapshot, ACTOR, run_id=run_id)
    assert [call.args for call in lookup.call_args_list] == [(5, "tenant"), (5, "tenant")]
    assert score.call_args.kwargs["runtime_events"] == events
    assert score.call_args.kwargs["user_id"] == "actor"
    remote_run.assert_not_awaited()
