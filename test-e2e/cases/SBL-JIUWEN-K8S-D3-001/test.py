# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import os
from pathlib import Path

import pytest
from shared.config import repo_root, test_root
from shared.ksm_kubernetes import run_owned_runtime_probe


@pytest.mark.case_id("SBL-JIUWEN-K8S-D3-001")
@pytest.mark.stage("D3")
def test_jiuwen_lazy_kubernetes_system():
    evidence = Path(os.environ.get("RESULT_DIR") or test_root() / "results/SBL-JIUWEN-K8S-D3-001")
    report = run_owned_runtime_probe(repo_root(), evidence, scenario="jiuwen-lazy")
    runs = report["core_agents"]["runtime-a"]
    empty = {"pods": [], "kernels": []}
    assert runs["cold"]["steps"] == [empty, empty]
    assert runs["cold"]["after_close"] == empty
    assert runs["cold"]["environment_borrows"] == runs["cold"]["kernel_acquisitions"] == 0
    mixed = runs["mixed"]
    assert mixed["steps"][:2] == [empty, empty]
    first, second = mixed["steps"][2:]
    assert first == second and len(first["pods"]) == len(first["kernels"]) == 1
    assert mixed["kernel_acquisitions"] == 1
    idle = {"pods": first["pods"], "kernels": []}
    assert mixed["after_close"] == idle
    assert runs["warm"]["steps"] == [idle, idle] and runs["warm"]["after_close"] == idle
    assert runs["warm"]["kernel_acquisitions"] == runs["warm"]["environment_borrows"] == 0
    assert all(run["answer"] == "SBL_JIUWEN_DONE" for run in runs.values())
    assert report["owned_namespace_removed"]
