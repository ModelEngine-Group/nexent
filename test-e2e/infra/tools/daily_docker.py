# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Docker Daily scope and Web upstream verification."""

import subprocess
import time

import yaml


def docker_exclusions(repo, records):
    path = repo / "test-e2e/infra/config/docker-daily-exclusions.yaml"
    groups = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(groups, dict) or set(groups) != {"kubernetes_only", "isolated_lab"}:
        raise ValueError("Expected kubernetes_only and isolated_lab Case lists")
    excluded = set()
    for name, ids in groups.items():
        if not isinstance(ids, list) or not all(isinstance(k, str) and k.strip() for k in ids):
            raise ValueError(f"Expected a list of Case IDs for {name}")
        for key in ids:
            if key in excluded:
                raise ValueError(f"Duplicate Docker Daily exclusion: {key}")
            excluded.add(key)
    unknown = excluded.difference(row["case_id"] for row in records)
    if unknown:
        raise ValueError(f"Unknown Docker Daily exclusions: {sorted(unknown)}")
    return excluded, groups


def docker_plan(repo, records):
    excluded, groups = docker_exclusions(repo, records)
    selected = [row for row in records if row["case_id"] not in excluded]
    if not selected:
        raise ValueError("Empty Docker Daily plan")
    return selected, {"environment": "docker", "registry_count": len(records),
                      "excluded_count": len(excluded), **groups}


def refresh_web(env):
    """Re-resolve the Gateway after Compose recreates it. Never restart containers."""
    import httpx

    for args in (["-t"], ["-s", "reload"]):
        try:
            subprocess.run(["docker", "exec", "nexent-web", "nginx", *args], env=env,
                           capture_output=True, timeout=10, check=True)
        except (OSError, subprocess.SubprocessError):
            return {"status": "FAIL", "step": "nginx " + " ".join(args)}
    url = env["NEXENT_BASE_URL"].rstrip("/") + "/api/tenant_config/deployment_version"
    status = None
    for attempt in range(1, 6):
        try:
            response = httpx.get(url, timeout=3, trust_env=False)
            status = response.status_code
            if status == 200:
                data = response.json()
                if isinstance(data, dict) and data.get("deployment_version"):
                    return {"status": "PASS", "attempts": attempt}
        except (httpx.HTTPError, ValueError):
            status = None
        if attempt < 5:
            time.sleep(1)
    return {"status": "FAIL", "step": "web-gateway", "http_status": status, "attempts": 5}
