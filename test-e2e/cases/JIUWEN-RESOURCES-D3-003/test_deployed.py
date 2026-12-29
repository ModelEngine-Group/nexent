# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Fixed real-resource smoke; machine-local identities never enter repository assets."""

import asyncio
import json
import tempfile
import os
import subprocess
import uuid
from pathlib import Path

import pytest

pytestmark = [pytest.mark.case_id("JIUWEN-RESOURCES-D3-003"), pytest.mark.stage("D3")]


async def _date_tool(inputs):
    from shared.auth import sign_in
    from shared.factories.mcp import register_controlled_tool

    identity = await sign_in(inputs["mcp_identity"])
    assert identity.user_id == str(inputs["user_id"]), "MCP and fixture owners must match"
    return await register_controlled_tool(identity, "get_current_date", "JIUWEN-RESOURCES-D3-003",
                                          prefix="jiuwen_")


def test_deployed_resource_acceptance():
    here = Path(__file__).resolve().parent
    root = here.parents[2]
    local_config = os.environ.get("NEXENT_RESOURCE_ACCEPTANCE_CONFIG")
    if not local_config or not Path(local_config).is_file():
        pytest.skip("Set NEXENT_RESOURCE_ACCEPTANCE_CONFIG to the authorized resource fixture file")
    inputs = json.loads(Path(local_config).read_text(encoding="utf-8"))
    container = inputs.get("container", "nexent-config")
    target = "/tmp/nexent_resources_" + uuid.uuid4().hex[:12]
    result_dir = Path(os.environ["RESULT_DIR"]) / "private"
    result_dir.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        if inputs.get("mcp_identity"):
            inputs["mcp_tool_id"] = asyncio.run(_date_tool(inputs))
            local_config = Path(folder) / "resources.json"
            local_config.write_text(json.dumps(inputs), encoding="utf-8")
        _run_probe(here, root, container, target, result_dir, local_config)


def _run_probe(here, root, container, target, result_dir, local_config):
    files = [(here / "deployed_resources.py", ".py"),
             (root / "test-e2e/cases/JIUWEN-SKILL-FILES-D4-001/fixture.py", "_helper.py"),
             (Path(local_config), "_config.json")]
    probe_timed_out = False
    try:
        for source, suffix in files:
            subprocess.run(["docker", "cp", str(source), container + ":" + target + suffix],
                           check=True, capture_output=True, timeout=10)
        try:
            result = subprocess.run(["docker", "exec", "-e", "PYTHONPATH=/opt:/opt/backend", "-w", "/opt/backend",
                container, "/opt/backend/.venv/bin/python", target + ".py", target + "_config.json",
                target + "_helper.py", target],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1140, check=False)
        except subprocess.TimeoutExpired:
            # Docker may keep the in-container process alive after the client times out.
            probe_timed_out = True
            raise
    finally:
        # A failed setup or timed-out probe can still leave useful private evidence.
        try:
            copied = subprocess.run(["docker", "cp", container + ":" + target + "/.", str(result_dir)],
                                    check=False, capture_output=True, timeout=10)
        finally:
            if not probe_timed_out:
                subprocess.run(["docker", "exec", container, "/opt/backend/.venv/bin/python", "-c",
                    "from pathlib import Path; import shutil, sys; p=Path(sys.argv[1]); "
                    "assert p.parent == Path('/tmp') and p.name.startswith('nexent_resources_'); "
                    "shutil.rmtree(p) if p.exists() else None; "
                    "[Path(str(p)+s).unlink(missing_ok=True) for s in sys.argv[2:]]",
                    target, *(suffix for _, suffix in files)],
                    check=True, capture_output=True, timeout=10)
    safe = [line for line in result.stdout.splitlines() if line.startswith(("RESOURCE_SCENARIO=", "RESOURCE_RESULT="))]
    print("\n".join(safe))
    assert result.returncode == 0, "Real resource acceptance failed; see sanitized scenarios and private local evidence"
    assert copied.returncode == 0, "Private resource acceptance evidence could not be retained"
    report = json.loads(next(line.split("=", 1)[1] for line in safe if line.startswith("RESOURCE_RESULT=")))
    assert report["status"] == "PASS" and report["cleanup"] and report["source_unchanged"]
    assert set(report["scenarios"]) == {"external_mcp", "knowledge", "skills", "delegation"}
    assert all(row["completed"] and row["no_replay"] for row in report["scenarios"].values())
