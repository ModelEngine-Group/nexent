# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Score a prepared Agent trial with Runtime's evaluator and model workers."""

import asyncio
from functools import partial

from agentos.protocol import ChatOptions, EvaluationAgentResult
from contracts.constants.environment import EVALUATOR_CODE_SCORING_TIMEOUT_SECONDS
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from contracts.evaluation.requests import AgentEvaluationTrialRunRequest
from agentos.identity import ServicePrincipal
from nexent.core.agents.evaluation.scoring import EMPTY_ANSWER_REASON, _call_one_llm_evaluator, _score_with_evaluators
from nexent.core.model_service.adapters.factory import get_adapter_from_config
from nexent.core.models.response_text import remove_think_blocks
from infrastructure.rdb.model_invocation import read_invocation_model
from infrastructure.rdb.trial_evaluators import read_published_trial_evaluators
from nexent.core.agents.prompt.auxiliary import compose_auxiliary_prompt
from nexent.core.concurrency import ManagedTaskSpec, run_blocking
from runtime.model.chat import invoke_chat_prompt
from runtime.model.inference import ModelService
from runtime.execution.threads import runtime_thread_manager


def _require_trial_evaluators(evaluator_ids: list[int] | None, tenant_id: str) -> dict[int, dict]:
    evaluators = read_published_trial_evaluators(evaluator_ids, tenant_id) if evaluator_ids else {}
    if not evaluators:
        raise AppException(
            ErrorCode.AGENT_EVALUATION_EVALUATOR_REQUIRED,
            "At least one published evaluator is required for a trial run.",
        )
    return evaluators


async def resolve_trial_evaluator_ids(evaluator_ids: list[int] | None, actor: ServicePrincipal) -> list[int]:
    evaluators = await run_blocking(
        "evaluation-trial-evaluators", _require_trial_evaluators, evaluator_ids, actor.tenant_id,
        lane="evaluation", owner="runtime",
    )
    return list(evaluators)


async def score_evaluation_trial(
    trial: AgentEvaluationTrialRunRequest,
    result: EvaluationAgentResult,
    evaluator_ids: list[int],
    actor: ServicePrincipal,
) -> dict:
    return await run_blocking(
        "agent-evaluation-trial-score", _score_trial, trial, result, evaluator_ids, actor,
        lane="evaluation", owner="runtime",
    )


def _score_trial(
    trial: AgentEvaluationTrialRunRequest,
    result: EvaluationAgentResult,
    evaluator_ids: list[int],
    actor: ServicePrincipal,
) -> dict:
    evaluators = _require_trial_evaluators(evaluator_ids, actor.tenant_id)

    if result.answer.strip():
        scores, reasons = _score_with_evaluators(
            evaluators, compose_auxiliary_prompt(trial.language, "evaluation_judge").system,
            actor.tenant_id, trial.query, "", result.answer, trial.judge_model_id,
            runtime_events=result.events, user_id=actor.user_id, submit_judge=_submit_judge,
            call_judge=partial(_call_one_llm_evaluator, invoke_chat_prompt=_invoke_judge),
            # Keep the trial's sandbox timeout in sync with the deployment
            # configuration instead of the SDK default — formal runs already
            # pass this through Management's scoring shim.
            code_timeout_seconds=EVALUATOR_CODE_SCORING_TIMEOUT_SECONDS,
        )
    else:
        names = [evaluator["name"] for evaluator in evaluators.values() if evaluator.get("name")]
        scores = dict.fromkeys(names, 0.0)
        reasons = dict.fromkeys(names, EMPTY_ANSWER_REASON)
    return {"query": trial.query, "answer": result.answer, "scores": scores, "reasons": reasons}


def _submit_judge(fn, *args, **kwargs):
    return runtime_thread_manager.submit(
        "evaluation-judge",
        ManagedTaskSpec(task_name="agent-evaluation-judge", owner="runtime"),
        fn, *args, **kwargs,
    )


def _invoke_judge(*, model_id: int, system_prompt: str, user_prompt: str, user_id: str, tenant_id: str) -> str:
    model_service = ModelService(read_invocation_model, get_adapter_from_config)
    content = asyncio.run(invoke_chat_prompt(
        model_id=model_id, system_prompt=system_prompt, user_prompt=user_prompt, user_id=user_id, tenant_id=tenant_id,
        options=ChatOptions(temperature=0.3, top_p=0.95), model_service=model_service,
    ))
    return remove_think_blocks(content).strip()
