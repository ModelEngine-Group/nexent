# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Run fixed real-provider acceptance without storing private authentication."""

import json
import os
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest

from jiuwen_probe import copy_probe

pytestmark = [pytest.mark.case_id("JIUWEN-CONCURRENCY-D3-001"), pytest.mark.stage("D3")]


def test_deployed_first_attempt_parallel_children():
    path = os.environ.get("NEXENT_JIUWEN_CONCURRENCY_CONFIG")
    if not path or not Path(path).is_file():
        pytest.skip("Set NEXENT_JIUWEN_CONCURRENCY_CONFIG to the authorized concurrency fixture file")
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    container = config.pop("container", "nexent-config")
    runtime_container = config.pop("runtime_container", "nexent-runtime")
    sandbox = subprocess.run(
        ["docker", "exec", runtime_container, "sh", "-c",
         'printf "%s" "${NEXENT_SANDBOX_ENABLED-true}"'],
        capture_output=True, text=True, encoding="utf-8", timeout=15, check=False,
    )
    if sandbox.returncode != 0 or sandbox.stdout.strip().lower() != "true":
        pytest.skip("This deployed concurrency acceptance requires an enabled Runtime sandbox")
    target = f"/tmp/jiuwen_concurrency_{uuid4().hex}.pyz"
    try:
        copy_probe(Path(__file__).with_name("deployed_probe.py"), container, target)
        result = subprocess.run(
            ["docker", "exec", "-i", "-e", "PYTHONPATH=/opt:/opt/backend", container,
             "/opt/backend/.venv/bin/python", target],
            input=json.dumps(config), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1000,
        )
    finally:
        subprocess.run(["docker", "exec", container, "rm", "-f", target], check=True, timeout=15)
    fault = next((line.split("=", 1)[1] for line in reversed(result.stdout.splitlines())
                  if line.startswith("CONCURRENCY_PROBE_ERROR=")), None)
    if fault:
        pytest.fail("Deployed concurrency probe aborted: " + fault, pytrace=False)
    summaries = [line for line in result.stdout.splitlines() if line.startswith("CONCURRENCY_RESULT=")]
    assert summaries, "Probe did not produce its owned execution and cleanup report"
    report = json.loads(summaries[-1].split("=", 1)[1])
    Path(os.environ["RESULT_DIR"]).joinpath("deployed-result.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))
    assert result.returncode == 0 and report["status"] == "PASS", "Real concurrent child execution failed"
    assert report["cleanup"] and report["source_unchanged"]
    assert report["owned_conversations_cleaned"] == 2 and len(report["runs"]) == 6
    assert all(r["child_statuses"] == ["completed"] * 3 and r["history_matches"] for r in report["runs"])
