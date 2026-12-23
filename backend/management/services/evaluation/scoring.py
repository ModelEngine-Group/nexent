# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Bind the shared scoring engine to Management's evaluation workers."""

from contracts.constants.environment import EVALUATOR_CODE_SCORING_TIMEOUT_SECONDS

from nexent.core.agents.evaluation import scoring
from management.services.model.runtime_api import invoke_chat_prompt_in_worker
from management.thread_management import config_thread_manager
from nexent.core.concurrency import ManagedTaskSpec


def _call_one_llm_evaluator(*args, **kwargs):
    return scoring._call_one_llm_evaluator(*args, invoke_chat_prompt=invoke_chat_prompt_in_worker, **kwargs)


def _submit_judge(fn, *args, **kwargs):
    return config_thread_manager.submit(
        "model-tool-io", ManagedTaskSpec(task_name="agent-evaluation-judge", owner="management"), fn, *args, **kwargs,
    )


def _score_with_evaluators(*args, **kwargs):
    return scoring._score_with_evaluators(
        *args, submit_judge=_submit_judge, call_judge=_call_one_llm_evaluator,
        code_timeout_seconds=EVALUATOR_CODE_SCORING_TIMEOUT_SECONDS, **kwargs,
    )
