# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import contextvars
import time
from unittest.mock import patch

import pytest

from sdk.nexent.core.tools.parallel_executor import (
    ParallelExecutorTool,
    _parallel_executor,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _echo(**kwargs):
    """Simple callable that returns its kwargs as a string."""
    return str(kwargs)


def _slow(seconds: float = 0.1, **kwargs):
    """Callable that sleeps before returning."""
    time.sleep(seconds)
    return f"done after {seconds}s"


def _raise(exc_type=ValueError, message="test error"):
    """Callable that raises an exception."""
    raise exc_type(message)


def _read_context(**kwargs):
    """Return the value stored in the test context variable."""
    return kwargs["context_var"].get()


# ---------------------------------------------------------------------------
# Basic 2-tuple mode
# ---------------------------------------------------------------------------

class TestTwoTupleMode:
    def test_empty_tasks_returns_empty_list(self):
        result = _parallel_executor([])
        assert result == []

    def test_single_task(self):
        result = _parallel_executor([(_echo, {"key": "value"})])
        assert len(result) == 1
        assert "key" in result[0]

# ---------------------------------------------------------------------------
# 3-tuple (named) mode
# ---------------------------------------------------------------------------

class TestThreeTupleMode:
    def test_named_tasks_return_dict(self):
        result = _parallel_executor(
            [
                (_echo, {"v": "a"}, "task_a"),
                (_echo, {"v": "b"}, "task_b"),
            ],
        )
        assert isinstance(result, dict)
        assert set(result.keys()) == {"task_a", "task_b"}

# ---------------------------------------------------------------------------
# Error cases
# ---------------------------------------------------------------------------

class TestErrorHandling:
    def test_mixed_two_and_three_tuples_raises_value_error(self):
        with pytest.raises(ValueError, match="same format"):
            _parallel_executor(
                [
                    (_echo, {"a": 1}),
                    (_echo, {"b": 2}, "named"),
                ],
            )

    def test_non_callable_returns_error_string(self):
        result = _parallel_executor([("not_a_function", {"x": 1})])
        assert "Not callable" in result[0]

    def test_non_dict_kwargs_returns_error_string(self):
        result = _parallel_executor([(_echo, "not_a_dict")])
        assert "kwargs must be a dict" in result[0]

    def test_exception_in_task_is_captured(self):
        result = _parallel_executor([(_raise, {})])
        assert "Failed" in result[0]


# ---------------------------------------------------------------------------
# Timeout
# ---------------------------------------------------------------------------

class TestTimeout:
    def test_timeout_is_captured_as_error_string(self):
        result = _parallel_executor(
            [(_slow, {"seconds": 0.5})],
            timeout=0.1,
        )
        assert "Timed out" in result[0]


# ---------------------------------------------------------------------------
# max_workers
# ---------------------------------------------------------------------------

class TestMaxWorkers:
    def test_max_workers_limits_concurrency(self):
        """With max_workers=1, tasks should run sequentially."""
        start = time.perf_counter()
        result = _parallel_executor(
            [
                (_slow, {"seconds": 0.05}),
                (_slow, {"seconds": 0.05}),
                (_slow, {"seconds": 0.05}),
            ],
            max_workers=1,
        )
        elapsed = time.perf_counter() - start

        assert len(result) == 3
        # Sequential: 3 × 0.05 ≈ 0.15s + overhead
        assert elapsed >= 0.15

# ---------------------------------------------------------------------------
# ParallelExecutorTool (Tool class wrapper)
# ---------------------------------------------------------------------------

class TestParallelExecutorTool:
    def test_fractional_configured_default_timeout(self):
        tool = ParallelExecutorTool(default_timeout_seconds=0.25)
        assert tool.inputs["timeout"]["default"] == 0.25
        assert tool.inputs["timeout"]["type"] == "number"

        result = tool.forward(tasks=[(_slow, {"seconds": 0.5})])

        assert result == ["[task-0] Timed out after 0.25s."]

    @pytest.mark.parametrize("timeout", [0, -1, True, "1.5", None, float("nan"), float("inf")])
    def test_invalid_configured_default_timeout(self, timeout):
        with pytest.raises(ValueError, match="finite positive number"):
            ParallelExecutorTool(default_timeout_seconds=timeout)

# ---------------------------------------------------------------------------
# Wrong tuple length
# ---------------------------------------------------------------------------

class TestWrongTupleLength:
    def test_mixed_length_without_3tuple_raises_value_error(self):
        """Providing a 2-tuple and a 4-tuple raises ValueError."""
        with pytest.raises(ValueError, match="each task must be a 2-tuple"):
            _parallel_executor(
                [
                    (_echo, {"a": 1}),
                    (_echo, {"b": 1}, "named", "extra"),
                ],
            )
