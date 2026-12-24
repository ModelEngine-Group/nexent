# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Standalone child process that executes user-submitted evaluator code.

The parent (``nexent/core/agents/evaluation/scoring.py``, the shared
scoring engine) spawns this file with
``python -I <this file>``, sends one JSON payload on stdin and reads one JSON
result from stdout.  ``-I`` (isolated mode) drops the repository and site
directories from ``sys.path``, so this file must stay importable with the
standard library only.  It is also imported in-process by the parent to keep
a single ``ALLOWED_BUILTINS`` definition for both sides.

Payload shape::

    {"mode": "validate", "code": "<source>"}
    {"mode": "evaluate", "code": "<source>", "query": str, "expected": str,
     "actual": str, "runtime_events": [...], "rlimits": {...}?}

The optional ``rlimits`` object (``{"memory_bytes": int, "cpu_seconds":
int}``) is applied by the child to itself at process entry — see
``_apply_resource_limits``.  The parent never uses ``preexec_fn`` (it can
deadlock between fork and exec in a multi-threaded parent), so the child
is the one place the kernel-level ceilings can be installed safely.

Result shape (always exactly one JSON line on stdout)::

    {"ok": true, "result": {...}}
    {"ok": false, "stage": "exec|signature|evaluate|crash", "error_type": str,
     "message": str}

The child never raises: every failure is reported through the error envelope
so the parent can map it to the same user-facing messages as before.
"""

import inspect
import json
import sys

# Names exposed to user code as ``__builtins__``.  Deliberately excludes
# ``__import__``, ``open``, ``eval``, ``exec``, ``print``, ``globals`` and any
# way to reach the filesystem, network or interpreter internals.  The parent
# additionally passes the ``json`` module as a global, matching the historical
# sandbox contract ("only pure Python functions plus json").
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

_REQUIRED_PARAMETERS = ("query", "expected", "actual", "runtime_events")


def _error(stage: str, exc: BaseException | str) -> dict:
    """Build the failure envelope shared by every stage."""
    if isinstance(exc, str):
        return {"ok": False, "stage": stage, "error_type": "Error", "message": exc}
    return {
        "ok": False,
        "stage": stage,
        "error_type": type(exc).__name__,
        "message": str(exc),
    }


def _execute_user_code(code: str) -> dict:
    """Run the evaluator top-level statements in the whitelisted sandbox.

    Raises whatever the user code raises (including ``NameError`` for names
    outside the whitelist); the caller converts it to the error envelope.
    """
    local_vars: dict = {}
    # Static-analysis suppression: deliberate sandboxed exec of validated
    # evaluator code; the same ALLOWED_BUILTINS whitelist as the authoring
    # validation path is applied here (defence-in-depth with the parent's
    # AST scans).
    exec(  # nosec B102  # NOSONAR
        compile(code, _EVALUATOR_FILENAME, "exec"),
        {"__builtins__": ALLOWED_BUILTINS, "json": json},
        local_vars,
    )
    return local_vars


def _check_signature(local_vars: dict) -> dict:
    """Validate that the executed code exposed an ``evaluate`` function."""
    fn = local_vars.get("evaluate")
    if not callable(fn):
        return {
            "ok": False,
            "stage": "signature",
            "error_type": "MissingEvaluate",
            "message": "Code must define an 'evaluate(query, expected, actual, runtime_events)' function",
        }
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        # C callable, partial, object with __call__, ... — cannot introspect.
        # Accept it and let the runtime risk be the user's, matching the
        # historical authoring behaviour.
        return {
            "ok": True,
            "result": {
                "signature_introspectable": False,
                "has_var_keyword": False,
                "signature": "<custom-callable>",
            },
        }
    params = sig.parameters
    has_var_keyword = any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
    missing = [name for name in _REQUIRED_PARAMETERS if name not in params]
    if missing and not has_var_keyword:
        return {
            "ok": False,
            "stage": "signature",
            "error_type": "MissingParameters",
            "message": ", ".join(missing),
        }
    return {
        "ok": True,
        "result": {
            "signature_introspectable": True,
            "has_var_keyword": has_var_keyword,
            "signature": str(sig),
        },
    }


def _run_evaluate(local_vars: dict, payload: dict) -> dict:
    """Invoke the user's ``evaluate`` and normalise its result."""
    fn = local_vars.get("evaluate")
    if not callable(fn):
        raise TypeError(
            "evaluate() function is missing; the evaluator code is invalid"
        )
    result = fn(
        query=payload.get("query") or "",
        expected=payload.get("expected") or "",
        actual=payload.get("actual") or "",
        runtime_events=payload.get("runtime_events") or [],
    )
    if not isinstance(result, dict):
        raise TypeError("evaluate() must return a dict with 'score' and 'reason'")
    if payload.get("evolution"):
        # Preserve unscorable results and the process counters for paired comparisons.
        return {"ok": True, "result": {k: result[k] for k in ("score", "reason", "process_metrics") if k in result}}
    return {
        "ok": True,
        "result": {
            "score": float(result.get("score", 0)),
            "reason": str(result.get("reason", "")),
        },
    }


def _apply_resource_limits(limits) -> None:
    """Apply the payload's resource ceilings to this child process.

    Called once at process entry, AFTER exec — at this point the process is
    a fresh single-threaded interpreter, so ``setrlimit`` cannot hit the
    fork-time deadlock window that ``preexec_fn`` has in a multi-threaded
    parent.  Best effort: POSIX only (no ``resource`` module on Windows),
    and any failure is swallowed — the parent's wall-clock timeout still
    bounds the child, so a failed limit application degrades to timeout
    enforcement instead of blocking evaluation.
    """
    if not isinstance(limits, dict):
        return
    try:
        import resource
    except ImportError:
        return
    try:
        memory_bytes = limits.get("memory_bytes")
        if isinstance(memory_bytes, int) and memory_bytes > 0:
            resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
        cpu_seconds = limits.get("cpu_seconds")
        if isinstance(cpu_seconds, int) and cpu_seconds > 0:
            # Soft == hard: exceeding the limit terminates the child outright
            # instead of merely signalling it.
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    except (OSError, ValueError):
        # setrlimit can reject values above hard ceilings (e.g. inside a
        # container with lower caps).  Degrade to parent-side timeout only.
        print("sandbox: resource limits could not be applied", file=sys.stderr)


def run_payload(payload: dict) -> dict:
    """Execute one payload and return the result envelope.

    Never raises: user-code failures (including ``SystemExit``) are returned
    as error envelopes.  Timeout enforcement is the parent's job — it kills
    this process.
    """
    code = payload.get("code") or ""
    mode = payload.get("mode")
    try:
        local_vars = _execute_user_code(code)
    except BaseException as exc:  # noqa: BLE001 - reported, never raised
        return _error("exec", exc)
    if mode == "evaluate":
        try:
            return _run_evaluate(local_vars, payload)
        except BaseException as exc:  # noqa: BLE001 - reported, never raised
            return _error("evaluate", exc)
    try:
        return _check_signature(local_vars)
    except BaseException as exc:  # noqa: BLE001 - reported, never raised
        return _error("signature", exc)


def main() -> int:
    payload = json.loads(sys.stdin.read() or "{}")
    # Kernel-level ceilings first: they must cover the user code below (and
    # the top-level exec inside run_payload), so they are installed at this
    # process's entry point only — never in run_payload, which is also
    # imported in-process by the parent for ALLOWED_BUILTINS.
    _apply_resource_limits(payload.get("rlimits"))
    sys.stdout.write(json.dumps(run_payload(payload)) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
