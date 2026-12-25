# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify that Ops binds only its own read capabilities to the authenticated actor."""

from unittest.mock import Mock

import pytest
from contracts.system.trajectory_queries import (
    DiagnosisHistoryQuery,
    RecordsQuery,
    StepSearchQuery,
)
from ops.services.trajectory import query
from ops.services.trajectory.access import Actor


def test_ops_bound_handlers_keep_actor_and_exclude_personal_diagnoses(mocker):
    service = Mock()
    alice = Actor("alice", "alpha", "OPS")
    bob = Actor("bob", "beta", "SU")
    records = mocker.patch.object(query.collection, "records")
    facets = mocker.patch.object(query.collection, "facets")
    steps = mocker.patch.object(query.step_search, "search_steps")
    first = query.queries_for(service, alice)
    second = query.queries_for(service, bob)

    request = RecordsQuery(
        view="conversation",
        agent_id="44",
        include_replies=True,
        agent_version_no=0,
        has_comment=False,
        status=["success", "error"],
        page=2,
        page_size=11,
        sort_by="duration_ms",
        sort_order="asc",
    )
    assert first.query(request) is records.return_value
    records.assert_called_once_with(
        service,
        alice,
        request.filters,
        view="conversation",
        page=2,
        page_size=11,
        sort_by="duration_ms",
        sort_order="asc",
    )
    assert records.call_args.args[2]["has_comment"] is False
    options = RecordsQuery(facet="agents", tenant_id="alpha", search="name", cursor="token", limit=5)
    assert second.query(options) is facets.return_value
    facets.assert_called_once_with(service, bob, options.filters, "agents", search="name", cursor="token", limit=5)

    operation = StepSearchQuery(
        agent_id="44",
        tool_name="lookup",
        started_from="2026-01-01T00:00Z",
        started_to="2026-01-02T00:00Z",
        snapshot_id="snapshot",
    )
    assert first.query(operation) is steps.return_value
    steps.assert_called_once_with(service, alice, operation)
    with pytest.raises(LookupError):
        first.query(DiagnosisHistoryQuery(keyword="private"))
    service.step_index.search.assert_not_called()
