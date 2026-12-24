# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from typing import Any, Callable

from agentos.protocol import EvaluationAgentResult, EvaluationAgentRun
from contracts.errors.codes import ErrorCode
from contracts.constants.constants import DEFAULT_PASS_THRESHOLD
from contracts.evaluation.requests import EvalCaseStatus, EvalPassStatus, EvalRunStatus
from contracts.errors.exceptions import AppException
from agentos.errors import RuntimeUpstreamError

import asyncio
import json
import threading
import uuid
from collections import defaultdict
from datetime import datetime
from statistics import mean

from management.db.evaluation.runs import agent_evaluation_exists, create_agent_evaluation_cases, get_agent_evaluation, list_agent_evaluation_cases, touch_agent_evaluation, update_agent_evaluation_case_result, update_agent_evaluation_status
from infrastructure.rdb.client import get_db_session
from management.db.models import ModelRecord
from management.db.evaluation.sets import get_evaluation_set_cases_all, materialize_virtual_evaluation_set_for_run
from management.db.evaluation.evaluator import get_evaluator
from nexent.core.agents.evaluation.scoring import EMPTY_ANSWER_REASON as _EMPTY_ANSWER_REASON
from management.services.evaluation.common import logger
from management.services.evaluation.dispatch import EvaluationSubmissionError
from management.services.model.runtime_api import invoke_chat_prompt_in_worker
from nexent.core.agents.prompt.auxiliary import compose_auxiliary_prompt

# Refresh interval for the run heartbeat while cases execute.  Kept well below
# the maintenance reaper's stale threshold so active runs are never reaped.
EVALUATION_HEARTBEAT_INTERVAL_SECONDS = 60

# Reason recorded for every evaluator when the agent produced no final answer.

# Message recorded when a turn is skipped because an earlier turn in the same
# session failed: continuing would send the next turn a history whose
# assistant reply is missing.
_PRIOR_TURN_FAILED_REASON = "Skipped: a previous turn in this session failed"

# Observer event shapes that mark an aborted agent run, one per agent core:
# - smolagents emits ``{"type": "error", "retryable": false, ...}`` right
#   before a run aborts (model invocation failure, protocol exhaustion).
# - jiuwen emits ``{"type": "run_terminal", "status": "failed", "error": ...}``
#   as the run's terminal event.
_ERROR_EVENT_TYPE = "error"
_RUN_TERMINAL_EVENT_TYPE = "run_terminal"


class AgentRunTerminalError(Exception):
    """The agent run aborted before producing an answer.

    Raised when the agent produced no final answer AND its event stream ends
    with a terminal failure event (a smolagents non-retryable error event, or
    a jiuwen failed ``run_terminal`` event — model invocation failure, model
    output protocol exhaustion, sandbox failure). This distinguishes a broken
    agent execution from an agent that legitimately answered nothing.
    """


def _is_llm_related_error(exc: Exception) -> bool:
    error_str = str(exc).lower()
    llm_keywords = [
        "openai",
        "api",
        "llm",
        "model",
        "completion",
        "chat",
        "connection",
        "timeout",
        "rate limit",
        "authentication",
        "invalid response",
        "async invoke",
        "jiuwen",
        "sdk",
        "schedule new futures",
        "interpreter shutdown",
    ]
    return any(keyword in error_str for keyword in llm_keywords)


def _runtime_upstream_detail(exc: "RuntimeUpstreamError") -> str:
    """Render a compact readable detail for a runtime upstream failure.

    Keeps the HTTP status plus a short body excerpt (runtime 401/5xx bodies
    carry structured codes such as TOKEN_EXPIRED that identify the failure).
    """
    content = getattr(exc, "content", b"")
    if isinstance(content, (bytes, bytearray)):
        text = content.decode("utf-8", "replace")
    else:
        text = str(content or "")
    return f"HTTP {exc.status_code}: {text[:300]}".strip()


def _generate_friendly_error_message(
    exc: Exception,
    default_msg: str,
    model_id: int | None = None,
    tenant_id: str | None = None,
    language: str = "zh",
    *,
    user_id: str | None = None,
) -> str:
    # Runtime upstream failures carry their own structured detail; surface it
    # directly instead of routing through the LLM rephraser (whose keyword
    # filter never matches "Runtime service returned HTTP 401").
    if isinstance(exc, RuntimeUpstreamError):
        return f"Runtime call failed: {_runtime_upstream_detail(exc)}"
    if isinstance(exc, AgentRunTerminalError):
        # The SDK already rendered a user-facing message for this failure;
        # rephrasing it through the judge model would only blur the cause.
        return default_msg
    if not model_id or not user_id or not tenant_id or not _is_llm_related_error(exc):
        return default_msg
    try:
        prompt = compose_auxiliary_prompt(
            language, "evaluation_error", {"error_message": str(exc)[:500]}
        )
        response = invoke_chat_prompt_in_worker(
            model_id=model_id,
            user_prompt=prompt.user,
            system_prompt=prompt.system,
            tenant_id=tenant_id,
            user_id=user_id,
        )
        return (response or "").strip() or default_msg
    except Exception as llm_exc:
        logger.warning("Failed to generate friendly error message: %r", llm_exc)
        return default_msg


def _make_background_done_callback(
    tenant_id: str, user_id: str, agent_evaluation_id: int, language: str = "zh"
):
    def callback(future):
        if future.cancelled():
            return
        exc = future.exception()
        if isinstance(exc, EvaluationSubmissionError):
            logger.warning("Evaluation %s remains eligible for redispatch", agent_evaluation_id)
            return
        if exc is not None:
            logger.exception(
                "Background evaluation run failed (id=%s): %r", agent_evaluation_id, exc
            )
            friendly_msg = _generate_friendly_error_message(
                exc, str(exc), language=language
            )
            try:
                update_agent_evaluation_status(
                    agent_evaluation_id=agent_evaluation_id,
                    tenant_id=tenant_id,
                    status=EvalRunStatus.FAILED,
                    updated_by=user_id,
                    error_message=friendly_msg,
                    expected_status=EvalRunStatus.PENDING,
                )
            except Exception as update_exc:
                logger.error(
                    "Failed to write FAILED status for run %d: %r",
                    agent_evaluation_id,
                    update_exc,
                )

    return callback


async def _run_agent_to_final_answer(
    agent_id: int,
    tenant_id: str,
    user_id: str,
    query: str,
    version_no: int,
    history: list[dict[str, Any]] | None = None,
    conversation_id: int | None = None,
    process: dict | None = None,
) -> tuple[str, list[dict]]:
    """Run agent once; return (final_answer_text, [all_observer_events])."""
    from management.services.agent.runtime.client import forward_evaluation_case

    result = await forward_evaluation_case(
        EvaluationAgentRun(
            agent_id=agent_id, version_no=version_no, query=query, history=history,
            conversation_id=conversation_id if conversation_id is not None else 0,
        ),
        user_id,
        tenant_id,
    )
    if process is not None:
        process.update(process_summary(result.execution_id, result.events))
    return result.answer, result.events



def _evaluation_conversation_id(agent_evaluation_id: int, case_id: int) -> int:
    """Return a stable, evaluation-only conversation key for run management."""
    # Evaluation runs do not represent user conversations.  A reserved
    # negative integer keeps each case isolated while preserving the existing
    # integer AgentRequest contract.
    return -((int(agent_evaluation_id) << 64) | int(case_id))


def _build_evaluator_thresholds(evaluators: dict) -> dict:
    """Build ``{name: pass_threshold}`` map from the per-run evaluator cache.

    Values are floats; non-numeric / blank entries are skipped so legacy
    evaluator rows with null thresholds fall through to the global DEFAULT
    inside ``_is_all_pass``.
    """
    return {
        str(ev["name"]): float(ev.get("pass_threshold", DEFAULT_PASS_THRESHOLD))
        for ev in evaluators.values()
        if isinstance(ev, dict) and ev.get("name")
    }


def _determine_case_pass_status(score: Any, thresholds: dict) -> str:
    """Map a per-case score to PASS / FAIL using the run's threshold map.

    Dict-score path delegates to ``_is_all_pass``; scalar legacy path
    (semantic_fallback returns score == 1 on success) treats scalar 1 as
    PASS; anything else → FAIL.
    """
    if not isinstance(score, dict):
        # Scalar legacy path (semantic_fallback returns score == 1 on
        # success).  Non-dict scalar 1 → PASS; anything else → FAIL.
        return EvalPassStatus.PASS if score == 1 else EvalPassStatus.FAIL
    if _is_all_pass(score, thresholds):
        return EvalPassStatus.PASS
    return EvalPassStatus.FAIL


def _compute_case_average_score(score: Any) -> float:
    """Compute the per-case average score for run-level aggregation.

    Dict scores: arithmetic mean of all numeric values (0.0 when empty).
    Scalar scores: pass through as float.
    """
    if not isinstance(score, dict):
        return float(score)
    vals = [v for v in score.values() if isinstance(v, (int, float))]
    return sum(vals) / len(vals) if vals else 0.0


def process_summary(execution_id, events):
    """Keep only facts from this attempt, without prompts, arguments or result bodies."""
    from hashlib import sha256

    # Calls and results are separate observer events. Compare in dispatch order,
    # even when concurrent calls to the same tool finish in reverse order.
    calls, by_id, results = [], {}, {}
    total = 0
    complete = bool(execution_id and events)
    for event in events or ():
        key = event.get("tool_call_id")
        if event.get("type") == "tool_result":
            if not key or key not in by_id or key in results:
                complete = False
            else:
                results[key] = event
        elif event.get("type") == "tool":
            total += 1
            if not event.get("tool_name") or total > 100:
                complete = False
                continue
            calls.append((total, event))
            if key:
                if key in by_id:
                    complete = False
                    by_id[key] = False
                else:
                    by_id[key] = True
                if "result" in event:
                    results[key] = event

    steps, previous = [], {}
    for order, event in calls:
        name = str(event["tool_name"])
        key = event.get("tool_call_id")
        outcome = (results.get(key, {}) if by_id.get(key) else {}) if key else event
        step = {"order": order, "name": name[:128]}
        arguments = event.get("tool_arguments", event.get("arguments"))
        for value, field in ((arguments, "parameters_changed"), (outcome.get("result"), "result_changed")):
            if value is None:
                complete = False
                previous.pop((name, field), None)
                continue
            digest = sha256(json.dumps(value, sort_keys=True).encode()).digest()
            if (name, field) in previous:
                step[field] = digest != previous[name, field]
            previous[name, field] = digest
        if isinstance(outcome.get("is_error"), bool):
            step["success"] = not outcome["is_error"]
        else:
            complete = False
        steps.append(step)
    return dict(execution_id=execution_id, tool_calls=total, steps=steps, complete=complete)


def aggregate_results(results):
    valid = [(score, status) for score, status in results if score is not None]
    return (mean(score for score, _ in valid) if valid else None,
            sum(status == EvalPassStatus.PASS for _, status in valid),
            sum(status == EvalPassStatus.FAIL for _, status in valid))


def _summarize_judge_failures(score: Any, reason: Any) -> str:
    """Summarize judge-evaluation failures (``None`` scores) for the case row.

    ``_call_one_llm_evaluator`` records a failed judge evaluation as a ``None``
    score with a ``"Judge evaluation failed: ..."`` reason.  This helper turns
    those entries into one explicit ``error_message`` (``"<name> (<reason>)"``
    per failed evaluator) so a broken judge can be told apart from a genuinely
    low score.  Returns an empty string when every evaluator produced a
    numeric score.  The message is clamped to keep the row write small.
    """
    if not isinstance(score, dict):
        return ""
    reason_map = reason if isinstance(reason, dict) else {}
    failed = [
        f"{name} ({reason_map.get(name, 'judge produced no score')})"
        for name, value in score.items()
        if value is None
    ]
    if not failed:
        return ""
    return ("Judge evaluation failed: " + "; ".join(failed))[:2000]


def _extract_terminal_agent_error(events: list[dict] | None) -> str | None:
    """Return the terminal agent-run error message from observer events.

    Two event shapes mark an aborted run, one per agent core:

    * smolagents — ``{"type": "error", ..., "retryable": false}`` emitted
      right before a run aborts (model invocation failures, model output
      protocol exhaustion, sandbox failures).  Retryable events (MCP step
      failures) are ignored because the agent loop keeps running after them
      and may still produce an answer.
    * jiuwen — ``{"type": "run_terminal", "status": "failed", "error": ...}``
      emitted as the run's terminal event, carrying a public error payload.

    When the run also produced no final answer, the LAST terminal signal in
    stream order carries the run's cause.
    """
    failure: str | None = None
    for data in events or []:
        if not isinstance(data, dict):
            continue
        if data.get("type") == _ERROR_EVENT_TYPE and not data.get("retryable"):
            content = str(data.get("content") or "").strip()
            code = str(data.get("error_code") or "").strip()
            failure = (
                content
                or (f"Agent run error ({code})" if code else "Agent run error")
            )
        elif data.get("type") == _RUN_TERMINAL_EVENT_TYPE and data.get("status") == "failed":
            error = data.get("error")
            message = str(error.get("safe_message") or "").strip() if isinstance(error, dict) else ""
            end_reason = str(data.get("end_reason") or "").strip()
            failure = (
                message
                or (f"Agent run failed ({end_reason})" if end_reason else "Agent run failed")
            )
    return failure


def _execute_single_case(
    tenant_id: str,
    user_id: str,
    agent_id: int,
    agent_version_no: int,
    case: dict[str, Any],
    run: dict[str, Any],
    judge_model_id: int,
    evaluators: dict[int, dict[str, Any]],
    judge_system_prompt: str,
    context_window: int = 4096,
    history: list[dict[str, Any]] | None = None,
    stop_check: Callable[[], bool] | None = None,
) -> tuple[float, str, list[dict] | None, bool, str]:
    """Run a single evaluation case end-to-end and persist the result.

    ``stop_check`` is polled by the scoring layer (sandbox children and
    remaining evaluators) so a run deleted mid-case stops scoring early
    instead of burning the per-evaluator timeouts.

    Pipeline
    --------
    1. Mark the case RUNNING (so the UI shows it as in-progress and subsequent
       scheduler sweeps do not re-pick it).
    2. Run the target agent via ``_evaluate_query``. The per-case managed
       worker is synchronous, so ``asyncio.run()`` provides its event loop.
       LLM evaluators fan out through the Management model lane.
    3. Build the ``{evaluator_name: pass_threshold}`` map from the evaluator
       rows already loaded for this run (one-time map per case, zero DB calls
       here).  Names missing from the map fall back to ``DEFAULT_PASS_THRESHOLD``
       inside ``_is_all_pass``.
    4. Judge-failure guard: when any LLM judge failed to produce a usable
       verdict (``None`` score), write the case FAILED with an explicit
       ``error_message`` instead of a fake zero-score COMPLETED row that is
       indistinguishable from a poor answer.
    5. Write COMPLETED + score + pass_status + predict + reason back to the
       case row.  The score dict is passed RAW to SQLAlchemy because the
       column type is JSONB – ``json.dumps(score)`` before would store a
       JSON *string* inside JSONB and break every ``isinstance(score, dict)``
       downstream;  that bug is explicitly documented here to prevent regressions.
       When the agent produced no answer AND its event stream ends with a
       non-retryable error event, the case is marked FAILED instead (see
       ``AgentRunTerminalError``): a broken agent execution must not be
       recorded as a completed 0-score case.
    6. Return ``(average_score, answer_text, events, failed, pass_status)`` —
       the average is consumed by the run-iteration wrapper for multi-turn
       session history and final overall score; ``failed`` tells that wrapper
       to stop the session instead of continuing with a missing assistant
       reply, and the verdict feeds the run-level pass/fail counters so they
       match per-case pass decisions.

    Logging strategy: DEBUG logs only for per-case success (INFO-level would
    blow up at 1000+ case runs) and a full exception trace with structured
    context on any failure.  No logs sit inside per-evaluator loops.
    """
    case_id = case["agent_evaluation_case_id"]
    # Mark the row RUNNING BEFORE the call so a concurrent worker sweep never
    # claims the same case twice (see the scheduler's "pending only" filter).
    update_agent_evaluation_case_result(
        agent_evaluation_case_id=case_id,
        tenant_id=tenant_id,
        status=EvalCaseStatus.RUNNING,
        updated_by=user_id,
    )
    inputs = case["inputs"] or {}
    query = inputs.get("query", "")
    label = case.get("label") or {}
    expected_answer = label.get("answer", "") or ""

    process = {}
    try:
        # _evaluate_query is async so each case thread owns a private event
        # loop.  This avoids blocking the whole worker pool on one long agent
        # run, and keeps per-case errors isolated.
        answer_text, events, score, reason = asyncio.run(
            _evaluate_query(
                tenant_id=tenant_id,
                user_id=user_id,
                agent_id=agent_id,
                agent_version_no=agent_version_no,
                query=query,
                judge_model_id=judge_model_id,
                evaluators=evaluators,
                judge_system_prompt=judge_system_prompt,
                language=run.get("language", "zh"),
                context_window=context_window,
                history=history if history else None,
                expected=expected_answer,
                requirements=label.get("requirements"),
                process=process,
                conversation_id=_evaluation_conversation_id(
                    run["agent_evaluation_id"], case_id
                ),
                stop_check=stop_check,
            )
        )
        if not str(answer_text or "").strip():
            terminal_error = _extract_terminal_agent_error(events)
            if terminal_error:
                # The agent run aborted (model failure, protocol exhaustion,
                # sandbox failure) instead of answering.  Raise so the case is
                # recorded as FAILED with the cause, not as a 0-score answer.
                raise AgentRunTerminalError(terminal_error)
        predict = {"answer": answer_text, "process": process}
        # Threshold map: build from the per-run evaluator cache (delegated to
        # ``_build_evaluator_thresholds`` so the same map can be reused by the
        # analysis-report path).
        thresholds = _build_evaluator_thresholds(evaluators)

        judge_failure = _summarize_judge_failures(score, reason)
        if judge_failure:
            # A failed judge (None score) leaves the case without a
            # trustworthy verdict; the row must say WHY it failed instead of
            # storing a silent zero that reads as a bad answer.
            logger.warning(
                "Evaluation case judge failure run_id=%s case_id=%s tenant=%s agent_id=%s judge_model=%s: %s",
                run.get("agent_evaluation_id"),
                case_id,
                tenant_id,
                agent_id,
                judge_model_id,
                judge_failure,
            )
            update_agent_evaluation_case_result(
                agent_evaluation_case_id=case_id,
                tenant_id=tenant_id,
                status=EvalCaseStatus.FAILED,
                predict=predict,
                score=score,
                pass_status=EvalPassStatus.FAIL,
                error_message=judge_failure,
                reason=str(json.dumps(reason) if isinstance(reason, dict) else reason),
                updated_by=user_id,
            )
            # The agent DID answer (judge side failed), so the session may
            # continue: keep the answer for multi-turn history, failed=False.
            return 0.0, answer_text, events, False, EvalPassStatus.FAIL

        from math import isfinite

        values = list(score.values()) if isinstance(score, dict) else [score]
        if not values or not all(type(v) in (int, float) and isfinite(v) for v in values):
            raise ValueError("unscorable_result")
        # CRITICAL: do NOT json.dumps(score).  agent_evaluation_case_t.score
        # is JSONB and SQLAlchemy serialises Python dicts for us.  Pre-
        # serialising would create a JSON-string-inside-JSONB double-wrap.
        pass_status = _determine_case_pass_status(score, thresholds)
        update_agent_evaluation_case_result(
            agent_evaluation_case_id=case_id,
            tenant_id=tenant_id,
            status=EvalCaseStatus.COMPLETED,
            predict=predict,
            score=score,
            pass_status=pass_status,
            reason=str(json.dumps(reason) if isinstance(reason, dict) else reason),
            updated_by=user_id,
        )
        avg = _compute_case_average_score(score)
        logger.debug(
            "_execute_single_case: case_id=%s run_id=%s agent_id=%s judge_model=%s "
            "score_avg=%s pass_status=%s evaluator_count=%s answer_len=%s",
            case_id,
            run.get("agent_evaluation_id"),
            agent_id,
            judge_model_id,
            avg,
            pass_status,
            len(thresholds),
            len(answer_text or ""),
        )
        return avg, answer_text, events, False, pass_status

    except Exception as exc:
        # Structured error log so we can group by tenant / run / case in
        # log observability dashboards.  The traceback is kept via
        # logger.exception for the stack, and the user-facing case error
        # column stores a friendly non-stack version.
        logger.exception(
            "Evaluation case failed run_id=%s case_id=%s tenant=%s agent_id=%s judge_model=%s: %r",
            run.get("agent_evaluation_id"),
            case_id,
            tenant_id,
            agent_id,
            judge_model_id,
            exc,
        )
        friendly_msg = _generate_friendly_error_message(
            exc,
            str(exc),
            model_id=judge_model_id,
            tenant_id=tenant_id,
            user_id=user_id,
            language=run.get("language", "zh"),
        )
        update_agent_evaluation_case_result(
            agent_evaluation_case_id=case_id,
            tenant_id=tenant_id,
            status=EvalCaseStatus.FAILED,
            predict={"process": process},
            error_message=friendly_msg,
            updated_by=user_id,
        )
        return 0.0, "", [], True, EvalPassStatus.FAIL


def _setup_no_set_and_execute(
    tenant_id: str,
    user_id: str,
    agent_id: int,
    agent_version_no: int,
    judge_model_id: int,
    evaluator_ids: list,
    field_mappings: dict,
    query_count: int,
    language: str,
    agent_evaluation_id: int,
):
    """Background task: generate test queries via LLM, create virtual set, then execute."""
    try:
        # Resolve a suitable LLM model for query generation
        gen_model_id = judge_model_id
        try:
            with get_db_session() as gs:
                models = (
                    gs.query(ModelRecord)
                    .filter(ModelRecord.tenant_id == tenant_id)
                    .all()
                )
                judge_is_llm = any(
                    m.model_id == judge_model_id
                    and getattr(m, "model_type", "") == "llm"
                    for m in models
                )
                if not judge_is_llm:
                    llm_models = sorted(
                        [m for m in models if getattr(m, "model_type", "") == "llm"],
                        key=lambda x: x.model_id or 0,
                        reverse=True,
                    )
                    if llm_models:
                        gen_model_id = llm_models[0].model_id
        except Exception as exc:
            logger.warning("Model fallback check failed: %s", exc)

        # AI generates test queries
        queries = _generate_test_queries(
            agent_id=agent_id,
            tenant_id=tenant_id,
            model_id=gen_model_id,
            query_count=query_count,
            language=language,
            user_id=user_id,
        )

        # Create virtual evaluation set
        timestamp = datetime.now().strftime("%m-%d %H:%M")
        set_name = f"[No-Set] {timestamp}-{uuid.uuid4().hex[:4]}"
        cases = [
            {"inputs": {"query": q.strip()}, "label": {"answer": ""}, "order_no": i}
            for i, q in enumerate(queries)
        ]
        evaluation_set_id = materialize_virtual_evaluation_set_for_run(
            tenant_id=tenant_id,
            name=set_name,
            cases=cases,
            created_by=user_id,
            agent_evaluation_id=agent_evaluation_id,
        )
        set_cases = get_evaluation_set_cases_all(
            evaluation_set_id=evaluation_set_id, tenant_id=tenant_id
        )

        # Create cases in agent_evaluation_case table
        create_agent_evaluation_cases(
            tenant_id=tenant_id,
            agent_evaluation_id=agent_evaluation_id,
            set_cases=set_cases,
            created_by=user_id,
        )

        # Claim and schedule the evaluation through Management.
        _dispatch_agent_evaluation_run(
            agent_evaluation_id=agent_evaluation_id,
            user_id=user_id,
            tenant_id=tenant_id,
        )
    except EvaluationSubmissionError:
        logger.warning("Evaluation %s remains eligible for redispatch", agent_evaluation_id)
    except RuntimeUpstreamError as exc:
        # Distinguish runtime dispatch failures (auth windows, runtime 5xx)
        # from query-generation failures so the persisted error_message
        # reflects the actual broken segment instead of a fixed string.
        detail = _runtime_upstream_detail(exc)
        logger.exception("No-set dispatch failed for run %d: %s", agent_evaluation_id, detail)
        update_agent_evaluation_status(
            agent_evaluation_id=agent_evaluation_id,
            tenant_id=tenant_id,
            status=EvalRunStatus.FAILED,
            error_message=f"Runtime dispatch failed: {detail}",
            updated_by=user_id,
            expected_status=EvalRunStatus.PENDING,
        )
    except Exception as exc:
        logger.exception("No-set setup failed for run %d", agent_evaluation_id)
        update_agent_evaluation_status(
            agent_evaluation_id=agent_evaluation_id,
            tenant_id=tenant_id,
            status=EvalRunStatus.FAILED,
            error_message=f"Failed to generate test queries: {type(exc).__name__}: {exc}"[:500],
            updated_by=user_id,
            expected_status=EvalRunStatus.PENDING,
        )


def _preload_evaluators_for_run(run: dict, tenant_id: str) -> dict[int, dict[str, Any]]:
    """Preload PUBLISHED evaluators from the run's evaluator_config."""
    evaluators: dict[int, dict[str, Any]] = {}
    raw_config = run.get("evaluator_config")
    if isinstance(raw_config, dict) and raw_config.get("evaluator_ids"):
        for eid in raw_config["evaluator_ids"]:
            ev = get_evaluator(eid, tenant_id)
            if ev and ev.get("status") == "PUBLISHED":
                evaluators[eid] = ev
    return evaluators


def _resolve_judge_context_window(judge_model_id: int, tenant_id: str) -> int:
    """Resolve judge model context window, defaulting to 4096."""
    context_window = 4096
    with get_db_session() as s:
        model_row = (
            s.query(ModelRecord)
            .filter(
                ModelRecord.model_id == judge_model_id,
                ModelRecord.tenant_id == tenant_id,
            )
            .first()
        )
        if model_row and getattr(model_row, "context_window_tokens", None):
            context_window = model_row.context_window_tokens
    return context_window


def _load_all_evaluation_cases(agent_evaluation_id: int, tenant_id: str) -> list[dict]:
    """Load ALL evaluation cases with pagination (page size 200)."""
    all_cases: list[dict] = []
    offset = 0
    while True:
        batch = list_agent_evaluation_cases(
            agent_evaluation_id=agent_evaluation_id,
            tenant_id=tenant_id,
            limit=200,
            offset=offset,
        )
        page_items = (
            batch.get("items", []) if isinstance(batch, dict) else (batch or [])
        )
        if not page_items:
            break
        all_cases.extend(page_items)
        offset += len(page_items)
    return all_cases


def _group_cases_by_session(all_cases: list[dict]) -> dict[str, list[dict]]:
    """Group cases by session_id for multi-turn support."""
    sessions: dict[str, list[dict]] = defaultdict(list)
    for c in all_cases:
        sid = c.get("session_id") or f"__single__{c['agent_evaluation_case_id']}"
        sessions[sid].append(c)
    return sessions


def _start_heartbeat(agent_evaluation_id: int, tenant_id: str) -> str | None:
    """Register and start one managed heartbeat service thread for a run.

    Thread creation must go through the ThreadManager (the
    ``test_thread_creation_gate`` architecture test forbids raw
    ``threading.Thread`` calls outside ``sdk/nexent/core/concurrency``).
    ``register_service`` always builds the managed task spec with
    ``pass_cancel_event=True``, so the manager injects its cancel event as
    the loop's first argument; ``cancel()`` sets it, stopping the loop.

    The heartbeat only keeps ``update_time`` fresh so the maintenance reaper
    does not fail an active run; it is auxiliary, never load-bearing.  When
    the heartbeat lane is full, degrade to running without it (warning
    logged) instead of failing the evaluation; a run without heartbeat may
    then be reaped as stale once a single case outlives ``reap_stale_runs``.
    """
    from management.thread_management import config_thread_manager
    from nexent.core.concurrency import ManagedThreadSpec, ThreadCapacityExceeded

    try:
        execution = config_thread_manager.register_service(
            ManagedThreadSpec(
                task_name=f"evaluation-heartbeat-{agent_evaluation_id}",
                owner="management.services.evaluation.execution",
                lane="evaluation-heartbeat",
                daemon=True,
            ),
            _heartbeat_loop,
            agent_evaluation_id,
            tenant_id,
        )
    except ThreadCapacityExceeded as exc:
        logger.warning(
            "Evaluation heartbeat lane is full; run %s continues without a "
            "heartbeat and may be reaped as stale if a single case "
            "outlives the reaper window: %r",
            agent_evaluation_id,
            exc,
        )
        return None
    config_thread_manager.start_service(execution.execution_id)
    return execution.execution_id


def _stop_heartbeat(execution_id: str | None) -> None:
    """Stop one managed heartbeat thread without blocking the executor.

    ``None`` means the heartbeat never started (its lane was full), so
    there is nothing to stop.
    """
    if execution_id is None:
        return
    from management.thread_management import config_thread_manager

    config_thread_manager.cancel(
        execution_id,
        reason="evaluation run finished",
        wait_timeout=5,
        mark_stuck_on_timeout=False,
    )


def _heartbeat_loop(
    stop_event: threading.Event,
    agent_evaluation_id: int,
    tenant_id: str,
    interval: float | None = None,
) -> None:
    """Refresh the run's ``update_time`` periodically until stopped or deleted."""
    wait_seconds = (
        EVALUATION_HEARTBEAT_INTERVAL_SECONDS if interval is None else interval
    )
    while not stop_event.wait(wait_seconds):
        try:
            if not touch_agent_evaluation(
                agent_evaluation_id=agent_evaluation_id, tenant_id=tenant_id
            ):
                return
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Evaluation heartbeat failed run_id=%s: %r", agent_evaluation_id, exc
            )


def execute_agent_evaluation_run(
    tenant_id: str,
    user_id: str,
    agent_evaluation_id: int,
    judge_model_id: int | None = None,
):
    run: dict[str, Any] = {}
    try:
        update_agent_evaluation_status(
            agent_evaluation_id=agent_evaluation_id,
            tenant_id=tenant_id,
            status=EvalRunStatus.RUNNING,
            updated_by=user_id,
            expected_status=EvalRunStatus.RUNNING,
        )
        run = get_agent_evaluation(
            agent_evaluation_id=agent_evaluation_id, tenant_id=tenant_id
        )
        agent_id = int(run["agent_id"])
        agent_version_no = int(run["agent_version_no"])
        if judge_model_id is None:
            judge_model_id = run.get("judge_model_id")
        if judge_model_id is None:
            raise AppException(ErrorCode.AGENT_EVALUATION_JUDGE_MODEL_REQUIRED)
        judge_model_id = int(judge_model_id)

        # Preload evaluators and judge template (loaded once, reused for all cases)
        evaluators = _preload_evaluators_for_run(run, tenant_id)
        if not evaluators:
            raise AppException(
                ErrorCode.AGENT_EVALUATION_EVALUATOR_REQUIRED,
                "No usable evaluator is configured for this run. "
                "Select at least one published evaluator and retry.",
            )
        judge_system_prompt = compose_auxiliary_prompt(
            run.get("language", "zh"), "evaluation_judge"
        ).system

        # Resolve judge model context window once (used for runtime_events trimming)
        context_window = _resolve_judge_context_window(judge_model_id, tenant_id)

        # Load ALL cases first, then group by session_id for multi-turn support.
        # This avoids splitting sessions across pages (which would reset history).
        all_cases = _load_all_evaluation_cases(agent_evaluation_id, tenant_id)
        sessions = _group_cases_by_session(all_cases)

        # Mid-case deletion signal: the per-case boundary check alone leaves
        # the current sandbox child and the remaining evaluators running for
        # a deleted evaluation; the scoring layer polls this and stops early.
        def _evaluation_was_deleted() -> bool:
            return not agent_evaluation_exists(
                agent_evaluation_id=agent_evaluation_id, tenant_id=tenant_id
            )

        scores: list[float] = []
        pass_count = 0
        fail_count = 0
        done_count = 0

        heartbeat_execution_id = _start_heartbeat(agent_evaluation_id, tenant_id)
        try:
            for sid in sorted(sessions):
                session_cases = sessions[sid]
                # Authoring already caps sessions at MAX_TURNS_PER_SESSION; any
                # legacy over-limit session is executed in full instead of
                # silently dropping turns.
                session_cases.sort(key=lambda c: c.get("turn_order", 0))
                history: list[dict[str, Any]] = []
                session_failed = False
                for c in session_cases:
                    if not agent_evaluation_exists(
                        agent_evaluation_id=agent_evaluation_id,
                        tenant_id=tenant_id,
                    ):
                        logger.info(
                            "Evaluation run %s was deleted; stopping execution",
                            agent_evaluation_id,
                        )
                        return
                    if session_failed:
                        # A failed turn leaves the session without its assistant
                        # reply; running later turns would score the agent against
                        # broken context.  Mark the remaining turns FAILED and skip
                        # execution instead of sending history with an empty reply.
                        update_agent_evaluation_case_result(
                            agent_evaluation_case_id=c["agent_evaluation_case_id"],
                            tenant_id=tenant_id,
                            status=EvalCaseStatus.FAILED,
                            pass_status=EvalPassStatus.FAIL,
                            error_message=_PRIOR_TURN_FAILED_REASON,
                            updated_by=user_id,
                        )
                        scores.append(0.0)
                        fail_count += 1
                    else:
                        case_score, answer_text, _events, case_failed, case_pass_status = _execute_single_case(
                            tenant_id=tenant_id,
                            user_id=user_id,
                            agent_id=agent_id,
                            agent_version_no=agent_version_no,
                            case=c,
                            run=run,
                            judge_model_id=judge_model_id,
                            evaluators=evaluators,
                            judge_system_prompt=judge_system_prompt,
                            context_window=context_window,
                            history=history if history else None,
                            stop_check=_evaluation_was_deleted,
                        )
                        scores.append(case_score)
                        if case_failed:
                            session_failed = True
                        if case_pass_status == EvalPassStatus.PASS:
                            pass_count += 1
                        else:
                            fail_count += 1
                        # Build conversation history for subsequent turns in this session
                        inputs = c.get("inputs") or {}
                        query = inputs.get("query", "")
                        history.append({"role": "user", "content": query})
                        history.append({"role": "assistant", "content": answer_text})
                    done_count += 1
                    update_agent_evaluation_status(
                        agent_evaluation_id=agent_evaluation_id,
                        tenant_id=tenant_id,
                        status=EvalRunStatus.RUNNING,
                        updated_by=user_id,
                        progress_done=done_count,
                        expected_status=EvalRunStatus.RUNNING,
                    )
        finally:
            _stop_heartbeat(heartbeat_execution_id)

        overall = float(mean(scores)) if scores else 0.0
        update_agent_evaluation_status(
            agent_evaluation_id=agent_evaluation_id,
            tenant_id=tenant_id,
            status=EvalRunStatus.COMPLETED,
            updated_by=user_id,
            score_overall=overall,
            progress_done=done_count,
            pass_count=pass_count,
            fail_count=fail_count,
            expected_status=EvalRunStatus.RUNNING,
        )
    except Exception as exc:
        logger.exception("Evaluation run failed: %r", exc)
        friendly_msg = _generate_friendly_error_message(
            exc,
            str(exc),
            model_id=judge_model_id,
            tenant_id=tenant_id,
            user_id=user_id,
            language=run.get("language", "zh"),
        )
        update_agent_evaluation_status(
            agent_evaluation_id=agent_evaluation_id,
            tenant_id=tenant_id,
            status=EvalRunStatus.FAILED,
            updated_by=user_id,
            error_message=friendly_msg,
            expected_status=EvalRunStatus.RUNNING,
        )


from typing import Any

from management.services.evaluation.case_generation import _generate_test_queries
from management.services.evaluation.rules import _is_all_pass
from management.services.evaluation.scoring import _score_with_evaluators


async def _evaluate_query(
    tenant_id: str,
    user_id: str,
    agent_id: int,
    agent_version_no: int,
    query: str,
    judge_model_id: int,
    evaluators: dict[int, dict[str, Any]],
    judge_system_prompt: str,
    runtime_events: list[dict] | None = None,
    language: str = "zh",
    context_window: int = 4096,
    history: list[dict[str, Any]] | None = None,
    expected: str = "",
    conversation_id: int | None = None,
    agent_result: EvaluationAgentResult | None = None,
    process: dict | None = None,
    requirements: list[str] | None = None,


    stop_check: Callable[[], bool] | None = None,
) -> tuple[str, list[dict] | None, dict, dict]:
    """Run agent + score with evaluators. Returns (answer, events, scores, reasons).

    ``stop_check`` is forwarded to the scoring layer so a deleted evaluation
    aborts sandbox evaluators early (see ``_execute_single_case``).
    """
    if not evaluators:
        raise AppException(
            ErrorCode.AGENT_EVALUATION_EVALUATOR_REQUIRED,
            "At least one published evaluator is required to score an evaluation.",
        )
    if agent_result is None:
        answer_text, events = await _run_agent_to_final_answer(
            agent_id=agent_id,
            tenant_id=tenant_id,
            user_id=user_id,
            query=query,
            version_no=agent_version_no,
            history=history,
            conversation_id=conversation_id,
            **({"process": process} if process is not None else {}),
        )
    else:
        answer_text, events = agent_result.answer, agent_result.events
    # Empty-output guard: when the agent produced no final answer (model
    # failure, max-steps, or extraction loss), scoring an empty "actual"
    # invites judge hallucination — vacuous passes on empty expected, JSON
    # format errors in code evaluators. Skip the judges, mark the case as
    # a scoring failure so it lands in fail_count instead of a fake pass.
    if not str(answer_text or "").strip():
        logger.warning(
            "_evaluate_query empty answer: agent_id=%s version=%s query_len=%s events=%s",
            agent_id,
            agent_version_no,
            len(query or ""),
            len(events or []),
        )
        score = {ev["name"]: 0.0 for ev in evaluators.values() if ev.get("name")}
        reason = {ev["name"]: _EMPTY_ANSWER_REASON for ev in evaluators.values() if ev.get("name")}
        return answer_text, events, score, reason
    score, reason = _score_with_evaluators(
        evaluators=evaluators,
        judge_system_prompt=judge_system_prompt,
        tenant_id=tenant_id,
        query=query,
        expected=expected,
        requirements=requirements,
        actual=answer_text,
        judge_model_id=judge_model_id,
        runtime_events=runtime_events or events,
        context_window=context_window,
        conversation_history=history,
        user_id=user_id,
        stop_check=stop_check,
    )
    return answer_text, events, score, reason


def _dispatch_agent_evaluation_run(
    agent_evaluation_id: int,
    user_id: str,
    tenant_id: str,
) -> dict:
    """Claim and schedule an evaluation in Management."""
    from management.services.evaluation.dispatch import dispatch_agent_evaluation_run

    return dispatch_agent_evaluation_run(
        agent_evaluation_id=agent_evaluation_id,
        user_id=user_id,
        tenant_id=tenant_id,
    )
