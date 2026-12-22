# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for evaluation scoring and code validation."""

import inspect
import time

import pytest
from contracts.constants.constants import DEFAULT_PASS_THRESHOLD
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from management.services.evaluation.rules import _is_all_pass, validate_code_evaluator
from nexent.core.agents.evaluation import evaluation_sandbox_runner
from nexent.core.agents.evaluation.scoring import _run_code_evaluators


class TestIsAllPass:
    def test_empty_scores_false(self):
        # Branch 1: not scores → False
        assert _is_all_pass({}) is False

    def test_non_numeric_values_skipped_but_numeric_present(self):
        # One valid numeric + some garbage → numeric_seen=True and the garbage ignored
        scores = {
            "ev1": 0.9,
            "ev2": "rejected",
            "ev3": None,
            "ev4": {"structured": True},
        }
        thresholds = {"ev1": 0.5}
        assert _is_all_pass(scores, thresholds) is True

    def test_no_thresholds_map_uses_default_for_all(self):
        # thresholds=None, 3 evaluators all default 0.5
        assert _is_all_pass({"a": 0.9, "b": 0.5, "c": 0.6}) is True
        # one dips below default
        assert _is_all_pass({"a": 0.9, "b": 0.49, "c": 0.6}) is False


# ---------------------------------------------------------------------------
# 5. Unit tests – validate_code_evaluator (10+ branches: 4 stages, signature)
# ---------------------------------------------------------------------------

_GOOD_EVAL_FULL_SIG = """
def evaluate(query, expected, actual, runtime_events, **kwargs):
    if not actual:
        return {"score": 0.0, "reason": "empty answer"}
    score = 1.0 if expected == actual else 0.0
    return {"score": float(score), "reason": "strict equality"}
"""

_GOOD_EVAL_WITH_KWARGS_ONLY = """
def evaluate(**kwargs):
    actual = kwargs.get("actual", "")
    return {"score": float(bool(actual)), "reason": "any non-empty string ok"}
"""

_GOOD_EVAL_EXACT_4_PARAMS = """
def evaluate(query, expected, actual, runtime_events):
    return {"score": 1.0, "reason": "ok"}
"""


class TestValidateCodeEvaluator:
    # ---- Stage 1 – SyntaxError -------------------------------------------

    def test_stage1_syntax_error(self):
        with pytest.raises(AppException) as exc_info:
            validate_code_evaluator("def evaluate(: pass")
        assert "Code syntax error" in exc_info.value.message
        assert exc_info.value.error_code == ErrorCode.COMMON_VALIDATION_ERROR

    # ---- Stage 2 – AST forbidden calls -----------------------------------

    def test_stage2_forbidden_dynamic_import(self):
        code = """
def evaluate(query, expected, actual, runtime_events, **kwargs):
    m = __import__("os")
    return {"score": 0.0}
"""
        with pytest.raises(AppException):
            validate_code_evaluator(code)

    # ---- Stage 3 – Sandboxed exec ----------------------------------------

    @pytest.mark.parametrize("name", ["open", "eval", "os"])
    def test_unavailable_builtins_and_modules_are_rejected(self, name):
        with pytest.raises(AppException, match="forbidden or undefined name"):
            validate_code_evaluator(f"{name}\n{_GOOD_EVAL_EXACT_4_PARAMS}")

    def test_stage3_generic_exec_exception(self):
        # Top-level code throws a non-NameError: division-by-zero at module-load.
        code = """
x = 1 / 0
def evaluate(query, expected, actual, runtime_events, **kwargs):
    return {"score": 1.0}
"""
        with pytest.raises(AppException) as exc_info:
            validate_code_evaluator(code)
        assert "Code execution failed" in exc_info.value.message

    # ---- Stage 4 – Signature check ---------------------------------------

    def test_stage4_no_evaluate_function(self):
        code = """
def helper(x):
    return x + 1
"""
        with pytest.raises(AppException) as exc_info:
            validate_code_evaluator(code)
        # The real message wraps the signature in single quotes.
        assert "must define" in exc_info.value.message
        assert (
            "query" in exc_info.value.message
            and "runtime_events" in exc_info.value.message
        )

    def test_stage4_missing_required_params_no_kwargs(self):
        # Intentionally only 2 of the 4 required params → strict missing-param error.
        code = """
def evaluate(query, expected):
    return {"score": 1.0, "reason": "missing runtime_events and actual"}
"""
        with pytest.raises(AppException) as exc_info:
            validate_code_evaluator(code)
        assert "missing required parameters" in exc_info.value.message
        # Both missing params should be named.
        assert "actual" in exc_info.value.message
        assert "runtime_events" in exc_info.value.message

    def test_stage4_kwargs_fills_all_missing_params(self):
        # Missing the 4 required params explicitly, but **kwargs is present → OK.
        # No assert on exception – must NOT raise.
        validate_code_evaluator(_GOOD_EVAL_WITH_KWARGS_ONLY)

    def test_stage4_exact_4_param_signature_passes(self):
        validate_code_evaluator(_GOOD_EVAL_EXACT_4_PARAMS)

    def test_stage4_non_introspectable_callable_allowed(self, monkeypatch):
        # Validation runs user code in a sandbox child process, so an
        # in-process inspect monkeypatch cannot reach it any more. Exercise
        # the runner's signature stage directly: the introspection failure
        # must fall back to accepting the callable.
        signature = inspect.signature

        def reject_evaluator_signature(callable_object, *args, **kwargs):
            if getattr(callable_object, "__name__", None) == "evaluate":
                raise ValueError("Signature unavailable")
            return signature(callable_object, *args, **kwargs)

        monkeypatch.setattr(inspect, "signature", reject_evaluator_signature)
        outcome = evaluation_sandbox_runner.run_payload(
            {"mode": "validate", "code": _GOOD_EVAL_EXACT_4_PARAMS}
        )
        assert outcome["ok"] is True
        assert outcome["result"]["signature_introspectable"] is False
        assert outcome["result"]["signature"] == "<custom-callable>"


# ---------------------------------------------------------------------------
# 6. Sanity tests – ensure DEFAULT_PASS_THRESHOLD == 0.5 (contract anchor)
# ---------------------------------------------------------------------------


def test_default_pass_threshold_is_half():
    """Keep the default threshold aligned with the fallback assertions."""
    assert DEFAULT_PASS_THRESHOLD == 0.5


# ---------------------------------------------------------------------------
# 7. Regression – user evaluator code must run in a killed-on-timeout child
# ---------------------------------------------------------------------------

# Reproduces the audit defect: top-level `while True: pass` used to freeze the
# whole Management event loop (validation) and the evaluation worker
# (scoring) because exec ran in-process without any timeout.
_INFINITE_TOP_LEVEL_LOOP = """
while True:
    pass


def evaluate(query, expected, actual, runtime_events):
    return {"score": 1.0, "reason": "unreachable"}
"""

# Bounded loop that still exceeds the 1s test timeout (~2.7s measured).
_SLOW_FINITE_TOP_LEVEL_LOOP = """
total = 0
for i in range(150_000_000):
    total = total + i


def evaluate(query, expected, actual, runtime_events):
    return {"score": 1.0, "reason": "done"}
"""

_CODE_STRICT_EQUALITY = """
def evaluate(query, expected, actual, runtime_events, **kwargs):
    score = 1.0 if expected == actual else 0.0
    return {"score": score, "reason": "strict equality"}
"""

_CODE_COUNTS_RUNTIME_EVENTS = """
def evaluate(query, expected, actual, runtime_events, **kwargs):
    return {"score": float(len(runtime_events)), "reason": "counted"}
"""

_CODE_RAISES_VALUE_ERROR = """
def evaluate(query, expected, actual, runtime_events):
    raise ValueError("boom")
"""

_CODE_RETURNS_NON_DICT = """
def evaluate(query, expected, actual, runtime_events):
    return 5
"""

_CODE_INFINITE_EVALUATE_LOOP = """
def evaluate(query, expected, actual, runtime_events):
    x = 0
    while True:
        x = x + 1
"""


class TestCodeEvaluatorSandboxIsolation:
    """Non-terminating or crashing user code stays bounded and isolated."""

    def test_validation_infinite_loop_times_out(self):
        start = time.monotonic()
        with pytest.raises(AppException) as exc_info:
            validate_code_evaluator(_INFINITE_TOP_LEVEL_LOOP, timeout=1.0)
        elapsed = time.monotonic() - start
        assert exc_info.value.error_code == ErrorCode.COMMON_VALIDATION_ERROR
        assert "timed out" in exc_info.value.message
        # Pre-fix this call never returned; keep the bound generous for CI.
        assert elapsed < 20

    def test_validation_slow_finite_loop_times_out(self):
        with pytest.raises(AppException) as exc_info:
            validate_code_evaluator(_SLOW_FINITE_TOP_LEVEL_LOOP, timeout=1.0)
        assert exc_info.value.error_code == ErrorCode.COMMON_VALIDATION_ERROR
        assert "timed out" in exc_info.value.message

    def test_scoring_infinite_loop_returns_zero_score(self):
        start = time.monotonic()
        scores, reasons = _run_code_evaluators(
            {1: {"name": "loop", "code": _CODE_INFINITE_EVALUATE_LOOP}},
            "q",
            "e",
            "a",
            [],
            timeout=1.0,
        )
        elapsed = time.monotonic() - start
        assert scores == {"loop": 0.0}
        assert "timed out" in reasons["loop"]
        assert elapsed < 20

    def test_scoring_success_roundtrip_preserves_inputs(self):
        scores, reasons = _run_code_evaluators(
            {2: {"name": "eq", "code": _CODE_STRICT_EQUALITY}},
            "q",
            "same",
            "same",
            [],
            timeout=5.0,
        )
        assert scores == {"eq": 1.0}
        assert reasons == {"eq": "strict equality"}

    def test_scoring_passes_runtime_events_through(self):
        scores, _reasons = _run_code_evaluators(
            {3: {"name": "cnt", "code": _CODE_COUNTS_RUNTIME_EVENTS}},
            "q",
            "e",
            "a",
            [{"type": "tool"}, {"type": "kb"}],
            timeout=5.0,
        )
        assert scores == {"cnt": 2.0}

    def test_scoring_exception_records_zero_and_error_reason(self):
        scores, reasons = _run_code_evaluators(
            {4: {"name": "boom", "code": _CODE_RAISES_VALUE_ERROR}},
            "q",
            "e",
            "a",
            [],
            timeout=5.0,
        )
        assert scores == {"boom": 0.0}
        assert reasons["boom"].startswith("Code evaluator error")
        assert "boom" in reasons["boom"]

    def test_scoring_non_dict_result_records_zero_and_error_reason(self):
        scores, reasons = _run_code_evaluators(
            {5: {"name": "int_result", "code": _CODE_RETURNS_NON_DICT}},
            "q",
            "e",
            "a",
            [],
            timeout=5.0,
        )
        assert scores == {"int_result": 0.0}
        assert reasons["int_result"].startswith("Code evaluator error")

    def test_runner_classifies_name_error(self):
        # In-process runner check: an unavailable builtin must be reported as
        # an exec-stage NameError so validation maps it to the whitelist copy.
        outcome = evaluation_sandbox_runner.run_payload(
            {"mode": "validate", "code": f"open\n{_GOOD_EVAL_EXACT_4_PARAMS}"}
        )
        assert outcome["ok"] is False
        assert outcome["stage"] == "exec"
        assert outcome["error_type"] == "NameError"

    def test_whitelist_excludes_interpreter_escape_hatches(self):
        # The whitelist must never gain names that let user code bypass the
        # per-stage error reporting (SystemExit/exit), flood the stdout
        # protocol channel (print), touch the filesystem (open) or re-enter
        # the interpreter (eval/exec/input).  The runner's BaseException
        # guard stays as defence-in-depth even though these names already
        # fail with NameError.
        for name in (
            "SystemExit",
            "exit",
            "print",
            "open",
            "eval",
            "exec",
            "input",
            "compile",
        ):
            assert name not in evaluation_sandbox_runner.ALLOWED_BUILTINS
