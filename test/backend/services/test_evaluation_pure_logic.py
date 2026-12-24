# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for evaluation scoring and code validation."""

import inspect
import sys
import time
from unittest.mock import MagicMock

import pytest
from contracts.constants.constants import DEFAULT_PASS_THRESHOLD
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from management.services.evaluation.rules import _is_all_pass, validate_code_evaluator
from nexent.core.agents.evaluation import evaluation_sandbox_runner
from nexent.core.agents.evaluation.scoring import _run_code_evaluators, _run_evaluator_sandbox, _score_with_evaluators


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

# Allocates ~1.6 GB of pointers, far above the sandbox's RLIMIT_AS ceiling,
# proving the kernel-level memory cap rather than the wall-clock kill.
_CODE_ALLOCATES_BEYOND_SANDBOX_LIMIT = """
def evaluate(query, expected, actual, runtime_events):
    big = [0] * 200_000_000
    return {"score": float(len(big)), "reason": "unreachable"}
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

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX rlimits only")
    def test_sandbox_memory_limit_caps_runaway_allocation(self):
        outcome = _run_evaluator_sandbox(
            {
                "mode": "evaluate",
                "code": _CODE_ALLOCATES_BEYOND_SANDBOX_LIMIT,
                "query": "q",
                "expected": "e",
                "actual": "a",
                "runtime_events": [],
            },
            10.0,
        )
        # The child reports MemoryError through the error envelope instead of
        # growing until the wall-clock timeout kills it.
        assert outcome["ok"] is False
        assert outcome["stage"] == "evaluate"
        assert outcome["error_type"] == "MemoryError"

    def test_sandbox_stop_check_kills_child_early(self):
        start = time.monotonic()
        outcome = _run_evaluator_sandbox(
            {
                "mode": "evaluate",
                "code": _CODE_INFINITE_EVALUATE_LOOP,
                "query": "q",
                "expected": "e",
                "actual": "a",
                "runtime_events": [],
            },
            10.0,
            stop_check=lambda: True,
        )
        elapsed = time.monotonic() - start
        assert outcome["ok"] is False
        assert outcome["stage"] == "stopped"
        # Killed at the first poll instead of waiting out the timeout.
        assert elapsed < 6

    def test_sandbox_stop_check_never_true_falls_back_to_timeout(self):
        outcome = _run_evaluator_sandbox(
            {
                "mode": "evaluate",
                "code": _CODE_INFINITE_EVALUATE_LOOP,
                "query": "q",
                "expected": "e",
                "actual": "a",
                "runtime_events": [],
            },
            1.0,
            stop_check=lambda: False,
        )
        assert outcome["ok"] is False
        assert outcome["stage"] == "timeout"

    def test_sandbox_stop_check_raising_falls_back_to_timeout(self):
        """A stop probe that raises (e.g. transient DB error) must neither
        propagate nor leak the child: the deadline still bounds the wait."""

        def _broken_check():
            raise RuntimeError("db connection reset")

        outcome = _run_evaluator_sandbox(
            {
                "mode": "evaluate",
                "code": _CODE_INFINITE_EVALUATE_LOOP,
                "query": "q",
                "expected": "e",
                "actual": "a",
                "runtime_events": [],
            },
            1.0,
            stop_check=_broken_check,
        )
        assert outcome["ok"] is False
        assert outcome["stage"] == "timeout"

    def test_scoring_skips_code_evaluators_when_stopped(self):
        scores, reasons = _run_code_evaluators(
            {
                1: {"name": "a", "code": _CODE_STRICT_EQUALITY},
                2: {"name": "b", "code": _CODE_STRICT_EQUALITY},
            },
            "q",
            "e",
            "a",
            [],
            timeout=5.0,
            stop_check=lambda: True,
        )
        assert scores == {"a": 0.0, "b": 0.0}
        assert set(reasons.values()) == {
            "Code evaluator skipped: evaluation was cancelled"
        }

    def test_scoring_stops_before_judge_submission_when_stopped(self):
        submit_judge = MagicMock()
        scores, reasons = _score_with_evaluators(
            {
                1: {"name": "code-eval", "evaluator_type": "code",
                    "code": _CODE_STRICT_EQUALITY},
                2: {"name": "llm-eval", "evaluator_type": "llm", "prompt": "p"},
            },
            "sys",
            "t1",
            "q",
            "e",
            "a",
            9,
            user_id="u1",
            submit_judge=submit_judge,
            call_judge=MagicMock(),
            stop_check=lambda: True,
        )
        submit_judge.assert_not_called()
        assert scores == {"code-eval": 0.0}
        assert "skipped" in reasons["code-eval"]
        assert "llm-eval" not in scores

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


# ---------------------------------------------------------------------------
# Sandbox child-process runner: error envelopes and signature branches. These
# run the runner module in-process (the subprocess path itself cannot report
# coverage) so every failure envelope stays covered by the patch gate.
# ---------------------------------------------------------------------------

class TestEvaluationSandboxRunnerEnvelopes:
    @pytest.fixture
    def runner(self):
        from nexent.core.agents.evaluation import evaluation_sandbox_runner

        return evaluation_sandbox_runner

    def test_error_envelope_accepts_plain_string(self, runner):
        assert runner._error("crash", "boom") == {
            "ok": False, "stage": "crash", "error_type": "Error", "message": "boom",
        }

    def test_apply_resource_limits_tolerates_bad_payloads(self, runner):
        # Limits only apply in the spawned child's main(); in-process callers
        # (and malformed payloads) must be strict no-ops.
        runner._apply_resource_limits(None)
        runner._apply_resource_limits("nope")
        runner._apply_resource_limits({"memory_bytes": "big", "cpu_seconds": -3})

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX rlimits only")
    def test_apply_resource_limits_sets_kernel_ceiling(self, runner):
        # Verify in a throwaway child process: applying (and especially
        # RESTORING) rlimits in the test process itself is impossible — an
        # unprivileged process can never raise a hard limit it just lowered,
        # so a setrlimit-based "finally restore" raises ValueError on CI.
        import json as _json
        import subprocess as _subprocess
        from pathlib import Path

        sdk_root = Path(runner.__file__).parents[4]
        probe = (
            "import json, resource, sys\n"
            f"sys.path.insert(0, {str(sdk_root)!r})\n"
            "from nexent.core.agents.evaluation.evaluation_sandbox_runner"
            " import _apply_resource_limits\n"
            '_apply_resource_limits({"cpu_seconds": 2})\n'
            "print(json.dumps(resource.getrlimit(resource.RLIMIT_CPU)))\n"
        )
        completed = _subprocess.run(
            [sys.executable, "-c", probe], capture_output=True, encoding="utf-8", timeout=60
        )
        assert completed.returncode == 0, completed.stderr
        assert _json.loads(completed.stdout.strip()) == [2, 2]

    def test_error_envelope_uses_exception_type(self, runner):
        outcome = runner._error("exec", ValueError("bad"))
        assert outcome["error_type"] == "ValueError" and outcome["message"] == "bad"

    def test_check_signature_missing_evaluate(self, runner):
        outcome = runner._check_signature({})
        assert outcome["ok"] is False
        assert outcome["error_type"] == "MissingEvaluate"

    def test_check_signature_missing_parameters(self, runner):
        local_vars: dict = {}
        exec(compile("def evaluate(query):\n    return None\n", "<t>", "exec"), {}, local_vars)
        outcome = runner._check_signature(local_vars)
        assert outcome["ok"] is False
        assert outcome["error_type"] == "MissingParameters"
        assert "expected" in outcome["message"]

    def test_check_signature_non_introspectable_callable(self, runner):
        class Weird:
            __signature__ = 123  # invalid signature object -> inspect raises TypeError

            def __call__(self, *args, **kwargs):
                return {}

        outcome = runner._check_signature({"evaluate": Weird()})
        assert outcome["ok"] is True
        assert outcome["result"]["signature_introspectable"] is False

    def test_run_evaluate_missing_fn_raises(self, runner):
        with pytest.raises(TypeError):
            runner._run_evaluate({}, {"mode": "evaluate"})

    def test_run_evaluate_non_dict_result_raises(self, runner):
        local_vars: dict = {}
        exec(compile(
            "def evaluate(query, expected, actual, runtime_events):\n    return 'nope'\n",
            "<t>", "exec"), {}, local_vars)
        with pytest.raises(TypeError):
            runner._run_evaluate(local_vars, {"mode": "evaluate"})

    def test_run_evaluate_normalises_result(self, runner):
        local_vars: dict = {}
        exec(compile(
            "def evaluate(query, expected, actual, runtime_events):\n    return {'score': 1, 'reason': 'ok'}\n",
            "<t>", "exec"), {}, local_vars)
        outcome = runner._run_evaluate(local_vars, {})
        assert outcome == {"ok": True, "result": {"score": 1.0, "reason": "ok"}}

    def test_run_payload_exec_failure_envelope(self, runner):
        outcome = runner.run_payload({"mode": "validate", "code": "import os\n"})
        assert outcome["ok"] is False and outcome["stage"] == "exec"

    def test_run_payload_evaluate_error_envelope(self, runner):
        code = "def evaluate(query, expected, actual, runtime_events):\n    raise RuntimeError('nope')\n"
        outcome = runner.run_payload({"mode": "evaluate", "code": code, "query": "q"})
        assert outcome["ok"] is False
        assert outcome["stage"] == "evaluate"
        # The error type depends on the runner's builtin whitelist; the branch
        # under test is the evaluate-stage envelope itself.
        assert outcome["error_type"]

    def test_run_payload_evaluate_non_dict_envelope(self, runner):
        code = "def evaluate(query, expected, actual, runtime_events):\n    return 'x'\n"
        outcome = runner.run_payload({"mode": "evaluate", "code": code})
        assert outcome["ok"] is False and outcome["stage"] == "evaluate"

    def test_run_payload_validate_ok(self, runner):
        code = (
            "def evaluate(query, expected, actual, runtime_events, **kwargs):\n"
            "    return {'score': 1.0, 'reason': 'ok'}\n"
        )
        outcome = runner.run_payload({"mode": "validate", "code": code})
        assert outcome["ok"] is True
        assert outcome["result"]["has_var_keyword"] is True

    def test_main_writes_result_envelope(self, runner, monkeypatch, capsys):
        import io as _io
        import json as _json

        payload = _json.dumps({
            "mode": "validate",
            "code": "def evaluate(query, expected, actual, runtime_events):\n    return {'score': 1.0}\n",
        })
        monkeypatch.setattr("sys.stdin", _io.StringIO(payload))
        assert runner.main() == 0
        assert _json.loads(capsys.readouterr().out.strip())["ok"] is True

    def test_standalone_execution_covers_entrypoint(self, runner):
        """Run the child script exactly as the parent does: python -I, JSON on stdin."""
        import json as _json
        import subprocess as _subprocess
        import sys as _sys

        payload = _json.dumps({
            "mode": "evaluate",
            "code": "def evaluate(query, expected, actual, runtime_events):\n    return {'score': 0.5, 'reason': 'r'}\n",
            "query": "q", "expected": "e", "actual": "a", "runtime_events": [],
        })
        completed = _subprocess.run(
            [_sys.executable, "-I", str(runner.__file__)],
            input=payload, capture_output=True, encoding="utf-8", timeout=60,
        )
        assert completed.returncode == 0
        envelope = _json.loads(completed.stdout.strip())
        assert envelope == {"ok": True, "result": {"score": 0.5, "reason": "r"}}


class TestSandboxDriverEnvelopes:
    """The parent-side sandbox driver must never raise on child failures."""

    @pytest.fixture
    def scoring(self):
        from nexent.core.agents.evaluation import scoring as engine_scoring

        return engine_scoring

    @pytest.fixture
    def fake_subprocess(self, monkeypatch, scoring):
        import subprocess as real_subprocess
        from types import SimpleNamespace

        holder = {}

        class _FakePopen:
            def __init__(self, args, **kwargs):
                holder["last_kwargs"] = kwargs
                failure = holder.get("raise")
                if isinstance(failure, OSError):
                    # Spawn failures raise from the constructor.
                    raise failure
                self.returncode = holder.get("returncode", 0)
                self._stdout = holder.get("stdout", "{}")
                self._stderr = holder.get("stderr", "")

            def communicate(self, input=None, timeout=None):
                failure = holder.get("raise")
                if failure is not None:
                    raise failure
                holder.setdefault("inputs", []).append(input)
                return self._stdout, self._stderr

            def kill(self):
                holder["killed"] = True

        monkeypatch.setattr(
            scoring, "subprocess",
            SimpleNamespace(
                Popen=_FakePopen,
                PIPE=real_subprocess.PIPE,
                TimeoutExpired=real_subprocess.TimeoutExpired,
            ),
        )
        return holder

    def test_timeout_envelope(self, scoring, fake_subprocess):
        import subprocess as subprocess_module

        fake_subprocess["raise"] = subprocess_module.TimeoutExpired(cmd="x", timeout=1)
        outcome = scoring._run_evaluator_sandbox({"mode": "validate", "code": "x"}, 5)
        assert outcome == {
            "ok": False, "stage": "timeout", "error_type": "TimeoutExpired",
            "message": "sandbox execution exceeded the configured timeout",
        }
        assert fake_subprocess.get("killed") is True

    def test_driver_envelope(self, scoring, fake_subprocess):
        fake_subprocess["raise"] = OSError("spawn failed")
        outcome = scoring._run_evaluator_sandbox({"mode": "validate", "code": "x"}, 5)
        assert outcome["ok"] is False and outcome["stage"] == "driver"
        assert outcome["error_type"] == "OSError"

    def test_driver_envelope_on_unserializable_payload(self, scoring, fake_subprocess):
        # Payload serialisation sits inside the driver's "never raises"
        # contract: a non-JSON payload degrades to the driver envelope and
        # never spawns a child.
        outcome = scoring._run_evaluator_sandbox({"bad": object()}, 5)
        assert outcome["ok"] is False and outcome["stage"] == "driver"
        assert outcome["error_type"] == "TypeError"
        assert "last_kwargs" not in fake_subprocess

    def test_crash_envelope_on_nonzero_exit(self, scoring, fake_subprocess):
        fake_subprocess["returncode"] = 1
        fake_subprocess["stdout"] = ""
        fake_subprocess["stderr"] = "boom-tail"
        outcome = scoring._run_evaluator_sandbox({"mode": "validate", "code": "x"}, 5)
        assert outcome["ok"] is False and outcome["stage"] == "crash"
        assert "boom-tail" in outcome["message"]

    def test_crash_envelope_on_empty_stdout(self, scoring, fake_subprocess):
        fake_subprocess["stdout"] = "   "
        outcome = scoring._run_evaluator_sandbox({"mode": "validate", "code": "x"}, 5)
        assert outcome["ok"] is False and outcome["stage"] == "crash"

    def test_crash_envelope_on_invalid_json(self, scoring, fake_subprocess):
        fake_subprocess["stdout"] = "not json"
        outcome = scoring._run_evaluator_sandbox({"mode": "validate", "code": "x"}, 5)
        assert outcome["ok"] is False and outcome["stage"] == "crash"

    def test_crash_envelope_on_non_dict_result(self, scoring, fake_subprocess):
        fake_subprocess["stdout"] = "[1]"
        outcome = scoring._run_evaluator_sandbox({"mode": "validate", "code": "x"}, 5)
        assert outcome["ok"] is False and outcome["stage"] == "crash"

    def test_driver_envelope_kills_child_on_unexpected_error(self, scoring, fake_subprocess):
        # Any unexpected error while the child is alive (not TimeoutExpired,
        # not a spawn OSError) must kill+reap the child and degrade to the
        # driver envelope — never propagate and never leak the child.
        fake_subprocess["raise"] = RuntimeError("boom")
        outcome = scoring._run_evaluator_sandbox({"mode": "validate", "code": "x"}, 5)
        assert outcome["ok"] is False and outcome["stage"] == "driver"
        assert outcome["error_type"] == "RuntimeError"
        assert fake_subprocess.get("killed") is True

    def test_driver_embeds_resource_limits_in_payload(self, scoring, fake_subprocess):
        # Limits travel in the payload JSON (applied by the child at entry)
        # instead of preexec_fn, which can deadlock between fork and exec in
        # a multi-threaded parent and block Popen before the timeout starts.
        import json as _json

        scoring._run_evaluator_sandbox({"mode": "validate", "code": "x"}, 5)
        assert "preexec_fn" not in fake_subprocess["last_kwargs"]
        payload = _json.loads(fake_subprocess["inputs"][0])
        rlimits = payload.get("rlimits")
        assert isinstance(rlimits, dict)
        assert rlimits["memory_bytes"] == scoring._SANDBOX_MEMORY_LIMIT_BYTES
        assert rlimits["cpu_seconds"] == 6  # timeout + 1s grace


class TestExtractJsonObjectTolerance:
    @pytest.fixture
    def scoring(self):
        from nexent.core.agents.evaluation import scoring as engine_scoring

        return engine_scoring

    def test_direct_parse_non_object_falls_through(self, scoring):
        assert scoring._extract_json_object("[1, 2]") is None
        assert scoring._extract_json_object('"just text"') is None

    def test_invalid_fence_then_brace_scan_recovers(self, scoring):
        text = 'try:\n```json\nnope\n```\nthen {"score": 1}\n'
        assert scoring._extract_json_object(text) == {"score": 1}

    def test_brace_scan_skips_unparseable_fragments(self, scoring):
        assert scoring._extract_json_object("noise {1: 2} tail") is None

    def test_brace_scan_handles_escaped_quotes(self, scoring):
        text = 'x {"a": "say \\"hi\\""} y'
        assert scoring._extract_json_object(text) == {"a": 'say "hi"'}


class TestValidateScanRejections:
    """Stage-2 AST scans reject dangerous code before the sandbox runs."""

    def test_validate_rejects_shell_calls(self):
        code = "import subprocess\n\ndef evaluate(query, expected, actual, runtime_events):\n    return {'score': 1}\n"
        with pytest.raises(AppException):
            validate_code_evaluator(code)

    def test_validate_rejects_dunder_introspection(self):
        code = "x = object.__class__\n\ndef evaluate(query, expected, actual, runtime_events):\n    return {'score': 1}\n"
        with pytest.raises(AppException):
            validate_code_evaluator(code)


class TestRaiseValidationErrorBranches:
    """The authoring-time error mapping covers every sandbox failure stage."""

    @pytest.fixture
    def rules(self):
        from management.services.evaluation import rules

        return rules

    def test_signature_missing_parameters_lists_them(self, rules):
        with pytest.raises(AppException) as excinfo:
            rules._raise_validation_error(
                {"stage": "signature", "error_type": "MissingParameters", "message": "expected"},
                5,
            )
        assert "missing required parameters" in str(excinfo.value)

    def test_signature_without_evaluate_function(self, rules):
        with pytest.raises(AppException) as excinfo:
            rules._raise_validation_error({"stage": "signature", "message": ""}, 5)
        assert "Code must define an 'evaluate" in str(excinfo.value)

    def test_sandbox_crash_maps_to_internal_error(self, rules):
        with pytest.raises(AppException) as excinfo:
            rules._raise_validation_error({"stage": "crash", "message": "segfault"}, 5)
        assert excinfo.value.error_code == ErrorCode.SYSTEM_INTERNAL_ERROR


class TestRunPayloadSignatureEnvelope:
    """run_payload must turn a crashing signature check into an envelope."""

    def test_run_payload_signature_error_envelope(self, monkeypatch):
        from nexent.core.agents.evaluation import evaluation_sandbox_runner as runner

        def _boom(local_vars):
            raise RuntimeError("boom")

        monkeypatch.setattr(runner, "_check_signature", _boom)
        code = "def evaluate(query, expected, actual, runtime_events):\n    return {'score': 1}\n"
        outcome = runner.run_payload({"mode": "validate", "code": code})
        assert outcome["ok"] is False
        assert outcome["stage"] == "signature"
        assert outcome["error_type"] == "RuntimeError"
