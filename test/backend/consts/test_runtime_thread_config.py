# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import os
from pathlib import Path
import subprocess
import sys

import pytest

from contracts.constants.environment import MAX_KNOWLEDGE_BASES_PER_TENANT, MAX_KNOWLEDGE_BASES_PER_USER, MAX_KNOWLEDGE_FILE_SIZE_MB, MAX_PRIVILEGED_KNOWLEDGE_BASES_PER_USER, RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS, RUNTIME_AGENT_THREAD_MAX_WORKERS, RUNTIME_MCP_TOOL_TIMEOUT_SECONDS


def test_knowledge_resource_defaults_match_managed_catalog():
    """Knowledge resource limits expose the managed production defaults."""
    from contracts.system.settings_catalog import DEFAULT_CATALOG

    assert MAX_KNOWLEDGE_BASES_PER_TENANT == 10_000
    assert MAX_KNOWLEDGE_BASES_PER_USER == 10
    assert MAX_PRIVILEGED_KNOWLEDGE_BASES_PER_USER == 1_000
    assert MAX_KNOWLEDGE_FILE_SIZE_MB == 100

    assert DEFAULT_CATALOG.defaults["MAX_KNOWLEDGE_BASES_PER_TENANT"] == 10_000
    assert DEFAULT_CATALOG.defaults["MAX_KNOWLEDGE_BASES_PER_USER"] == 10
    assert DEFAULT_CATALOG.defaults["MAX_PRIVILEGED_KNOWLEDGE_BASES_PER_USER"] == 1_000
    assert DEFAULT_CATALOG.defaults["MAX_KNOWLEDGE_FILE_SIZE_MB"] == 100


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("MAX_KNOWLEDGE_BASES_PER_TENANT", "17"),
        ("MAX_KNOWLEDGE_BASES_PER_USER", "3"),
        ("MAX_PRIVILEGED_KNOWLEDGE_BASES_PER_USER", "19"),
        ("MAX_KNOWLEDGE_FILE_SIZE_MB", "64"),
    ],
)
def test_knowledge_resource_env_overrides_defaults(variable, value):
    """Knowledge resource limits can be overridden through deployment variables."""
    environment = os.environ.copy()
    environment[variable] = value
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            f"import backend.contracts.constants.environment as c; print(c.{variable})",
        ],
        cwd=Path(__file__).resolve().parents[3],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert float(result.stdout.strip()) == float(value)


def test_ut_be_tlm_034_platform_defaults_match_deployment_example():
    """UT-BE-TLM-034 keeps runtime defaults aligned with the tracked example."""
    from contracts.system.settings_catalog import DEFAULT_CATALOG

    assert RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS == 50
    assert RUNTIME_AGENT_THREAD_MAX_WORKERS == 200
    assert RUNTIME_MCP_TOOL_TIMEOUT_SECONDS == 60
    assert DEFAULT_CATALOG.defaults["RUNTIME_MCP_TOOL_TIMEOUT_SECONDS"] == 60

    from runtime.execution.threads import runtime_thread_manager
    lanes = {lane.name: lane for lane in runtime_thread_manager.snapshot().lanes}
    from management.thread_management import config_thread_manager
    config_lanes = {lane.name: lane for lane in config_thread_manager.snapshot().lanes}
    assert config_lanes["memory-read"].max_workers == 16
    assert lanes["memory-write"].max_workers == 8
    assert config_lanes["memory-read"].max_queue_size == lanes["memory-write"].max_queue_size == 0

    example_path = Path(__file__).resolve().parents[3] / "deploy" / "env" / ".env.example"
    example = example_path.read_text(encoding="utf-8")
    assert "RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS=50" in example
    assert "RUNTIME_AGENT_THREAD_MAX_WORKERS=200" in example


def test_dreaming_lanes_cover_catalog_concurrency_maximum():
    """Dreaming lanes must accept every concurrency value the catalog allows."""
    from contracts.system.settings_catalog import DEFAULT_CATALOG
    from management.thread_management import config_thread_manager

    maximum = int(
        DEFAULT_CATALOG.definition("DREAMING_SCHEDULER_MAX_CONCURRENCY").maximum
    )
    lanes = {lane.name: lane for lane in config_thread_manager.snapshot().lanes}

    assert lanes["dreaming"].max_workers >= maximum
    assert lanes["dreaming"].max_queue_size == 0
    assert lanes["dreaming-model-io"].max_workers == 3
    assert lanes["dreaming-model-io"].capacity >= 3 * maximum


@pytest.mark.parametrize(
    ("value", "expected"),
    [("startup", "startup"), ("fixed_replicas", "fixed_replicas"), ("maintenance", "fixed_replicas")],
)
def test_recovery_mode_accepts_existing_deployment_configuration(value, expected):
    result = subprocess.run(
        [sys.executable, "-c", "from backend.contracts.constants.environment import NEXENT_RECOVERY_MODE; print(NEXENT_RECOVERY_MODE)"],
        cwd=Path(__file__).resolve().parents[3],
        env={**os.environ, "NEXENT_RECOVERY_MODE": value},
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == expected


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS", "7"),
        ("RUNTIME_AGENT_THREAD_MAX_WORKERS", "11"),
        ("RUNTIME_MCP_TOOL_TIMEOUT_SECONDS", "13"),
    ],
)
def test_ut_be_tlm_034_positive_runtime_config_overrides_default(variable, value):
    """UT-BE-TLM-034 accepts explicit positive platform configuration."""
    environment = os.environ.copy()
    environment[variable] = value
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            f"import backend.contracts.constants.environment as c; print(c.{variable})",
        ],
        cwd=Path(__file__).resolve().parents[3],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert float(result.stdout.strip()) == float(value)


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("RUNTIME_AGENT_ID_MAX_CONCURRENT_RUNS", "0"),
        ("RUNTIME_AGENT_THREAD_MAX_WORKERS", "-1"),
        ("RUNTIME_MCP_TOOL_TIMEOUT_SECONDS", "0"),
    ],
)
def test_ut_be_tlm_034_invalid_runtime_capacity_fails_import(variable, value):
    """UT-BE-TLM-034 rejects non-positive platform capacity and timeout values."""
    environment = os.environ.copy()
    environment[variable] = value
    result = subprocess.run(
        [sys.executable, "-c", "import backend.contracts.constants.environment"],
        cwd=Path(__file__).resolve().parents[3],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert variable in result.stderr
