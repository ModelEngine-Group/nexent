# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Keep AgentOS timeout bindings aligned with the numeric configuration and SDK."""

import pytest
from pydantic import ValidationError

from contracts.agentos import ParallelExecutorBinding


@pytest.mark.parametrize("value", [1, 120, 120.0, 0.125, 37.5])
def test_parallel_timeout_accepts_finite_positive_seconds_without_rounding(value):
    binding = ParallelExecutorBinding(default_timeout_seconds=value)
    assert binding.default_timeout_seconds == value
    assert type(binding.default_timeout_seconds) is type(value)
    restored = ParallelExecutorBinding.model_validate_json(binding.model_dump_json())
    assert restored.default_timeout_seconds == value
    assert type(restored.default_timeout_seconds) is type(value)


@pytest.mark.parametrize("value", [0, -1, -0.5, True, False, "120", None,
                                 float("inf"), float("-inf"), float("nan")])
def test_parallel_timeout_rejects_invalid_or_coerced_values(value):
    with pytest.raises(ValidationError):
        ParallelExecutorBinding(default_timeout_seconds=value)
