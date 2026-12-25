# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Install each Compose variant in a dedicated offline VM."""

import pytest
import yaml

from shared.asset_registry import AssetDependencyError
from shared.case_evidence import write_case_evidence
from shared.config import test_root as test_home
from shared.web_static_deployment import assert_independent_web_logs, deployment_trial

CASE_ID = "DEPLOY-WEB-STATIC-D5-001"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D5"), pytest.mark.p0, pytest.mark.deploy]


@pytest.mark.parametrize("variant", ["development", "production"])
def test_offline_fresh_deployment(variant):
    profile_file = test_home() / "config/web-static-d5.yaml"
    if not profile_file.is_file():
        raise AssetDependencyError("deployment", "web_static_lab", CASE_ID,
                                   detail="Provide the dedicated offline lab described in this Case's lab.example.yaml")
    profile = yaml.safe_load(profile_file.read_text())
    deployment_trial(variant, profile, write_case_evidence, assert_independent_web_logs)
