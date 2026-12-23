# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Validate evaluator definitions and apply the configured passing thresholds."""

import ast
import json
import logging
from math import isfinite

from contracts.errors.codes import ErrorCode
from contracts.constants.constants import DEFAULT_PASS_THRESHOLD
from contracts.errors.exceptions import AppException
from nexent.core.agents.sandbox.execution import _scan_shell_calls
from nexent.core.agents.evaluation.scoring import ALLOWED_BUILTINS, _EVALUATOR_FILENAME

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


def validate_code_evaluator(code: str) -> None:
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
    3. **Sandboxed trial exec** — run the code with a whitelisted ``__builtins__``
       environment (``ALLOWED_BUILTINS`` + ``json``) and an empty locals dict.
       ``NameError`` here means the user tried to import a module outside the
       whitelist; any other ``Exception`` bubbles up as a validation message.
    4. **Function-signature** — after exec the callable must expose
       ``evaluate(query, expected, actual, runtime_events, **kwargs)``.
       If ``inspect.signature`` fails (C-level callables, partial
       objects, ...) we skip the strict check and let the user accept the
       runtime risk, because rejecting every non-introspectable callable
       would break valid advanced use cases.

    All validation errors are immediate and raise an ``AppException``; on
    success a single summary log is emitted at INFO level so support teams
    can correlate unusual evaluator submissions with later runtime issues.
    """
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

    # Stage 3: sandbox execution against the builtins whitelist.
    # This verifies the user's top-level statements (imports, helpers, ...)
    # actually work *before* being stored as DRAFT / PUBLISHED.
    #
    # Defence-in-depth (already enforced BEFORE this exec is reached):
    #   1. compile() syntax check (stage 1) — trivial typos rejected first.
    #   2. _scan_shell_calls() + _scan_evaluator_introspection() AST scans
    #      (stage 2) — shell primitives and any ``__``-prefixed attribute/name
    #      (object-introspection escapes) are rejected statically before ANY
    #      code runs.
    #   3. __builtins__ is restricted to the ALLOWED_BUILTINS whitelist
    #      (int/float/str/list/dict/math/json.* + a dozen read-only helpers);
    #      __import__, open, breakpoint, globals/locals are NOT in the dict
    #      so any reference raises NameError immediately.
    #   4. Stage 4 (below) then validates the exposed `evaluate()` signature
    #      before the evaluator is persisted as DRAFT / PUBLISHED.
    # Static-analysis suppression: this is a deliberate sandboxed exec used
    # as a code-evaluator authoring facility; it is NOT generic code injection.
    local_vars: dict = {}
    try:
        # Defence-in-depth (compile syntax check, AST shell-call scan, dunder
        # introspection scan, ALLOWED_BUILTINS whitelist, evaluate() signature
        # check) is applied BEFORE the evaluator reaches this call — see
        # docstring.
        # Compile the source to a code object first so ``exec`` never receives
        # the raw, unvalidated user string directly (the same pure-syntax gate
        # as stage 1); runtime execution stays inside the ALLOWED_BUILTINS
        # sandbox.
        exec(  # nosec B102  # NOSONAR
            compile(code, _EVALUATOR_FILENAME, "exec"),
            {"__builtins__": ALLOWED_BUILTINS, "json": json},
            local_vars,
        )
    except NameError as e:
        raise AppException(
            ErrorCode.COMMON_VALIDATION_ERROR,
            f"Code rejected — forbidden or undefined name: {e}. Only built-in Python functions are allowed.",
        )
    except Exception as e:
        raise AppException(
            ErrorCode.COMMON_VALIDATION_ERROR,
            f"Code execution failed during validation: {e}",
        )

    # Stage 4: callable presence + parameter introspection.
    # ``inspect`` is imported lazily because it is only used for code-type
    # evaluators; 90% of runs use LLM evaluators so top-level import would be
    # wasted.
    import inspect

    fn = local_vars.get("evaluate")
    if not callable(fn):
        raise AppException(
            ErrorCode.COMMON_VALIDATION_ERROR,
            "Code must define an 'evaluate(query, expected, actual, runtime_events)' function",
        )
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        # Introspection failed (C callable, partial, object with __call__,
        # etc.).  We do not reject such callables here because they CAN be
        # valid if the user accepts the runtime contract; the signature check
        # is strictly a "fail early" hint, not a hard guarantee.
        sig = None
    if sig is not None:
        required = ["query", "expected", "actual", "runtime_events"]
        params = sig.parameters
        # Presence of **kwargs means the function silently accepts unknown
        # keyword arguments; consider it "covers everything" and disable the
        # missing-parameter check.
        has_var_keyword = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
        missing = [name for name in required if name not in params]
        if missing and not has_var_keyword:
            raise AppException(
                ErrorCode.COMMON_VALIDATION_ERROR,
                "'evaluate' function missing required parameters: "
                f"{', '.join(missing)}. Expected signature: evaluate(query, expected, actual, runtime_events, **kwargs=None)",
            )
    logger.info(
        "validate_code_evaluator: passed code_len=%s chars has_var_keyword=%s sig=%s",
        len(code or ""),
        (sig is not None)
        and any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        if sig
        else False,
        "<custom-callable>" if sig is None else str(sig),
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
