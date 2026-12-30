# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Keep the real UI source scoped to one managed deployment campaign."""

import hashlib
import subprocess
import sys
from pathlib import Path

CASE = "JIUWEN-REAL-UI-D4-001"
CONFIG = "NEXENT_REAL_UI_CONFIG"


def source_command(repo, home, directory, operation):
    return [sys.executable, str(repo / "test-e2e/infra/automation/real_ui/prepare.py"), operation,
            "--repo", str(repo), "--home", str(home), "--output", str(directory / "core-state/real-ui-source")]


def ui_commands(repo, env):
    if not env.get("NEXENT_CORE_CAMPAIGN"):
        return []
    directory = Path(env["NEXENT_CORE_CAMPAIGN"])
    if env["NEXENT_CORE_PHASE"] != "local":
        restore_clone(repo, directory)
    if env.get(CONFIG):
        return []
    env[CONFIG] = str(directory / "core-state/real-ui-source/files.json")
    if env["NEXENT_CORE_PHASE"] == "local":
        return [source_command(repo, env["NEXENT_TEST_HOME"], directory, "setup")]
    return []


def clone_path(directory):
    suffix = hashlib.sha256(str(directory).encode()).hexdigest()[:24]
    return f"/mnt/nexent/.nexent-e2e-core-{suffix}/nexent_real_ui"


def restore_clone(repo, directory):
    """Restore only our credential-free snapshot when management was recreated."""
    backup = directory / "core-state/real-ui-clone.json"
    if not backup.is_file():
        return
    target = clone_path(directory)
    container = "nexent-management"

    def docker(*args):
        subprocess.run(["docker", *args], timeout=90, check=True, stdout=subprocess.DEVNULL)

    docker("exec", container, "install", "-d", "-m", "700", target.rsplit("/", 1)[0])
    docker("cp", str(repo / "test-e2e/cases" / CASE / "fixture.py"), f"{container}:{target}.py")
    docker("cp", str(backup), f"{container}:{target}.json")
