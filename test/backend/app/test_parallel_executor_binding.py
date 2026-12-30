# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Preserve numeric timeout semantics through configuration and AgentOS snapshots."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from agentos.protocol import ParallelExecutorBinding, ToolBinding
from tools.snapshot.compiler import _export_parallel_executor_binding
from nexent.core.agents.orchestration.builtin_tools import build_parallel_executor_tool_config
from deploy.common.bootstrap.environment_values import _parse_environment_value
from runtime.agentos.prepared.evaluation import _materialize_parallel_executor
from test.common.local_agent_tools import create_local_tool

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_environment_constant_accepts_fractional_parallel_timeout():
    environment = {
        **os.environ,
        "RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS": "0.25",
        "PYTHONPATH": str(REPO_ROOT / "backend"),
    }
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from contracts.constants.environment import "
                "RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS as value; print(value)"
            ),
        ],
        cwd=REPO_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert float(result.stdout.strip()) == 0.25


@pytest.mark.parametrize("raw", ["nan", "inf", "-inf"])
def test_environment_constant_rejects_non_finite_parallel_timeout(raw):
    environment = {
        **os.environ,
        "RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS": raw,
        "PYTHONPATH": str(REPO_ROOT / "backend"),
    }
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from contracts.constants.environment import "
                "RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS"
            ),
        ],
        cwd=REPO_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode != 0
    assert "RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS must be a positive number" in (
        result.stderr
    )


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
    exported = _export_parallel_executor_binding(config, "tenant")
    restored = ToolBinding.model_validate_json(exported.model_dump_json())
    materialized = _materialize_parallel_executor([restored], "tenant")["parallel_executor"]
    tool = create_local_tool(materialized)
    assert tool.default_timeout_seconds == float(raw)
    assert tool.inputs["timeout"]["default"] == float(raw)
    assert materialized == config


@pytest.mark.parametrize("value", [0, 0.0, -1, -0.25, True, False, "120", None,
                                  float("inf"), float("-inf"), float("nan")])
def test_parallel_timeout_rejects_invalid_values(value):
    with pytest.raises(ValidationError):
        ParallelExecutorBinding(default_timeout_seconds=value)
