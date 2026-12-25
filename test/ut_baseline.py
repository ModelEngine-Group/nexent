# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Resolve a coverage report published after the PR test plan was created."""

import argparse
import json
import subprocess
import time
from pathlib import Path


def _baseline_runs(base: str) -> list[dict]:
    output = subprocess.check_output([
        "gh", "run", "list", "--workflow", "auto-unit-test.yml", "--commit", base,
        "--json", "databaseId,event,headSha,status,conclusion", "--limit", "10",
    ], timeout=30)
    return json.loads(output)


def fetch_late_baseline(base: str, destination: Path, wait_seconds: int = 300) -> None:
    deadline = time.monotonic() + wait_seconds
    while True:
        runs = [
            run for run in _baseline_runs(base)
            if run["headSha"] == base and run["event"] in {"push", "workflow_dispatch"}
        ]
        for run in runs:
            if run["status"] != "completed" or run["conclusion"] != "success":
                continue
            result = subprocess.run([
                "gh", "run", "download", str(run["databaseId"]),
                "--name", "ut-shard-coverage", "--dir", str(destination),
            ], timeout=60, check=False)
            if result.returncode == 0 and (destination / "coverage.xml").is_file():
                print(f"Using coverage from baseline run {run['databaseId']} for {base}.")
                return

        if not any(run["status"] != "completed" for run in runs):
            print(f"No published baseline artifact for {base}. Checking Codecov.")
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"Baseline for {base} still pending after {wait_seconds}s.")
        print(f"Waiting for baseline {base} to finish.", flush=True)
        time.sleep(min(15, remaining))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    fetch_late_baseline(args.base, args.destination)
