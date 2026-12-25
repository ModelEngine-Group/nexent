# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify the offline Helm release, including two live Web replicas."""

import pytest
import yaml

from shared import web_static_deployment as lab
from shared.case_evidence import write_case_evidence
from shared.config import test_root

CASE_ID = "DEPLOY-WEB-K8S-D5-001"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D5"), pytest.mark.p0, pytest.mark.deploy]


def test_offline_helm_deployment(monkeypatch):
    monkeypatch.setattr(lab, "CASE", CASE_ID)
    path = test_root() / "config/web-static-d5.yaml"
    if not path.is_file():
        raise lab.missing("Provide a dedicated offline Kubernetes lab in web-static-d5.yaml")
    lab.deployment_trial("helm", yaml.safe_load(path.read_text()), write_case_evidence, lab.assert_independent_web_logs)
