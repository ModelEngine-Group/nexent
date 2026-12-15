# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import pytest

from model_controls.nl2agent_manual_resources import run_manual_resource_case

pytestmark = [pytest.mark.case_id("NL2A-SKILL-CREATE-D3-001"), pytest.mark.stage("D3")]


@pytest.mark.asyncio
async def test_created_skill_resumes_generation(monkeypatch):
    await run_manual_resource_case("create", monkeypatch)
