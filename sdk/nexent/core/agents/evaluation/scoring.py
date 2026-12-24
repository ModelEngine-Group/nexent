# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Score an Agent response with the published evaluation rules."""

import json
import logging
import re
import subprocess
import sys
import time
from concurrent.futures import as_completed
from contextlib import suppress
from math import isfinite
from pathlib import Path
from typing import Any, Callable

from nexent.core.agents.prompt.evaluation import (
    compose_evaluator_run_prompt,
    render_evaluation_section,
)

# Re-exported for the Management evaluation modules that historically import
# the whitelist from this module.
from nexent.core.agents.evaluation.evaluation_sandbox_runner import ALLOWED_BUILTINS  # noqa: F401

logger = logging.getLogger(__name__)

_EVALUATOR_FILENAME = "<evaluator>"

# Fallback ceiling for one code evaluator's sandbox child process. Management
# overrides it via ``_score_with_evaluators(code_timeout_seconds=...)`` from
# its deployment configuration — the SDK itself never reads environment
# variables.
_DEFAULT_CODE_TIMEOUT_SECONDS: float = 60.0

# Standalone child script that executes user code with the same builtins
# whitelist. Spawned with ``python -I`` so the child cannot import repository
# or site packages; the parent enforces the timeout by killing the process.
_SANDBOX_RUNNER_PATH = Path(__file__).with_name("evaluation_sandbox_runner.py")

# Defensive resource ceiling for one sandbox child process (POSIX only —
# Windows has no ``resource`` module, and deployments run on Linux).  Without
# it, an evaluator that allocates without bound or spins the CPU would keep
# consuming host resources until the wall-clock timeout fires.  The SDK never
# reads environment variables, so callers tune only the timeout; these
# ceilings are fixed.
_SANDBOX_MEMORY_LIMIT_BYTES = 512 * 1024 * 1024

# Poll cadence for the stop-aware sandbox wait: balances early-kill latency
# against stop_check cost (Management's check is a DB point query).
_SANDBOX_STOP_POLL_SECONDS = 1.0


def _sandbox_rlimits(timeout: float) -> dict[str, int]:
    """Resource ceilings the child applies to itself at process entry.

    The limits travel inside the payload JSON instead of a ``preexec_fn``
    hook: ``preexec_fn`` runs between ``fork`` and ``exec`` and is documented
    to be able to deadlock in a multi-threaded parent (the forked child can
    inherit a lock another thread holds), and the parent's ``Popen`` blocks
    on the exec error pipe, so the timeout loop would never even start.
    Applying ``setrlimit`` from the child itself — after ``exec``, when it is
    a fresh single-threaded interpreter — has no such window; see
    ``evaluation_sandbox_runner._apply_resource_limits``.
    """
    return {
        "memory_bytes": _SANDBOX_MEMORY_LIMIT_BYTES,
        "cpu_seconds": max(1, int(timeout) + 1),
    }


def _kill_and_reap(process: subprocess.Popen) -> None:
    """Kill the sandbox child and reap it so no zombie is left behind."""
    process.kill()
    with suppress(Exception):
        process.communicate(timeout=5)


def _run_evaluator_sandbox(
    payload: dict[str, Any],
    timeout: float,
    stop_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Execute one evaluator payload in the sandbox child process.

    Returns the child's result envelope, or a synthesised ``{"ok": False}``
    envelope for timeout/stop/crash/driver failures — never raises (payload
    serialisation included, and any unexpected error while the child is
    alive kills and reaps it first).  ``timeout`` bounds the wait once the
    child is spawned; on expiry the child is killed, which is the only way
    to stop non-terminating user code.  On POSIX the child additionally
    caps its own ``RLIMIT_AS``/``RLIMIT_CPU`` at entry (limits travel in
    the payload — see ``_sandbox_rlimits``) so runaway allocations or CPU
    spin are bounded by the kernel, not just by the wall-clock kill.

    ``stop_check`` is polled while the child runs (every
    ``_SANDBOX_STOP_POLL_SECONDS``): a truthy result kills the child
    immediately and returns a ``"stopped"`` envelope, so a cancelled
    evaluation does not wait out the timeout.  A raising ``stop_check``
    (e.g. a transient DB error behind it) is logged and treated as "not
    stopped" — the deadline still bounds the wait.  Without ``stop_check``
    the wait is a single blocking call, exactly like ``subprocess.run``.
    """
    try:
        payload_str = json.dumps({**payload, "rlimits": _sandbox_rlimits(timeout)})
    except (TypeError, ValueError) as exc:
        # Serialisation is part of the driver contract: a non-JSON payload
        # degrades to the driver error envelope instead of raising through
        # the "never raises" boundary.
        return {
            "ok": False,
            "stage": "driver",
            "error_type": type(exc).__name__,
            "message": str(exc),
        }
    # No preexec_fn: it runs between fork and exec and can deadlock in a
    # multi-threaded parent (documented), which would block Popen itself and
    # prevent the timeout below from ever starting.  The resource ceilings
    # travel in the payload and are applied by the child at its own entry.
    try:
        process = subprocess.Popen(
            [sys.executable, "-I", str(_SANDBOX_RUNNER_PATH)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )
    except OSError as exc:
        return {
            "ok": False,
            "stage": "driver",
            "error_type": type(exc).__name__,
            "message": str(exc),
        }

    try:
        deadline = time.monotonic() + timeout
        pending_input: str | None = payload_str
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _kill_and_reap(process)
                return {
                    "ok": False,
                    "stage": "timeout",
                    "error_type": "TimeoutExpired",
                    "message": "sandbox execution exceeded the configured timeout",
                }
            wait = (
                min(remaining, _SANDBOX_STOP_POLL_SECONDS)
                if stop_check is not None
                else remaining
            )
            try:
                # Retrying communicate() after TimeoutExpired is documented-safe
                # and loses no output; stdin is written only on the first call.
                stdout, stderr = process.communicate(pending_input, timeout=wait)
                break
            except subprocess.TimeoutExpired:
                pending_input = None
                if stop_check is None:
                    # The wait covered the whole remaining budget: this is the
                    # wall-clock timeout.
                    _kill_and_reap(process)
                    return {
                        "ok": False,
                        "stage": "timeout",
                        "error_type": "TimeoutExpired",
                        "message": "sandbox execution exceeded the configured timeout",
                    }
                try:
                    stopped = bool(stop_check())
                except Exception:
                    # A transient probe failure (e.g. a DB hiccup behind the
                    # caller's stop_check) must neither abort scoring nor
                    # leak the child: keep polling — the deadline still
                    # bounds the whole wait.
                    logger.debug(
                        "sandbox stop_check raised; continuing to poll",
                        exc_info=True,
                    )
                    stopped = False
                if stopped:
                    _kill_and_reap(process)
                    return {
                        "ok": False,
                        "stage": "stopped",
                        "error_type": "Stopped",
                        "message": "sandbox execution was stopped by the caller",
                    }
    except Exception as exc:  # noqa: BLE001
        # Last-resort guarantee of the "never raises" contract: whatever else
        # fails while the child is alive, kill and reap it first so no orphan
        # escapes the timeout control, then report a driver envelope.
        _kill_and_reap(process)
        return {
            "ok": False,
            "stage": "driver",
            "error_type": type(exc).__name__,
            "message": str(exc),
        }
    stdout = (stdout or "").strip()
    if process.returncode != 0 or not stdout:
        stderr_tail = (stderr or "").strip()[-500:]
        return {
            "ok": False,
            "stage": "crash",
            "error_type": "SandboxCrash",
            "message": f"sandbox exited with code {process.returncode}: {stderr_tail}",
        }
    try:
        outcome = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return {
            "ok": False,
            "stage": "crash",
            "error_type": "SandboxCrash",
            "message": f"sandbox produced invalid output: {exc}",
        }
    return outcome if isinstance(outcome, dict) else {
        "ok": False,
        "stage": "crash",
        "error_type": "SandboxCrash",
        "message": "sandbox produced a non-object result",
    }


def _effective_timeout(requested: float | None, default: float) -> float:
    return float(requested) if requested is not None else float(default)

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


def _balanced_brace_fragment(text: str, start: int) -> str | None:
    """Return the ``{...}`` fragment starting at ``start`` with balanced braces.

    Tracks string literals and escape characters so braces inside quoted
    values do not break the scan.  Returns ``None`` when the fragment opened
    at ``start`` never closes.
    """
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    return None


def _extract_json_object(text: str | None) -> dict[str, Any] | None:
    """Best-effort extraction of the first JSON object from an LLM reply.

    Judge and analysis models occasionally wrap the requested JSON object in
    markdown fences or prose despite the prompt instructions.  The reply is
    accepted in three increasingly tolerant stages, and the first parsed JSON
    *object* (dict) is returned; arrays and scalars are rejected:

    1. Direct ``json.loads`` of the whole (stripped) reply.
    2. Each ``` / ```json fenced code block, in order of appearance.
    3. A brace-balanced scan for the first ``{...}`` fragment that parses.

    Returns ``None`` when no JSON object can be recovered.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    candidate = text.strip()
    try:
        data = json.loads(candidate)
        if isinstance(data, dict):
            return data
    except (json.JSONDecodeError, ValueError):
        pass
    for match in re.finditer(r"```(?:json)?\s*(.*?)```", text, re.IGNORECASE | re.DOTALL):
        try:
            data = json.loads(match.group(1).strip())
            if isinstance(data, dict):
                return data
        except (json.JSONDecodeError, ValueError):
            continue
    start = candidate.find("{")
    while start != -1:
        fragment = _balanced_brace_fragment(candidate, start)
        if fragment is not None:
            try:
                data = json.loads(fragment)
                if isinstance(data, dict):
                    return data
            except (json.JSONDecodeError, ValueError):
                pass
        start = candidate.find("{", start + 1)
    return None


def _evaluator_score_range(ev: dict[str, Any]) -> tuple[float, float]:
    """Resolve an evaluator's valid score range, defaulting to ``[0.0, 1.0]``.

    Legacy rows may carry ``NULL`` bounds; ``None`` or non-numeric values fall
    back to the same defaults used when the evaluator is created.
    """

    def _as_float(value: Any) -> float | None:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    range_min = _as_float(ev.get("score_range_min"))
    range_max = _as_float(ev.get("score_range_max"))
    return (
        range_min if range_min is not None else 0.0,
        range_max if range_max is not None else 1.0,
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

    Returns ``(eid, name, score, reason)``.  ``score`` is ``None`` when the
    judge evaluation itself failed — no recoverable JSON object, a missing,
    non-numeric or non-finite ``score``, or a score outside the evaluator's
    configured range.  The ``reason`` then carries a stable
    ``"Judge evaluation failed: ..."`` prefix so callers can tell a broken
    judge apart from a genuinely low score.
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
    # Defensive parsing: judge models occasionally wrap the requested JSON in
    # markdown fences or prose, or return content without any usable verdict
    # (e.g. all output inside think tags is filtered out).  Recover the JSON
    # object tolerantly, and record a judge-evaluation *failure* (score None)
    # instead of a fake zero that is indistinguishable from a bad answer.
    if not isinstance(response, str) or not response.strip():
        return eid, ev["name"], None, "Judge evaluation failed: judge model returned an empty response"
    data = _extract_json_object(response)
    if data is None:
        return eid, ev["name"], None, "Judge evaluation failed: no JSON object found in response"
    if "score" not in data:
        return eid, ev["name"], None, "Judge evaluation failed: response has no 'score' field"
    raw_score = data["score"]
    if isinstance(raw_score, bool):
        return eid, ev["name"], None, "Judge evaluation failed: 'score' must be a number, not a boolean"
    try:
        score = float(raw_score)
    except (TypeError, ValueError):
        return eid, ev["name"], None, "Judge evaluation failed: 'score' is not a number"
    if not isfinite(score):
        # NaN/Infinity parse cleanly but JSONB cannot persist them; storing one
        # would crash the case write with a raw SQL error.
        return eid, ev["name"], None, "Judge evaluation failed: 'score' is not a finite number"
    range_min, range_max = _evaluator_score_range(ev)
    if range_min <= range_max and not range_min <= score <= range_max:
        return (
            eid,
            ev["name"],
            None,
            f"Judge evaluation failed: score {score} outside evaluator range [{range_min}, {range_max}]",
        )
    return eid, ev["name"], score, str(data.get("reason", ""))


def evaluate_code(ev, query, expected, actual, runtime_events, *, timeout=None):
    """Return the evaluator's original result before legacy zero fallback."""
    outcome = _run_evaluator_sandbox(
        {"mode": "evaluate", "evolution": True, "code": ev["code"], "query": query or "",
         "expected": expected or "", "actual": actual or "", "runtime_events": runtime_events or []},
        _effective_timeout(timeout, _DEFAULT_CODE_TIMEOUT_SECONDS),
    )
    if not outcome.get("ok"):
        raise ValueError("invalid_evaluator_result")
    return outcome.get("result")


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
    timeout: float | None = None,
    stop_check: Callable[[], bool] | None = None,
) -> tuple[dict, dict]:
    """Run code-type evaluators serially (pure Python, no I/O).

    Each evaluator code snippet runs in its own sandbox child process (the
    same ``ALLOWED_BUILTINS`` whitelist as authoring-time validation, plus a
    hard timeout that kills the child).  A timed-out or crashing evaluator
    records a zero score with an explicit reason so the case keeps running —
    one bad evaluator must not freeze the evaluation worker.  ``timeout``
    (seconds, per evaluator) defaults to ``_DEFAULT_CODE_TIMEOUT_SECONDS``;
    Management passes its deployment configuration through
    ``_score_with_evaluators(code_timeout_seconds=...)``.

    ``stop_check`` lets the caller cancel a deleted evaluation mid-case:
    remaining evaluators are recorded as skipped instead of executed, and
    the sandbox child of the evaluator currently running is killed.
    """
    effective_timeout = _effective_timeout(timeout, _DEFAULT_CODE_TIMEOUT_SECONDS)
    scores: dict[str, float] = {}
    reasons: dict[str, str] = {}
    for eid, ev in code_evals.items():
        name = ev["name"]
        if stop_check is not None and stop_check():
            scores[name] = 0.0
            reasons[name] = "Code evaluator skipped: evaluation was cancelled"
            continue
        outcome = _run_evaluator_sandbox(
            {
                "mode": "evaluate",
                "code": ev["code"],
                "query": query or "",
                "expected": expected or "",
                "actual": actual or "",
                "runtime_events": runtime_events or [],
            },
            effective_timeout,
            stop_check=stop_check,
        )
        if outcome.get("ok"):
            result = outcome.get("result") or {}
            score = float(result.get("score", 0))
            if not isfinite(score):
                # JSONB cannot persist NaN/Infinity; surface it as a code
                # evaluator error instead of crashing the case write.
                scores[name] = 0.0
                reasons[name] = "Code evaluator error: 'score' is not a finite number"
            else:
                scores[name] = score
                reasons[name] = str(result.get("reason", ""))
        else:
            scores[name] = 0.0
            if outcome.get("stage") == "timeout":
                reasons[name] = f"Code evaluator timed out after {effective_timeout:g}s"
                logger.warning(
                    "Code evaluator timed out and was terminated: "
                    "evaluator=%s evaluator_id=%s timeout_seconds=%s",
                    name,
                    eid,
                    effective_timeout,
                )
            elif outcome.get("stage") == "stopped":
                reasons[name] = "Code evaluator stopped: evaluation was cancelled"
            else:
                reasons[name] = (
                    f"Code evaluator error: {outcome.get('message') or outcome.get('stage')}"
                )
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
    code_timeout_seconds: float | None = None,
    stop_check: Callable[[], bool] | None = None,
) -> tuple:
    """Score one case and submit LLM judges separately from the scoring worker."""
    code_evals = {
        eid: ev for eid, ev in evaluators.items() if ev.get("evaluator_type") == "code"
    }
    llm_evals = {
        eid: ev for eid, ev in evaluators.items() if ev.get("evaluator_type") != "code"
    }

    scores, reasons = _run_code_evaluators(
        code_evals, query, expected, actual, runtime_events,
        timeout=code_timeout_seconds, stop_check=stop_check,
    )

    if stop_check is not None and stop_check():
        # Cancelled evaluation: skip judge submission. Already-running judges
        # finish on their own model timeouts; no new work starts.
        return scores, reasons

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
