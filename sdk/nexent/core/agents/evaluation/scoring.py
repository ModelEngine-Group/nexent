# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Score an Agent response with the published evaluation rules."""

import logging
from math import isfinite
import json
from concurrent.futures import as_completed
from contextlib import suppress
from typing import Any

from nexent.core.agents.prompt.evaluation import (
    compose_evaluator_run_prompt,
    render_evaluation_section,
)


logger = logging.getLogger(__name__)

ALLOWED_BUILTINS = {
    "int": int,
    "float": float,
    "str": str,
    "bool": bool,
    "list": list,
    "dict": dict,
    "tuple": tuple,
    "set": set,
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sum": sum,
    "pow": pow,
    "len": len,
    "range": range,
    "sorted": sorted,
    "reversed": reversed,
    "enumerate": enumerate,
    "zip": zip,
    "map": map,
    "filter": filter,
    "any": any,
    "all": all,
    "isinstance": isinstance,
    "True": True,
    "False": False,
    "None": None,
    "Exception": Exception,
    "ValueError": ValueError,
    "TypeError": TypeError,
    "KeyError": KeyError,
    "IndexError": IndexError,
    "AttributeError": AttributeError,
}

_EVALUATOR_FILENAME = "<evaluator>"

_EVENT_LABELS: dict[str, str] = {
    "tool": "runtime_label_tool",
    "kb": "runtime_label_kb",
    "log": "runtime_label_log",
    "artifact": "runtime_label_artifact",
    "file": "runtime_label_file",
    "error": "runtime_label_error",
}

_TRIMMABLE_TYPES: dict[str, str] = {
    "tool": "tool",
    "execution_logs": "log",
    "search_content": "kb",
    "skill_artifact": "artifact",
    "file_created": "file",
    "error": "error",
}

_SKIP_TYPES = frozenset({"step_count", "final_answer", "token_count"})
EMPTY_ANSWER_REASON = "Agent produced no final answer (no final_answer events in run)"


def _format_runtime_context(
    runtime_events: list[dict], actual: str, max_tokens: int = 4096
) -> str:
    """Build an event-flow execution log for LLM evaluators.

    Events are grouped by step_count boundaries to preserve temporal order
    so the LLM can see *what happened in sequence*.  Tool names and arguments
    are always kept intact; only ``content`` fields are trimmed to stay within
    the per‑step token budget.  The budget is split evenly across steps,
    with unused allocation flowing forward to later steps.
    """
    if not runtime_events:
        return render_evaluation_section("en", "runtime_empty")

    stats = _extract_runtime_stats(runtime_events)
    steps = _group_events_by_step(runtime_events)
    actual_section = _truncate_actual_answer(actual)

    STATIC_OVERHEAD_EST = 200
    budget = max_tokens - STATIC_OVERHEAD_EST
    total_steps = len(steps)
    per_step = max(budget // total_steps, 15) if total_steps else budget
    remaining = budget

    step_outputs: list[str] = []
    for step_idx, step_events in enumerate(steps):
        available = min(per_step, remaining)
        if available <= 0:
            break
        remaining -= available
        step_text = _format_step_text(step_events, available)
        if step_text.strip():
            step_outputs.append(
                render_evaluation_section(
                    "en", "runtime_step", {"index": step_idx + 1, "content": step_text}
                )
            )

    parts = [render_evaluation_section("en", "runtime_header")]
    parts.extend(step_outputs)
    parts.append(_format_stats_summary(stats))
    parts.append(
        "\n"
        + render_evaluation_section("en", "runtime_final", {"content": actual_section})
    )
    return "\n".join(parts)


def _group_events_by_step(runtime_events: list[dict]) -> list[list[dict]]:
    """Split runtime events into per-step groups on ``step_count`` boundaries."""
    steps: list[list[dict]] = []
    current_step: list[dict] = []
    for e in runtime_events:
        if e.get("type") == "step_count" and current_step:
            steps.append(current_step)
            current_step = []
        current_step.append(e)
    if current_step:
        steps.append(current_step)
    return steps


def _truncate_actual_answer(actual: str, head: int = 120, tail: int = 200) -> str:
    """Truncate the agent's final answer to a head+tail preview when too long."""
    actual_str = str(actual or "")
    if len(actual_str) <= head + tail:
        return actual_str
    return actual_str[:head] + "\n…\n" + actual_str[-tail:]


def _classify_step_event(e: dict) -> tuple[str, str, str] | None:
    """Classify one runtime event within a step.

    Returns ``(category, content_str, fixed_line)`` where:

      * ``category``   — label key (used for trimming); empty string when
                         the event has no trimmable content.
      * ``content_str``— the raw ``content`` text (may be empty).
      * ``fixed_line`` — a non-trimmable line to emit as-is (e.g. the tool
                         call signature); empty when the event only has
                         trimmable content.

    Returns ``None`` for events that should be skipped entirely
    (``step_count``, ``final_answer``, ``token_count``).
    """
    t = e.get("type", "")
    if t in _SKIP_TYPES:
        return None

    # Tool events emit a fixed argument line first, then their content is trimmable.
    if t == "tool":
        name = e.get("tool_name", "")
        args = e.get("tool_arguments") or {}
        arg_str = ", ".join(f"{k}={v}" for k, v in args.items())
        fixed_line = render_evaluation_section(
            "en", "runtime_tool_call", {"name": name, "arguments": arg_str}
        )
        content = str(e.get("content") or "")
        cat = "tool" if content.strip() else ""
        return (cat, content, fixed_line)

    # All other trimmable event types: content-only, no fixed line.
    label_key = _TRIMMABLE_TYPES.get(t)
    if label_key is not None:
        content = str(e.get("content") or "")
        cat = label_key if content.strip() else ""
        return (cat, content, "") if cat else ("", content, "")

    # Fallback for any other event type with content.
    content = str(e.get("content") or "")
    return ("", content, "") if content.strip() else ("", "", "")


def _trim_content(raw: str, budget: int) -> str:
    """Trim ``raw`` to ``budget`` characters, keeping head 60% + tail 40%."""
    rlen = len(raw)
    if rlen <= budget or budget < 10:
        return raw
    head = budget * 60 // 100
    tail = budget - head
    # budget >= 10 is guaranteed here, so head >= 6 and tail >= 4 are always
    # positive — the dead `if head > 0` branch is intentionally omitted.
    return raw[:head] + "\n…\n" + raw[-tail:]


def _distribute_budget_and_trim(
    trimmable_events: list[tuple[str, dict]], available: int
) -> list[str]:
    """Distribute ``available`` chars across trimmable events and trim each.

    Unused budget from one event carries forward to the next.  Returns one
    labeled output line per input event.
    """
    count = len(trimmable_events)
    if count == 0:
        return []
    base_per_event = (available - count * 2) // count
    carry = 0
    results: list[str] = []
    for evt_type, evt in trimmable_events:
        event_budget = base_per_event + carry
        carry = 0
        raw = str(evt.get("content", ""))
        trimmed = _trim_content(raw, event_budget)
        label_field = _EVENT_LABELS.get(evt_type)
        label = render_evaluation_section("en", label_field) if label_field else ""
        results.append(f"{label}{trimmed}")
        saved = max(0, event_budget - len(trimmed))
        carry += saved
    return results


def _format_step_text(step_events: list[dict], available: int) -> str:
    """Format one step's events into a text block within the budget.

    Fixed lines (tool signatures) are emitted as-is; trimmable content
    fields share the step's character budget with carry-forward.
    """
    fixed_lines: list[str] = []
    trimmable_events: list[tuple[str, dict]] = []
    for e in step_events:
        classified = _classify_step_event(e)
        if classified is None:
            continue
        cat, content, fixed_line = classified
        if fixed_line:
            fixed_lines.append(fixed_line)
        if cat:
            trimmable_events.append((cat, e))
        elif content and not fixed_line:
            # Non-trimmable content with no fixed line — emit as-is.
            fixed_lines.append(content)

    trimmed_results = _distribute_budget_and_trim(trimmable_events, available)
    if not trimmed_results:
        return "\n".join(fixed_lines)

    # Rebuild step with fixed lines + trimmed content in correct position.
    step_lines: list[str] = []
    trim_idx = 0
    for fl in fixed_lines:
        if fl:
            step_lines.append(fl)
        elif trim_idx < len(trimmed_results):
            step_lines.append(trimmed_results[trim_idx])
            trim_idx += 1
    # Append any remaining trimmed results that didn't get a placeholder slot.
    step_lines.extend(trimmed_results[trim_idx:])
    return "\n".join(step_lines)


def _format_stats_summary(stats: dict) -> str:
    """Format the runtime stats block appended after the step log."""
    return "\n" + render_evaluation_section("en", "runtime_stats", stats)


def _extract_token_count(evt: dict) -> int | None:
    """Extract ``total_output_tokens`` from a ``token_count`` runtime event.

    Returns ``None`` when the content cannot be parsed or the token field is
    absent.  The ``content`` field may arrive as a JSON string or a dict.
    """
    content = evt.get("content", {})
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except Exception:
            logger.debug(
                "Failed to parse token_count content: %r",
                content[:100],
                exc_info=True,
            )
            return None
    if isinstance(content, dict):
        tok = content.get("total_output_tokens")
        if tok is not None and isinstance(tok, (int, float)):
            return int(tok)
    return None


def _extract_runtime_stats(runtime_events: list[dict]) -> dict:
    stats: dict[str, Any] = {
        "steps": 0,
        "output_tokens": 0,
        "errors": 0,
        "tool_calls": 0,
        "max_steps_reached": False,
        "has_final_answer": False,
    }
    for evt in runtime_events:
        t = evt.get("type", "")
        if t == "step_count":
            stats["steps"] += 1
        elif t == "error":
            stats["errors"] += 1
        elif t == "tool":
            stats["tool_calls"] += 1
        elif t == "max_steps_reached":
            stats["max_steps_reached"] = True
        elif t == "final_answer":
            stats["has_final_answer"] = True
        elif t == "token_count":
            tok = _extract_token_count(evt)
            if tok is not None:
                stats["output_tokens"] = max(stats["output_tokens"], tok)
    return stats


def _format_conversation_history(
    conversation_history: list[dict[str, Any]] | None,
) -> str:
    """Format multi-turn conversation history as a prompt prefix.

    Returns an empty string when there is no history.
    """
    if not conversation_history:
        return ""
    lines = [render_evaluation_section("en", "history_header")]
    for msg in conversation_history:
        role = msg.get("role", "")
        content = msg.get("content", "")
        if role == "user":
            lines.append(
                render_evaluation_section("en", "history_user", {"content": content})
            )
        elif role == "assistant":
            lines.append(
                render_evaluation_section("en", "history_agent", {"content": content})
            )
    return "\n".join(lines) + "\n\n"


def _build_evaluator_prompt(
    ev: dict[str, Any],
    query: str,
    expected: str,
    actual: str,
    runtime_events: list[dict] | None,
    context_window: int,
    conversation_history: list[dict[str, Any]] | None,
) -> str:
    """Build the final user prompt for an LLM evaluator.

    The evaluator's own ``prompt`` is used verbatim (single-field; builtin
    prompts carry their own language instruction). Prepends multi-turn
    conversation history, then substitutes ``{{query}}``, ``{{expected}}``,
    ``{{actual}}`` and ``{{runtime_stats}}`` placeholders.
    """
    runtime_context = None
    if runtime_events and "{{runtime_stats}}" in ev["prompt"]:
        runtime_context = _format_runtime_context(
            runtime_events, str(actual), max_tokens=context_window
        )
    return compose_evaluator_run_prompt(
        ev["prompt"],
        query=query,
        expected=expected,
        actual=actual,
        runtime_context=runtime_context,
        conversation_history=conversation_history,
    )


def _call_one_llm_evaluator(
    eid: int,
    ev: dict[str, Any],
    judge_system_prompt: str,
    tenant_id: str,
    query: str,
    expected: str,
    actual: str,
    judge_model_id: int,
    runtime_events: list[dict] | None,
    context_window: int,
    conversation_history: list[dict[str, Any]] | None,
    *,
    user_id: str,
    invoke_chat_prompt,
) -> tuple:
    """Call a single LLM evaluator — submitted to the thread pool.

    Returns ``(eid, name, score, reason)``.
    """
    prompt = _build_evaluator_prompt(
        ev,
        query,
        expected,
        actual,
        runtime_events,
        context_window,
        conversation_history,
    )
    response = invoke_chat_prompt(
        model_id=judge_model_id,
        user_prompt=prompt,
        system_prompt=judge_system_prompt,
        user_id=user_id,
        tenant_id=tenant_id,
    )
    # Defensive parsing: judge models occasionally return empty or non-JSON
    # content (e.g. all output inside <think> tags is filtered out). Treat
    # these as a 0-score evaluator result with an explicit reason instead of
    # letting json.loads blow up the whole case run.
    if not isinstance(response, str) or not response.strip():
        return eid, ev["name"], 0.0, "Judge model returned empty response"
    try:
        data = json.loads(response)
    except (json.JSONDecodeError, TypeError) as exc:
        return eid, ev["name"], 0.0, f"Judge model returned invalid JSON: {exc}"
    if not isinstance(data, dict):
        return eid, ev["name"], 0.0, "Judge model response was not a JSON object"
    try:
        score = float(data.get("score", 0))
    except (TypeError, ValueError):
        score = 0.0
    return eid, ev["name"], score, str(data.get("reason", ""))


def evaluate_code(ev, query, expected, actual, runtime_events):
    """Return the evaluator's original result before legacy zero fallback."""
    local_vars = {}
    # Compile first so ``exec`` never receives the raw stored string
    # directly; authoring-time validation already gated the same source.
    exec(  # nosec B102  # NOSONAR
        compile(ev["code"], _EVALUATOR_FILENAME, "exec"),
        {"__builtins__": ALLOWED_BUILTINS, "json": json},
        local_vars,
    )
    fn = local_vars.get("evaluate")
    return fn(
        query=query,
        expected=expected,
        actual=actual,
        runtime_events=runtime_events or [],
    )


def evaluation_measurement(evaluator: dict, result, *, evidence_ref=None) -> dict:
    """A rejected judge response is not comparable to an actual wrong answer."""
    raw = result.get("score") if isinstance(result, dict) else None
    low = evaluator.get("score_range_min", 0)
    high = evaluator.get("score_range_max", 1)
    valid = (type(raw) in (float, int) and isfinite(raw) and low < high and low <= raw <= high)
    return {
        "evaluator_id": evaluator["evaluator_id"], "status": "VALID" if valid else "INVALID",
        "raw_score": raw if valid else None, "quality_score": (raw - low) / (high - low) if valid else None,
        "reason": str(result.get("reason", "")) if valid else "invalid_evaluator_result",
        "evidence_ref": evidence_ref,
    }


def _run_code_evaluators(
    code_evals: dict[int, dict[str, Any]],
    query: str,
    expected: str,
    actual: str,
    runtime_events: list[dict] | None,
) -> tuple[dict, dict]:
    """Run code-type evaluators serially (pure Python, no I/O).

    Each evaluator code snippet has already been validated at authoring
    time by ``validate_code_evaluator()`` (4-stage pipeline: compile syntax →
    AST shell-call scan → sandboxed trial exec → signature inspection).
    The same ``ALLOWED_BUILTINS`` whitelist is re-applied here for runtime
    parity with the authoring-validation environment.
    """
    scores: dict[str, float] = {}
    reasons: dict[str, str] = {}
    for eid, ev in code_evals.items():
        name = ev["name"]
        try:
            result = evaluate_code(ev, query, expected, actual, runtime_events)
            scores[name] = float(result.get("score", 0))
            reasons[name] = str(result.get("reason", ""))
        except Exception as exc:
            scores[name] = 0.0
            reasons[name] = f"Code evaluator error: {exc}"
    return scores, reasons


def _collect_llm_results(
    futures: dict,
    llm_evals: dict[int, dict[str, Any]],
) -> tuple[dict, dict]:
    """Collect LLM evaluator results from completed futures.

    On per-future failure, records a zero score with the error message.
    """
    scores: dict[str, float] = {}
    reasons: dict[str, str] = {}
    for f in as_completed(futures):
        try:
            eid, name, score, reason = f.result()
            scores[name] = score
            reasons[name] = reason
        except Exception as exc:
            eid = futures[f]
            name = llm_evals[eid]["name"]
            scores[name] = 0.0
            reasons[name] = f"LLM evaluator error: {exc}"
    return scores, reasons


def scoring_requirements(items):
    if not isinstance(items, list):
        return []
    return [item.strip() for item in items if isinstance(item, str) and item.strip()]


def judge_reference(answer, requirements):
    """Keep programmatic comparisons exact and pass the full rubric only to LLM judges."""
    return "\n".join(filter(None, [answer, *scoring_requirements(requirements)]))


def _score_with_evaluators(
    evaluators: dict[int, dict[str, Any]],
    judge_system_prompt: str,
    tenant_id: str,
    query: str,
    expected: str,
    actual: str,
    judge_model_id: int,
    runtime_events: list[dict] | None = None,
    context_window: int = 4096,
    conversation_history: list[dict[str, Any]] | None = None,
    *,
    user_id: str,
    submit_judge,
    call_judge,
    requirements: list[str] | None = None,
) -> tuple:
    """Score one case and submit LLM judges separately from the scoring worker."""
    code_evals = {
        eid: ev for eid, ev in evaluators.items() if ev.get("evaluator_type") == "code"
    }
    llm_evals = {
        eid: ev for eid, ev in evaluators.items() if ev.get("evaluator_type") != "code"
    }

    scores, reasons = _run_code_evaluators(
        code_evals, query, expected, actual, runtime_events
    )

    if not llm_evals:
        return scores, reasons

    expected = judge_reference(expected, requirements)
    futures = {}
    try:
        for evaluator_id, evaluator in llm_evals.items():
            execution = submit_judge(
                call_judge,
                evaluator_id,
                evaluator,
                judge_system_prompt,
                tenant_id,
                query,
                expected,
                actual,
                judge_model_id,
                runtime_events,
                context_window,
                conversation_history,
                user_id=user_id,
            )
            futures[execution.future] = evaluator_id
    except Exception:
        for future in futures:
            with suppress(Exception):
                future.result()
        raise
    llm_scores, llm_reasons = _collect_llm_results(futures, llm_evals)
    scores.update(llm_scores)
    reasons.update(llm_reasons)
    return scores, reasons
