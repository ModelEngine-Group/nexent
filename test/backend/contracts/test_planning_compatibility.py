# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Northbound run compatibility while planning remains an optional capability."""

from contracts.agent.requests import AgentRequest
from agentos.protocol import RunInput


def test_run_defaults_to_no_planning_without_new_plan_approval_inputs():
    request = AgentRequest(query='Translate a sentence', history=[])
    assert request.enable_plan is False
    assert request.query == 'Translate a sentence'
    assert not {'plan_response', 'initial_plan', 'approved', 'plan_revision'}.intersection(AgentRequest.model_fields)
    assert 'initial_plan' not in RunInput.model_fields


def test_frontend_can_explicitly_permit_planning_or_bypass_it():
    assert AgentRequest(query='Coordinate release', enable_plan=True).enable_plan is True
    assert AgentRequest(query='Continue original task', enable_plan=False).enable_plan is False
