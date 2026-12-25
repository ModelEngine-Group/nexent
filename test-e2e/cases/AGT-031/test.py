# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""V5 AGT-031 independently collected scenario."""

import pytest
from d3.scenarios import scenario_agent_runtime_scenarios as scenario
from shared.cases import case_params

@pytest.mark.parametrize("case", case_params("D3", ["AGT-031"]))
@pytest.mark.asyncio
async def test_agt_031(case, tenant_a_dev):
    await scenario.execute_agent_runtime_scenario(case, tenant_a_dev)
