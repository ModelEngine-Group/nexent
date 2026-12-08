# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""V5 API-048 independently collected scenario."""

import pytest
from d3.scenarios import scenario_model_multimodal_scenarios as scenario
from shared.cases import case_params

@pytest.mark.parametrize("case", case_params("D3", ["API-048"]))
@pytest.mark.asyncio
async def test_api_048(case):
    await scenario.provider_core_isolated()
