# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""V5 API-081 independently collected scenario."""

import pytest
from d3.scenarios import scenario_market_skill_mcp_a2a_scenarios as scenario
from shared.cases import case_params

@pytest.mark.parametrize("case", case_params("D3", ["API-081"]))
@pytest.mark.asyncio
async def test_api_081(case, tenant_a_dev):
    await scenario.execute_market_skill_mcp_a2a_scenario(case, tenant_a_dev)
