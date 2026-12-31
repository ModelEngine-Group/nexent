# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Trajectory configuration defaults, overrides and retired variables."""

import runpy

import pytest


@pytest.mark.parametrize(
    "cursor_secret,legacy_key",
    [(None, None), ("", ""), ("cursor-key", None),
     (None, "legacy-key"), ("cursor-key", "legacy-key")],
)
def test_trajectory_configuration_ignores_removed_key_variables(
    monkeypatch, cursor_secret, legacy_key,
):
    monkeypatch.setenv("JWT_SECRET", "synthetic-jwt-key")
    for key, value in [("TRAJECTORY_CURSOR_SECRET", cursor_secret), ("TRAJECTORY_SIGNING_KEY", legacy_key)]:
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    monkeypatch.setattr("dotenv.load_dotenv", lambda **kwargs: False)
    config = runpy.run_module("contracts.constants.environment", run_name="trajectory_configuration_test")
    assert "TRAJECTORY_SIGNING_KEY" not in config
    assert "TRAJECTORY_CURSOR_SECRET" not in config
    assert config["JWT_SECRET"] == "synthetic-jwt-key"


@pytest.mark.parametrize(
    ("value", "expected"), [(None, 1024**3), ("536870912", 512 * 1024**2)]
)
def test_trajectory_summary_budget_default_and_override(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("TRAJECTORY_SUMMARY_MAX_BYTES", raising=False)
    else:
        monkeypatch.setenv("TRAJECTORY_SUMMARY_MAX_BYTES", value)
    monkeypatch.setattr("dotenv.load_dotenv", lambda **kwargs: False)

    config = runpy.run_module("contracts.constants.environment", run_name="trajectory_configuration_test")
    assert config["TRAJECTORY_SUMMARY_MAX_BYTES"] == expected


@pytest.mark.parametrize("value", ["0", "1G"])
def test_trajectory_summary_budget_rejects_invalid_values(monkeypatch, value):
    monkeypatch.setenv("TRAJECTORY_SUMMARY_MAX_BYTES", value)
    monkeypatch.setattr("dotenv.load_dotenv", lambda **kwargs: False)

    with pytest.raises(ValueError, match="TRAJECTORY_SUMMARY_MAX_BYTES must be a positive integer"):
        runpy.run_module("contracts.constants.environment", run_name="trajectory_configuration_test")


@pytest.mark.parametrize(("value", "expected"), [(None, 1000), ("50", 50), ("0", None), ("bad", None)])
def test_ttft_backfill_page_size(monkeypatch, value, expected):
    name = "TRAJECTORY_TTFT_BACKFILL_BATCH"
    monkeypatch.setattr("dotenv.load_dotenv", lambda **kwargs: False)
    if value is None:
        monkeypatch.delenv(name, raising=False)
    else:
        monkeypatch.setenv(name, value)
    if expected is None:
        with pytest.raises(ValueError, match=name):
            runpy.run_module("contracts.constants.environment", run_name="trajectory_configuration_test")
    else:
        assert runpy.run_module("contracts.constants.environment", run_name="trajectory_configuration_test")[name] == expected
