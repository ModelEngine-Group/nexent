# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Preserve numeric timeout semantics through configuration and AgentOS snapshots."""

import pytest
from pydantic import ValidationError

from contracts.agentos import ParallelExecutorBinding, ToolBinding
from infrastructure.agent_tool_config import build_parallel_executor_tool_config
from infrastructure.system_configuration.env_import import _parse_environment_value
from management.services.agent.preparation.evaluation_snapshot import _export_parallel_executor_binding
from runtime.agentos.prepared_evaluation import _materialize_parallel_executor
from test.common.local_agent_tools import create_local_tool


@pytest.mark.parametrize("value", [120, 120.0, 0.25])
def test_parallel_timeout_preserves_valid_number_through_json(value):
    binding = ParallelExecutorBinding(default_timeout_seconds=value)
    restored = ParallelExecutorBinding.model_validate_json(binding.model_dump_json())
    assert restored.default_timeout_seconds == value
    assert type(restored.default_timeout_seconds) is type(value)


@pytest.mark.parametrize("raw", ["120", "0.25"])
def test_imported_timeout_exports_and_materializes_without_truncation(raw):
    value = _parse_environment_value("RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS", raw)
    assert isinstance(value, float)
    config = build_parallel_executor_tool_config(value)
    exported = _export_parallel_executor_binding(config)
    restored = ToolBinding.model_validate_json(exported.model_dump_json())
    materialized = _materialize_parallel_executor([restored])["parallel_executor"]
    tool = create_local_tool(materialized)
    assert tool.default_timeout_seconds == float(raw)
    assert tool.inputs["timeout"]["default"] == float(raw)
    assert materialized == config


@pytest.mark.parametrize("value", [0, 0.0, -1, -0.25, True, False, "120", None,
                                  float("inf"), float("-inf"), float("nan")])
def test_parallel_timeout_rejects_invalid_values(value):
    with pytest.raises(ValidationError):
        ParallelExecutorBinding(default_timeout_seconds=value)
