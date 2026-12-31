# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Validate evaluator definitions and apply the configured passing thresholds."""

import ast
import json
import logging
from math import isfinite

from contracts.constants.environment import EVALUATOR_CODE_VALIDATION_TIMEOUT_SECONDS
from typing import Any

from contracts.errors.codes import ErrorCode
from contracts.constants.constants import DEFAULT_PASS_THRESHOLD
from contracts.errors.exceptions import AppException
from nexent.core.agents.sandbox.execution import _scan_shell_calls
from nexent.core.agents.evaluation.scoring import _EVALUATOR_FILENAME, _effective_timeout, _run_evaluator_sandbox

logger = logging.getLogger(__name__)


def _scan_evaluator_introspection(code: str) -> list[str]:
    """AST scan rejecting dunder attribute/name access used by sandbox escapes.

    The whitelisted-builtins exec (see ``ALLOWED_BUILTINS``) cannot import
    modules or reference ``open`` directly, but a whitelisted object (``json``,
    ``str``, ``Exception``, ...) is still reachable; every classic escape chain
    starts from a double-underscore attribute or name::

        json.JSONDecoder.__init__.__globals__['__builtins__']
        ().__class__.__base__.__subclasses__()

    Rejecting ``__``-prefixed attributes/names statically closes those chains
    while ordinary pure-python evaluators (which never touch dunders) pass.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    violations = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            violations.append(f"dunder attribute access .{node.attr}")
        elif isinstance(node, ast.Name) and node.id.startswith("__"):
            violations.append(f"dunder name {node.id!r}")
    return violations


def validate_code_evaluator(code: str, timeout: float | None = None) -> None:
    """Validate a code-type evaluator submission before DB persistence.

    Validators run in four sequential stages; the first failure aborts the
    check and returns a user-facing ``COMMON_VALIDATION_ERROR`` so mistakes
    are surfaced at authoring time (not later, after the run is scheduled):

    1. **Syntax** — ``compile()`` the source; catches trivial typos early
       before we sandbox-execute anything.
    2. **AST safety scan** — ``_scan_shell_calls`` walks the parse tree looking
       for ``open``, ``subprocess``, ``exec``, dynamic ``__import__`` and
       similar dangerous primitives.  The evaluator sandbox *also* restricts
       ``__builtins__`` at runtime, so this stage + the next one form a
       defence-in-depth belt.
    3. **Sandboxed trial exec** — run the code in an isolated child process
       (``python -I``) with a whitelisted ``__builtins__`` environment
       (``ALLOWED_BUILTINS`` + ``json``) and an empty locals dict, bounded by
       a hard timeout.  The child is killed on expiry, so non-terminating
       user code cannot freeze the service.  ``NameError`` here means the
       user tried to import a module outside the whitelist; any other
       ``Exception`` bubbles up as a validation message.
    4. **Function-signature** — after exec the callable must expose
       ``evaluate(query, expected, actual, runtime_events, **kwargs)``.
       If ``inspect.signature`` fails (C-level callables, partial
       objects, ...) we skip the strict check and let the user accept the
       runtime risk, because rejecting every non-introspectable callable
       would break valid advanced use cases.

    All validation errors are immediate and raise an ``AppException``; on
    success a single summary log is emitted at INFO level so support teams
    can correlate unusual evaluator submissions with later runtime issues.

    ``timeout`` (seconds) bounds the child process lifetime; ``None`` reads
    the deployment default ``EVALUATOR_CODE_VALIDATION_TIMEOUT_SECONDS``.
    """
    effective_timeout = _effective_timeout(
        timeout, EVALUATOR_CODE_VALIDATION_TIMEOUT_SECONDS
    )
    # Stage 1: pure-syntax check.  The error line number reported by the
    # exception is preserved verbatim so the user can jump to the problem.
    try:
        compile(code, _EVALUATOR_FILENAME, "exec")
    except SyntaxError as e:
        raise AppException(
            ErrorCode.COMMON_VALIDATION_ERROR,
            f"Code syntax error at line {e.lineno}: {e.msg}",
        )

    # Stage 2: static AST scan for forbidden operations — runs BEFORE any
    # code executes so we never even sandbox-compile a dangerous AST.
    # ``_scan_shell_calls`` blocks literal os./subprocess. shell calls;
    # ``_scan_evaluator_introspection`` additionally rejects ``__``-prefixed
    # attribute/name access, closing object-introspection sandbox escapes.
    violations = _scan_shell_calls(code) + _scan_evaluator_introspection(code)
    if violations:
        raise AppException(
            ErrorCode.COMMON_VALIDATION_ERROR,
            f"Code rejected — forbidden operations detected: "
            f"{', '.join(violations)}. Only pure Python functions are allowed.",
        )

    # Stages 3 + 4 run in the sandbox child process: the whitelisted trial
    # exec and the evaluate() signature inspection are both driven by the
    # user's code, so a non-terminating snippet must not be able to block
    # the caller (historically the whole Management event loop).
    outcome = _run_evaluator_sandbox(
        {"mode": "validate", "code": code}, effective_timeout
    )
    if not outcome.get("ok"):
        _raise_validation_error(outcome, effective_timeout)
    result = outcome.get("result") or {}
    logger.info(
        "validate_code_evaluator: passed code_len=%s chars has_var_keyword=%s sig=%s",
        len(code or ""),
        bool(result.get("has_var_keyword")),
        result.get("signature") or "<unknown>",
    )


def _raise_validation_error(outcome: dict[str, Any], timeout: float) -> None:
    """Map a sandbox failure envelope to the authoring-time error message."""
    stage = outcome.get("stage")
    message = str(outcome.get("message") or "")
    if stage == "timeout":
        raise AppException(
            ErrorCode.COMMON_VALIDATION_ERROR,
            f"Code validation timed out after {timeout:g}s — remove unbounded "
            f"loops or heavy computation from the evaluator code",
        )
    if stage == "exec":
        if outcome.get("error_type") == "NameError":
            raise AppException(
                ErrorCode.COMMON_VALIDATION_ERROR,
                f"Code rejected — forbidden or undefined name: {message}. "
                f"Only built-in Python functions are allowed.",
            )
        raise AppException(
            ErrorCode.COMMON_VALIDATION_ERROR,
            f"Code execution failed during validation: {message}",
        )
    if stage == "signature":
        if outcome.get("error_type") == "MissingParameters":
            raise AppException(
                ErrorCode.COMMON_VALIDATION_ERROR,
                f"'evaluate' function missing required parameters: {message}. "
                f"Expected signature: evaluate(query, expected, actual, runtime_events, **kwargs=None)",
            )
        raise AppException(
            ErrorCode.COMMON_VALIDATION_ERROR,
            "Code must define an 'evaluate(query, expected, actual, runtime_events)' function",
        )
    # Sandbox infrastructure failure (process crash or spawn error) is not a
    # user-code mistake; surface it as an internal error.
    raise AppException(
        ErrorCode.SYSTEM_INTERNAL_ERROR,
        f"Code evaluator validation sandbox failed: {message}",
    )


def _is_all_pass(
    scores: dict,
    thresholds: dict[str, float] | None = None,
) -> bool:
    """Decide the per-case pass/fail status using per-evaluator thresholds.

    Rationale
    ---------
    Before this function existed, every evaluator used a hard-coded 0.5 cut
    regardless of ``evaluator_t.pass_threshold``.  Callers now pass in a
    pre-built ``{evaluator_name: pass_threshold}`` map loaded *once* per run
    so each evaluator drives its own pass rule — even a custom evaluator with
    scores in the [0, 100] range and threshold 80 will behave correctly.

    Semantics
    ---------
    * **No numeric scores at all** → return ``False`` (the evaluator step
      produced no usable result; treating this as PASS would hide failures).
    * **At least one numeric** → every numeric value must be ``>=`` its
      threshold.  Non-numeric values (strings, Nones, dicts) are skipped
      because some evaluator SDKs return rich structured metadata instead
      of numbers.
    * **Threshold miss** → ``thresholds.get(name, DEFAULT_PASS_THRESHOLD)``
      gracefully handles evaluators that were not pre-fetched (legacy code
      paths, tenant evaluator delete races, etc.)

    Debug log only: the decision is summarised per-call so failures can be
    correlated by support without flooding INFO.  There is intentionally
    *no* log inside the per-evaluator loop.
    """
    if not scores:
        return False
    tmap = thresholds or {}
    numeric_seen = False
    low_evaluators: list[str] = []
    fallback_count = 0
    for name, value in scores.items():
        if isinstance(value, (int, float)) and isfinite(value):
            numeric_seen = True
            threshold = tmap.get(str(name), DEFAULT_PASS_THRESHOLD)
            if str(name) not in tmap:
                fallback_count += 1
            if float(value) < float(threshold):
                low_evaluators.append(str(name))
    passed = numeric_seen and not low_evaluators
    logger.debug(
        "_is_all_pass: passed=%s numeric_count=%s low_evaluators=%s threshold_fallback_count=%s",
        passed,
        sum(1 for v in scores.values() if isinstance(v, (int, float)) and isfinite(v)),
        low_evaluators,
        fallback_count,
    )
    return passed
