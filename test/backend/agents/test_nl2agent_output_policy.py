# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Output policy boundaries for the ephemeral NL2Agent creator."""

import pytest

from nexent.core.agents.contracts.config import AgentConfig

from runtime.agentos.agent_creator_config import create_nl2agent_agent_config


@pytest.mark.parametrize("strict", [False, True])
def test_target_output_policy_remains_independent(strict):
    target = AgentConfig(
        name="target", description="Target", tools=[], model_name="main_model",
        enable_protocol_repair_retry=strict,
    )
    create_nl2agent_agent_config("zh", [])

    assert target.enable_protocol_repair_retry is strict
