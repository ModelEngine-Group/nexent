# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Score a prepared Agent trial with Runtime's evaluator and model workers."""

import asyncio
from functools import partial

from contracts.agentos import ChatInvocation, ChatMessage, ChatOptions, EvaluationAgentResult
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from contracts.evaluation import AgentEvaluationTrialRunRequest
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.evaluation_scoring import EMPTY_ANSWER_REASON, _call_one_llm_evaluator, _score_with_evaluators
from infrastructure.model_adapter import get_adapter_from_config
from infrastructure.model_text import remove_think_blocks
from infrastructure.rdb.model_records import get_model_by_model_id
from infrastructure.rdb.trial_evaluators import read_published_trial_evaluators
from nexent.core.agents.prompt.auxiliary import compose_auxiliary_prompt
from nexent.core.concurrency import ManagedTaskSpec, run_blocking
from runtime.model.service import ModelService
from runtime.thread_management import runtime_thread_manager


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
    evaluators = read_published_trial_evaluators(evaluator_ids, actor.tenant_id)
    if not evaluators:
        raise AppException(
            ErrorCode.AGENT_EVALUATION_EVALUATOR_REQUIRED,
            "At least one published evaluator is required for a trial run.",
        )

    if result.answer.strip():
        scores, reasons = _score_with_evaluators(
            evaluators, compose_auxiliary_prompt(trial.language, "evaluation_judge").system,
            actor.tenant_id, trial.query, "", result.answer, trial.judge_model_id,
            runtime_events=result.events, user_id=actor.user_id, submit_judge=_submit_judge,
            call_judge=partial(_call_one_llm_evaluator, invoke_chat_prompt=_invoke_judge),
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
    payload = ChatInvocation(
        model_id=model_id,
        input=[ChatMessage(role="system", content=system_prompt), ChatMessage(role="user", content=user_prompt)],
        options=ChatOptions(temperature=0.3, top_p=0.95),
    )
    model_service = ModelService(get_model_by_model_id, get_adapter_from_config)
    response = asyncio.run(model_service.invoke(payload, ServicePrincipal(user_id, tenant_id)))
    content = response.output.get("content") if isinstance(response.output, dict) else None
    return remove_think_blocks(content).strip() if isinstance(content, str) else ""
