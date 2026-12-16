# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest import mock

import pytest

from infrastructure import agent_run_budget as run_budget
from management.services.model.run.budget import _resolve_context_budget
from nexent.core.models.capacity_budget import (
    CapacityReservePolicy,
    ContextBudgetSnapshot,
    NoSafeInputCapacity,
    UncertaintyReserveBasisUnknown,
)
from nexent.core.models.capacity_resolver import ModelCapacitySnapshot


def _model_capacity_snapshot(**overrides):
    data = {
        'provider': 'openai',
        'model_name': 'gpt-4o',
        'context_window_tokens': 128000,
        'max_input_tokens': 128000,
        'max_output_tokens': 16384,
        'default_output_reserve_tokens': 4096,
        'requested_output_tokens': 4096,
        'provider_input_limit_tokens': 123904,
        'tokenizer_family': 'o200k_base',
        'counting_mode': 'exact',
        'fingerprint': 'w1-fingerprint',
    }
    data.update(overrides)
    return ModelCapacitySnapshot(**data)



@pytest.mark.case_id('UT-BE-AUTO-9411BBC4D2CE908C')
@pytest.mark.stage('D1')
def test_resolve_context_budget_uses_combined_window():
    def resolve(capacity, agent_limit=None, request_limit=None):
        return _resolve_context_budget(
            capacity_snapshot=capacity,
            tenant_id='tenant-1',
            agent_requested_output_tokens=agent_limit,
            request_requested_output_tokens=request_limit,
        )

    policy = CapacityReservePolicy()
    with mock.patch.object(run_budget, 'read_tenant_capacity_reserve_policy', return_value=policy) as read_policy:
        assert resolve(None) is None
        read_policy.assert_not_called()

        capacity = _model_capacity_snapshot()
        snapshot = resolve(capacity)
        read_policy.assert_called_once_with('tenant-1')
        assert isinstance(snapshot, ContextBudgetSnapshot)
        assert snapshot.effective_input_limit_tokens == capacity.context_window_tokens
        assert 0 < snapshot.compaction_target_tokens < snapshot.compaction_trigger_threshold_tokens < 128000
        assert snapshot.requested_output_tokens is None
        assert snapshot.output_reserve_source == 'model_default'
        assert resolve(capacity, 8192, 16384) == snapshot

        with pytest.raises(NoSafeInputCapacity):
            resolve(_model_capacity_snapshot(context_window_tokens=None))

        with mock.patch.object(
            run_budget.ContextBudgetCalculator, 'calculate_context_budget',
            side_effect=UncertaintyReserveBasisUnknown('missing context'),
        ), pytest.raises(UncertaintyReserveBasisUnknown, match='missing context'):
            resolve(capacity)
