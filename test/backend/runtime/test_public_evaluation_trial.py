# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, call
from uuid import UUID

import pytest
from contracts.agent.requests import WorkbenchSessionConfig
from agentos.protocol import (
    EvaluationAgentResult,
    ManagementOperation,
    PreparedConversationScope,
    PreparedEvaluationRun,
    RunInput,
)
from contracts.constants import environment
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import (
    AgentNotFoundError,
    AppException,
    SnapshotCompilationError,
    ValidationError,
    WorkbenchError,
)
from agentos.errors import RuntimeServiceUnavailableError
from contracts.evaluation.requests import AgentEvaluationTrialRunRequest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from permission.identity.downstream import IDENTITY_HEADER, sign_identity
from permission.identity.middleware import GatewayIdentityMiddleware
from management.api.agent.ingress import evaluation_trial as evaluation_trial_ingress
from management.services.evaluation import runs
from nexent.authz import table as authz_table
from nexent.core.concurrency import LanePolicy, ThreadManager, run_blocking
from runtime.agentos.evaluation import trial_preparation as preparation
from runtime.agentos.evaluation import trial_scoring as scoring
from runtime.agentos.prepared import persisted_agent as persisted
from runtime.api.agent import evaluation as evaluation_trial
from sqlalchemy import create_engine
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

from agentos.identity import ServicePrincipal
from permission.identity.agentos import sign_call
from infrastructure.rdb import trial_evaluators
from permission.authorization.workbench_plan import create_workbench_plan

PATH = "/api/agent-evaluations/trial-run"
ACTOR = ServicePrincipal("actor", "tenant")


def test_trial_reloads_tenant_role_after_permission_changes(mocker):
    grant = {"user_role": "R1", "tenant_id": "t1", "permission_category": "RESOURCE",
             "permission_type": "MODEL", "permission_subtype": "USE"}
    loader = mocker.Mock(side_effect=[[grant], [grant], []])
    authz_table.configure(loader)
    assert evaluation_trial._can_use_model(("R1",), "t1")
    assert not evaluation_trial._can_use_model(("R1",), "t2")
    assert not evaluation_trial._can_use_model(("R1",), "t1")


def test_runtime_trial_prepares_and_scores_without_management(monkeypatch, mocker):
    monkeypatch.setattr(environment, "JWT_SECRET", "signed-evaluation-trial-test")
    runtime = FastAPI(root_path="/api")
    runtime.include_router(evaluation_trial.router)
    runtime.add_middleware(GatewayIdentityMiddleware, audience="runtime", required=True)

    async def offload(_task, fn, *args, lane, owner, **kwargs):
        assert lane == "evaluation"
        assert owner == "runtime"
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
    monkeypatch.setattr(evaluation_trial, "prepare_trial_snapshot", prepare)
    monkeypatch.setattr(scoring, "run_blocking", offload)
    monkeypatch.setattr(evaluation_trial, "run_blocking", offload)
    evaluator = {
        "name": "judge", "evaluator_type": "code",
        "code": (
            "def evaluate(query, expected, actual, runtime_events):\n"
            "    return {'score': float(runtime_events[0]['content'] == actual), 'reason': 'matched'}"
        ),
    }
    lookup = mocker.patch.object(runs, "get_evaluator", return_value={"status": "PUBLISHED", **evaluator})
    local_lookup = mocker.patch.object(scoring, "read_published_trial_evaluators", return_value={5: evaluator})

    identity = {"kind": "session", "roles": ["DEV"], "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id}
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
    prepare.assert_awaited_once_with(AgentEvaluationTrialRunRequest.model_validate(body), ACTOR)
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
    prepare = mocker.patch.object(evaluation_trial, "prepare_trial_snapshot")
    execute = mocker.patch.object(evaluation_trial, "execute_prepared_evaluation")
    trial = AgentEvaluationTrialRunRequest(agent_id=7, query="question", judge_model_id=9, evaluator_ids=requested)
    with pytest.raises(AppException) as exc:
        await evaluation_trial._execute_trial(trial, ACTOR)

    assert exc.value.error_code == ErrorCode.AGENT_EVALUATION_EVALUATOR_REQUIRED
    if requested:
        lookup.assert_called_once_with(requested, ACTOR.tenant_id)
    else:
        lookup.assert_not_called()
    prepare.assert_not_awaited()
    execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("failure", "expected"), [
    (AgentNotFoundError("agent not found"), AgentNotFoundError),
    (RuntimeServiceUnavailableError("offline"), AppException),
])
async def test_public_trial_preserves_local_preparation_errors_without_executing(mocker, failure, expected):
    mocker.patch.object(evaluation_trial, "trusted_identity",
                        return_value={"kind": "session", "roles": ["DEV"], "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id})
    prepare = mocker.patch.object(evaluation_trial, "prepare_trial_snapshot", side_effect=failure)
    mocker.patch.object(evaluation_trial, "resolve_trial_evaluator_ids", return_value=[5])
    execute = mocker.patch.object(evaluation_trial, "execute_prepared_evaluation")
    trial = AgentEvaluationTrialRunRequest(agent_id=7, agent_version_no=2, query="question",
                                           judge_model_id=9, evaluator_ids=[5])

    async def connected(_, operation):
        return await operation

    mocker.patch.object(evaluation_trial, "run_until_disconnect", side_effect=connected)
    with pytest.raises(expected):
        await evaluation_trial.trial_run(trial, object())

    prepare.assert_awaited_once_with(trial, ACTOR)
    execute.assert_not_awaited()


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


def test_trial_scoring_passes_configured_code_timeout(mocker):
    """The trial must honour the deployment timeout, not the SDK default."""
    mocker.patch.object(scoring, "read_published_trial_evaluators", return_value={5: {"name": "judge"}})
    mocker.patch.object(
        scoring, "compose_auxiliary_prompt", return_value=SimpleNamespace(system="sys")
    )
    capture = mocker.patch.object(scoring, "_score_with_evaluators", return_value=({}, {}))
    # Non-default value: the assertion would miss a fallback to 60.0.
    mocker.patch.object(scoring, "EVALUATOR_CODE_SCORING_TIMEOUT_SECONDS", 33.0)
    trial = AgentEvaluationTrialRunRequest(agent_id=7, query="question", judge_model_id=9)
    scoring._score_trial(trial, EvaluationAgentResult(answer="answer", events=[]), [5], ACTOR)
    assert capture.call_args.kwargs["code_timeout_seconds"] == 33.0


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


@pytest.mark.asyncio
async def test_snapshot_export_failure_retains_trial_error_contract(mocker):
    trial = AgentEvaluationTrialRunRequest(agent_id=7, query="question", judge_model_id=9)
    failure = SnapshotCompilationError("model", ValueError("diagnostic"))
    offload = mocker.patch.object(preparation, "run_blocking", side_effect=failure)
    with pytest.raises(AppException, match="Failed to run trial evaluation") as error:
        await preparation.prepare_trial_snapshot(trial, ACTOR)
    assert error.value.error_code == ErrorCode.SYSTEM_INTERNAL_ERROR
    offload.assert_awaited_once_with(
        "evaluation-trial-snapshot", preparation.compile_persisted_snapshot, 7, 1, "question", ACTOR,
        require_grant=True, lane="control-io", owner="runtime",
    )


@pytest.mark.asyncio
async def test_trial_without_an_agent_grant_is_forbidden(mocker):
    """A trial runs for its caller, so the Agent grant applies to it."""
    trial = AgentEvaluationTrialRunRequest(agent_id=7, query="question", judge_model_id=9)
    offload = mocker.patch.object(
        preparation, "run_blocking", side_effect=WorkbenchError("AGENT_NOT_RUNNABLE", status_code=403),
    )
    with pytest.raises(AppException) as error:
        await preparation.prepare_trial_snapshot(trial, ACTOR)
    assert error.value.error_code == ErrorCode.COMMON_FORBIDDEN
    assert error.value.http_status == 403
    offload.assert_awaited_once_with(
        "evaluation-trial-snapshot", preparation.compile_persisted_snapshot, 7, 1, "question", ACTOR,
        require_grant=True, lane="control-io", owner="runtime",
    )


def test_persisted_trial_rejects_child_cycles_before_loading_tools(mocker):
    mocker.patch.object(persisted, "read_preparation_catalog", return_value=([], {}, {}))
    mocker.patch.object(persisted, "get_config_snapshot", return_value={})
    agent = mocker.patch.object(persisted, "search_agent_info_by_agent_id", return_value={})
    relations = mocker.patch.object(persisted, "read_child_agent_relations", side_effect=[
        [{"selected_agent_id": 8, "selected_agent_version_no": 4}],
        [{"selected_agent_id": 7, "selected_agent_version_no": 2}],
    ])
    tools = mocker.patch.object(persisted, "prepare_bound_portable_tools")

    with pytest.raises(ValidationError, match="child Agent cycle"):
        persisted._PersistedAgentPreparation(ACTOR).compile_agent(7, 2)

    assert agent.call_args_list == [call(7, ACTOR.tenant_id, 2), call(8, ACTOR.tenant_id, 4)]
    assert relations.call_args_list == [call(7, ACTOR.tenant_id, 2), call(8, ACTOR.tenant_id, 4)]
    tools.assert_not_called()


@pytest.mark.parametrize("language", ["en", "zh"])
def test_persisted_agent_keeps_execution_protocol_out_of_shared_prompt(mocker, language):
    mocker.patch.object(persisted, "read_preparation_catalog", return_value=([], {}, {}))
    mocker.patch.object(persisted, "get_config_snapshot", return_value={
        "RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS": 30,
    })
    mocker.patch.object(persisted, "read_child_agent_relations", return_value=[])
    mocker.patch.object(persisted, "read_external_agent_bindings", return_value={})
    mocker.patch.object(persisted, "_resolve_input_budget", return_value=(4096, None, None))
    business_prompt = "Use the caller's units. The documented token is <code>value</code>."
    info = {"name": "persisted_prompt", "description": "Fixture", "prompt": business_prompt}

    config = persisted._PersistedAgentPreparation(ACTOR, language).compile_agent(
        7, 2, root_info=info, root_tools=[], root_skills=[],
    )

    context = {item.id: item.content for item in config.context_items}
    assert business_prompt in context["system:duty"]["text"]
    assert {"system:execution_flow", "system:code_norms", "system:final_answer_guidance"}.isdisjoint(context)
    assert set(config.prompt_templates) == {"managed_agent"}


def test_trial_knowledge_prompt_uses_only_authorized_indexes(mocker):
    read = mocker.patch.object(persisted, "read_knowledge_search_records", return_value=[
        {"tenant_id": ACTOR.tenant_id, "index_name": "visible", "knowledge_describe": "tenant facts"},
        {"tenant_id": "platform", "index_name": "visible", "knowledge_describe": "platform facts"},
    ])
    tool = SimpleNamespace(class_name="KnowledgeBaseSearchTool", metadata={
        "allowed_index_names": ["visible"], "index_name_to_display_map": {"visible": "Visible KB"},
    })
    assert persisted._knowledge_summaries([tool], ACTOR.tenant_id) == ([
        {"index_name": "visible", "display_name": "Visible KB", "summary": "tenant facts"},
    ], False)
    read.assert_called_once_with(ACTOR.tenant_id, ["visible"])
    tool.metadata["allowed_index_names"] = []
    assert persisted._knowledge_summaries([tool], ACTOR.tenant_id) == ([], True)
    read.assert_called_once()


def test_workbench_snapshot_requires_a_versioned_configuration(mocker):
    resolve = mocker.patch.object(persisted, "resolve_runtime_workbench_plan")
    with pytest.raises(WorkbenchError) as error:
        persisted.compile_workbench_snapshot(
            WorkbenchSessionConfig(mode="generic_chat"),
            PreparedConversationScope(run_id=UUID(int=1).hex, conversation_id=23),
            RunInput(query="question"), ACTOR,
        )

    assert error.value.code == "WORKBENCH_CONFIG_UNAVAILABLE"
    resolve.assert_not_called()


def test_workbench_snapshot_rejects_an_unavailable_knowledge_selection(mocker):
    config = WorkbenchSessionConfig.model_validate({
        "mode": "generic_chat", "knowledge_scope": {"local": {"mode": "disabled"}},
    })
    plan = create_workbench_plan(config, {"name": "workbench_main"}, 7, 2, (), ())
    mocker.patch.object(persisted, "resolve_runtime_workbench_plan", return_value=(config, plan))
    mocker.patch.object(persisted, "read_agent_tools", return_value=[])
    resolve_knowledge = mocker.patch.object(persisted, "resolve_runtime_workbench_knowledge", return_value=(
        SimpleNamespace(warnings=[{"code": "KNOWLEDGE_SCOPE_ITEM_UNAVAILABLE"}]), [],
    ))
    compile_snapshot = mocker.patch.object(persisted, "compile_snapshot")
    with pytest.raises(WorkbenchError) as error:
        persisted.compile_workbench_snapshot(
            config, PreparedConversationScope(run_id=UUID(int=1).hex, conversation_id=23, workbench_config_version=4),
            RunInput(query="question"), ACTOR,
        )

    assert error.value.code == "WORKBENCH_KNOWLEDGE_UNAVAILABLE"
    resolve_knowledge.assert_called_once_with(
        config.knowledge_scope, 7, 2, tenant_id=ACTOR.tenant_id, user_id=ACTOR.user_id, request_tool_params=None,
    )
    compile_snapshot.assert_not_called()


@pytest.mark.asyncio
async def test_trial_run_rejects_missing_session_identity_before_permission_check(mocker):
    mocker.patch.object(evaluation_trial, "trusted_identity", return_value=None)
    permission = mocker.patch.object(evaluation_trial, "_can_use_model")
    trial = AgentEvaluationTrialRunRequest(agent_id=7, query="question", judge_model_id=9, evaluator_ids=[5])

    with pytest.raises(HTTPException) as exc:
        await evaluation_trial.trial_run(trial, object())

    assert exc.value.status_code == 401
    permission.assert_not_called()


@pytest.mark.asyncio
async def test_trial_run_without_model_use_permission_is_forbidden(mocker):
    mocker.patch.object(evaluation_trial, "trusted_identity", return_value={
        "kind": "session", "roles": ["USER"], "user_id": ACTOR.user_id, "tenant_id": ACTOR.tenant_id,
    })

    async def offload(_task, fn, *args, lane, owner):
        assert (lane, owner) == ("evaluation", "runtime")
        return fn(*args)

    mocker.patch.object(evaluation_trial, "run_blocking", side_effect=offload)
    mocker.patch.object(evaluation_trial, "_can_use_model", return_value=False)
    execute = mocker.patch.object(evaluation_trial, "_execute_trial")
    trial = AgentEvaluationTrialRunRequest(agent_id=7, query="question", judge_model_id=9, evaluator_ids=[5])

    with pytest.raises(HTTPException) as exc:
        await evaluation_trial.trial_run(trial, object())

    assert exc.value.status_code == 403
    assert "model:use" in exc.value.detail
    execute.assert_not_awaited()
