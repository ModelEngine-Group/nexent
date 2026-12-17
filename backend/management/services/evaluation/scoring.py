# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Bind the shared scoring engine to Management's evaluation workers."""

from infrastructure import evaluation_scoring as scoring
from infrastructure.evaluation_scoring import (
    _scan_evaluator_introspection as _scan_evaluator_introspection,
    validate_code_evaluator as validate_code_evaluator,
    _is_all_pass as _is_all_pass,
    _format_runtime_context as _format_runtime_context,
    _group_events_by_step as _group_events_by_step,
    _truncate_actual_answer as _truncate_actual_answer,
    _classify_step_event as _classify_step_event,
    _trim_content as _trim_content,
    _distribute_budget_and_trim as _distribute_budget_and_trim,
    _format_step_text as _format_step_text,
    _format_stats_summary as _format_stats_summary,
    _extract_token_count as _extract_token_count,
    _extract_runtime_stats as _extract_runtime_stats,
    _format_conversation_history as _format_conversation_history,
    _build_evaluator_prompt as _build_evaluator_prompt,
    _run_code_evaluators as _run_code_evaluators,
    _collect_llm_results as _collect_llm_results,
)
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
        *args, submit_judge=_submit_judge, call_judge=_call_one_llm_evaluator, **kwargs,
    )
