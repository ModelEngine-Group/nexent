# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, call
from uuid import UUID

from sqlalchemy import create_engine, text as sql_text
from sqlalchemy.orm import Session

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from contracts.agentos import EvaluationAgentResult, EvaluationAgentRun, ManagementOperation, PreparedEvaluationRun
from contracts.constants import environment
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException, RuntimeServiceUnavailableError, RuntimeUpstreamError
from contracts.evaluation import AgentEvaluationTrialRunRequest
from gateway.identity.downstream import IDENTITY_HEADER, sign_identity
from gateway.identity.middleware import GatewayIdentityMiddleware
from infrastructure.agentos_client import AgentOSClient
from infrastructure.agentos_identity import ServicePrincipal, sign_call
from infrastructure.rdb import trial_evaluators
from management.api.agent import evaluation_trial_ingress
from management.services.evaluation import runs
from nexent.core.concurrency import LanePolicy, ThreadManager, run_blocking
from runtime.agentos import evaluation_trial_scoring as scoring
from runtime.api import evaluation_trial

PATH = "/api/agent-evaluations/trial-run"
ACTOR = ServicePrincipal("actor", "tenant")


def test_runtime_trial_resolves_evaluators_and_only_requests_the_snapshot(monkeypatch, mocker):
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
        assert lane == "evaluation"
        assert owner in {"management", "runtime"}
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
    monkeypatch.setattr(scoring, "run_blocking", offload)
    evaluator = {
        "name": "judge", "evaluator_type": "code",
        "code": (
            "def evaluate(query, expected, actual, runtime_events):\n"
            "    return {'score': float(runtime_events[0]['content'] == actual), 'reason': 'matched'}"
        ),
    }
    lookup = mocker.patch.object(runs, "get_evaluator", return_value={"status": "PUBLISHED", **evaluator})
    local_lookup = mocker.patch.object(scoring, "read_published_trial_evaluators", return_value={5: evaluator})

    async def forbid_score_callback(_request, call_next):
        if _request.url.path == "/api" + ManagementOperation.SCORE_EVALUATION_TRIAL.value:
            pytest.fail("Runtime called back to Management for scoring")
        return await call_next(_request)

    management.middleware("http")(forbid_score_callback)

    identity = {"kind": "session", "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id}
    body = {"agent_id": 7, "agent_version_no": 2, "query": "question", "judge_model_id": 9, "evaluator_ids": [4, 5, 5]}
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
    lookup.assert_not_called()
    assert local_lookup.call_args_list == [call([4, 5, 5], ACTOR.tenant_id), call([5], ACTOR.tenant_id)]


def test_legacy_signed_trial_callback_still_resolves_evaluators(monkeypatch, mocker):
    monkeypatch.setattr(environment, "JWT_SECRET", "signed-evaluation-trial-test")
    management = FastAPI(root_path="/api")
    management.include_router(evaluation_trial_ingress.router)
    path = "/api" + ManagementOperation.PREPARE_EVALUATION_TRIAL.value
    snapshot = PreparedEvaluationRun.model_validate({
        "mode": "nexent",
        "resource": {"agent_id": 7, "version_no": 2, "name": "agent", "description": "", "prompt_templates": {}},
        "models": {"llm": {"model_id": 11, "alias": "llm", "revision": "rev"}},
        "input": {"query": "question"},
    })
    mocker.patch.object(evaluation_trial_ingress, "prepare_evaluation_snapshot", return_value=snapshot)

    async def offload(_task, fn, *args, lane, owner):
        assert (lane, owner) == ("evaluation", "management")
        return fn(*args)

    mocker.patch.object(evaluation_trial_ingress, "run_blocking", side_effect=offload)
    lookup = mocker.patch.object(runs, "get_evaluator", return_value={"status": "PUBLISHED", "name": "judge"})
    trial = AgentEvaluationTrialRunRequest(
        agent_id=7, agent_version_no=2, query="question", judge_model_id=9, evaluator_ids=[5],
    )
    body = trial.model_dump_json().encode()
    token = sign_call(ManagementOperation.PREPARE_EVALUATION_TRIAL, body, ACTOR)
    with TestClient(management) as client:
        response = client.post(path, content=body, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json()["evaluator_ids"] == [5]
    lookup.assert_called_once_with(5, ACTOR.tenant_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("requested", [None, [], [4]])
async def test_no_published_evaluators_rejects_before_snapshot_or_model_execution(mocker, requested):
    async def offload(_task, fn, *args, lane, owner):
        assert (lane, owner) == ("evaluation", "runtime")
        return fn(*args)

    mocker.patch.object(scoring, "run_blocking", side_effect=offload)
    lookup = mocker.patch.object(scoring, "read_published_trial_evaluators", return_value={})
    manager = mocker.patch.object(evaluation_trial, "_management_client")
    execute = mocker.patch.object(evaluation_trial, "execute_prepared_evaluation")
    trial = AgentEvaluationTrialRunRequest(agent_id=7, query="question", judge_model_id=9, evaluator_ids=requested)
    with pytest.raises(AppException) as exc:
        await evaluation_trial._execute_trial(trial, ACTOR)

    assert exc.value.error_code == ErrorCode.AGENT_EVALUATION_EVALUATOR_REQUIRED
    if requested:
        lookup.assert_called_once_with(requested, ACTOR.tenant_id)
    else:
        lookup.assert_not_called()
    manager.assert_not_called()
    execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("failure", "status"), [
    (RuntimeUpstreamError(401, b"internal authorization", {}), 503),
    (RuntimeUpstreamError(404, b'{"detail":"unknown evaluator"}', {}), 404),
    (RuntimeServiceUnavailableError("offline"), None),
])
async def test_public_trial_preserves_safe_preparation_errors_without_executing(mocker, failure, status):
    mocker.patch.object(evaluation_trial, "trusted_identity",
                        return_value={"kind": "session", "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id})
    manager = SimpleNamespace(prepare_evaluation_trial=AsyncMock(side_effect=failure), score_evaluation_trial=AsyncMock())
    mocker.patch.object(evaluation_trial, "_management_client", return_value=manager)
    mocker.patch.object(evaluation_trial, "resolve_trial_evaluator_ids", return_value=[5])
    execute = mocker.patch.object(evaluation_trial, "execute_prepared_evaluation")
    trial = AgentEvaluationTrialRunRequest(agent_id=7, agent_version_no=2, query="question",
                                           judge_model_id=9, evaluator_ids=[5])

    async def connected(_, operation):
        return await operation

    mocker.patch.object(evaluation_trial, "run_until_disconnect", side_effect=connected)
    if status == 404:
        response = await evaluation_trial.trial_run(trial, object())
        assert (response.status_code, response.body) == (404, b'{"detail":"unknown evaluator"}')
    elif status == 503:
        with pytest.raises(HTTPException) as error:
            await evaluation_trial.trial_run(trial, object())
        assert (error.value.status_code, error.value.detail) == (503, "Evaluation service is unavailable")
    else:
        with pytest.raises(AppException, match="Failed to run trial evaluation"):
            await evaluation_trial.trial_run(trial, object())

    manager.prepare_evaluation_trial.assert_awaited_once_with(
        trial.model_copy(update={"evaluator_ids": [5]}), ACTOR.user_id, ACTOR.tenant_id, snapshot_only=True,
    )
    execute.assert_not_awaited()
    manager.score_evaluation_trial.assert_not_awaited()


def test_trial_scoring_uses_only_published_evaluators_in_actor_scope(mocker):
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(sql_text("ATTACH DATABASE ':memory:' AS nexent"))
        connection.execute(sql_text(
            "CREATE TABLE nexent.evaluator_t (evaluator_id INTEGER, tenant_id TEXT, name TEXT,"
            " evaluator_type TEXT, prompt TEXT, code TEXT, status TEXT)"
        ))
        connection.execute(sql_text(
            "INSERT INTO nexent.evaluator_t VALUES"
            " (1, 'tenant', 'private', 'llm', 'prompt', NULL, 'PUBLISHED'),"
            " (2, 'other', 'other', 'llm', 'prompt', NULL, 'PUBLISHED'),"
            " (3, '', 'builtin', 'llm', 'prompt', NULL, 'PUBLISHED'),"
            " (4, 'tenant', 'draft', 'llm', 'prompt', NULL, 'DRAFT')"
        ))
    mocker.patch.object(trial_evaluators, "get_db_session", side_effect=lambda: Session(engine))
    evaluators = trial_evaluators.read_published_trial_evaluators([3, 4, 1, 2, 7, 3], ACTOR.tenant_id)
    assert list(evaluators) == [3, 1]
    assert [evaluator["name"] for evaluator in evaluators.values()] == ["builtin", "private"]


def test_trial_skips_judges_when_agent_has_no_final_answer(mocker):
    mocker.patch.object(scoring, "read_published_trial_evaluators", return_value={5: {"name": "judge"}})
    judge = mocker.patch.object(scoring, "_submit_judge")
    trial = AgentEvaluationTrialRunRequest(agent_id=7, query="question", judge_model_id=9)
    scored = scoring._score_trial(trial, EvaluationAgentResult(answer="", events=[]), [5], ACTOR)
    assert scored["scores"] == {"judge": 0.0}
    assert scored["reasons"] == {"judge": scoring.EMPTY_ANSWER_REASON}
    judge.assert_not_called()


def test_trial_judge_uses_runtime_model_and_actor(mocker):
    model = mocker.patch.object(scoring, "ModelService").return_value
    model.invoke = AsyncMock(return_value=SimpleNamespace(
        output={"content": '<think>working</think>{"score": 0.75, "reason": "valid"}'},
    ))
    response = scoring._invoke_judge(
        model_id=9, system_prompt="instructions", user_prompt="sample",
        user_id=ACTOR.user_id, tenant_id=ACTOR.tenant_id,
    )
    assert response == '{"score": 0.75, "reason": "valid"}'
    payload, actor = model.invoke.await_args.args
    assert actor == ACTOR
    assert payload.model_id == 9
    assert [(msg.role, msg.content) for msg in payload.input] == [("system", "instructions"), ("user", "sample")]
    assert (payload.options.temperature, payload.options.top_p) == (0.3, 0.95)


@pytest.mark.asyncio
async def test_runtime_llm_judge_can_use_model_lane_while_scoring(mocker):
    lanes = ("evaluation", "evaluation-judge", "model-tool-io")
    manager = ThreadManager(
        service_name="evaluation-trial-test",
        lane_policies={name: LanePolicy(name=name, max_workers=1, max_queue_size=0) for name in lanes},
    )
    manager.start()

    async def offload(task, fn, *args, lane, owner, **kwargs):
        from nexent.core.concurrency import ManagedTaskSpec

        return await manager.run(lane, ManagedTaskSpec(task_name=task, owner=owner), fn, *args, **kwargs)

    async def invoke(_payload, _actor):
        return await run_blocking(
            "test-model-invoke",
            lambda: SimpleNamespace(output={"content": '{"score": 0.75, "reason": "valid"}'}),
            lane="model-tool-io",
        )

    mocker.patch.object(scoring, "run_blocking", offload)
    mocker.patch.object(scoring, "runtime_thread_manager", manager)
    mocker.patch.object(scoring, "ModelService").return_value.invoke = invoke
    mocker.patch.object(scoring, "read_published_trial_evaluators", return_value={
        5: {"name": "judge", "prompt": "judge the answer", "evaluator_type": "llm"},
    })
    try:
        result = await asyncio.wait_for(scoring.score_evaluation_trial(
            AgentEvaluationTrialRunRequest(agent_id=7, query="question", judge_model_id=9),
            EvaluationAgentResult(answer="answer", events=[]), [5], ACTOR,
        ), timeout=5)
    finally:
        await manager.shutdown(timeout=2)

    assert result["scores"] == {"judge": 0.75}
    assert result["reasons"] == {"judge": "valid"}
