# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Contract of the actor-bound, three-layer trajectory reader."""

from unittest.mock import Mock

import pytest
from contracts.system.trajectory_queries import (
    DiagnosisHistoryQuery,
    RecordsQuery,
    StepSearchQuery,
    TrajectoryQueries,
)
from pydantic import ValidationError


def step_request():
    return StepSearchQuery(
        agent_id="42",
        agent_version_no=0,
        tool_name="lookup",
        started_from="2026-01-02T08:00:00+08:00",
        started_to="2026-01-03T08:00:00+08:00",
    )


def test_dispatch_uses_one_bound_reader_and_preserves_each_page():
    records, steps, diagnoses = Mock(), Mock(), Mock()
    reader = TrajectoryQueries(records=records, steps=steps, diagnoses=diagnoses)
    for request, handler in (
        (RecordsQuery(view="conversation"), records),
        (RecordsQuery(facet="users", cursor="next"), records),
        (step_request(), steps),
        (DiagnosisHistoryQuery(result="findings", offset=50), diagnoses),
    ):
        assert reader.query(request) is handler.return_value
        handler.assert_called_once_with(request)
        handler.reset_mock()
    assert not any(h.called for h in (records, steps, diagnoses))


def test_unavailable_reader_unknown_request_and_handler_error_never_change_layers():
    records = Mock(side_effect=PermissionError("denied"))
    ops = TrajectoryQueries(records=records)
    with pytest.raises(LookupError):
        ops.query(DiagnosisHistoryQuery())
    with pytest.raises(LookupError):
        ops.query(step_request())
    with pytest.raises(LookupError):
        TrajectoryQueries(diagnoses=Mock()).query(RecordsQuery())
    with pytest.raises(TypeError):
        ops.query({"layer": "records"})
    records.assert_not_called()
    with pytest.raises(PermissionError, match="denied"):
        ops.query(RecordsQuery())
    records.assert_called_once()


@pytest.mark.parametrize(
    "values",
    [
        {"offset": -1},
        {"limit": 0},
        {"limit": 51},
        {"keyword": "x" * 201},
        {"agent": "x" * 101},
        {"source": "file"},
        {"result": "success"},
        {"since": "2026-01-01T00:00:00"},
        {"user_id": "another"},
        {"tenant_id": "other"},
        {"cursor": "step-page"},
    ],
)
def test_diagnosis_query_rejects_invalid_fields_and_identity_overrides(values):
    with pytest.raises(ValidationError):
        DiagnosisHistoryQuery(**values)


def test_history_keeps_aware_dates_and_trims_only_keyword_and_agent():
    request = DiagnosisHistoryQuery(
        since="2026-01-03T00:00:00+08:00",
        until="2026-01-02T00:00:00Z",
        keyword="  cost estimate  ",
        agent="  team  ",
        source="reply",
        result="running",
        limit=50,
    )
    assert request.agent == "team" and request.keyword == "cost estimate"
    assert request.since > request.until and request.offset == 0
    with pytest.raises(ValidationError):
        DiagnosisHistoryQuery(source=" reply ")
