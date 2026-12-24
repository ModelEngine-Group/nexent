# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Check the PostgreSQL boundary for trajectory refresh inputs and TTFT backfill."""

import json
from contextlib import nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest

from ops.db.trajectory import statistics


@pytest.fixture
def session(mocker):
    db = Mock()
    mocker.patch.object(statistics, "get_db_session", return_value=nullcontext(db))
    return db


def test_empty_refresh_inputs_do_not_open_a_transaction(mocker):
    connect = mocker.patch.object(statistics, "get_db_session")
    assert statistics.scope_inputs([]) == {}
    assert statistics.save_samples("t", []) == 0
    connect.assert_not_called()


def test_scope_inputs_keep_each_tenants_revision_and_active_members(session):
    session.execute.return_value = [
        SimpleNamespace(tenant_id="b", revision=0, members="new"),
        SimpleNamespace(tenant_id="a", revision=7, members="existing"),
    ]
    assert statistics.scope_inputs(["a", "b"]) == {"a": (7, "existing"), "b": (0, "new")}
    statement, params = session.execute.call_args.args
    sql = str(statement)
    assert params == {"tenants": ["a", "b"]}
    assert "ut.tenant_id IN" in sql and "s.scope_id=ut.tenant_id" in sql
    assert "u.delete_flag='N'" in sql and "ut.delete_flag='N'" in sql
    assert "ORDER BY u.user_id" in sql


@pytest.mark.parametrize("updated", [0, 1], ids=["concurrent-change", "saved"])
def test_backfill_marks_only_successful_conditional_writes_dirty(session, mocker, updated):
    dirty = mocker.patch.object(statistics, "dirty")
    session.execute.return_value.rowcount = updated
    run_id = UUID(int=1)
    cutoff = datetime(2026, 1, 1)
    row = {
        "trajectory_id": run_id, "conversation_id": 42, "user_id": "owner",
        "update_time": cutoff, "samples": [0.0, 7.5, 7.5],
    }
    assert statistics.save_samples("t", [row]) == updated
    statement, params = session.execute.call_args.args
    assert params["tenant"] == "t"
    assert json.loads(params["payload"]) == [
        {**row, "trajectory_id": str(run_id), "update_time": str(cutoff)}
    ]
    sql = str(statement)
    assert "e.ttft_samples IS NULL" in sql and "e.update_time=b.update_time" in sql
    assert "e.created_by=b.user_id" in sql and "ut.tenant_id=:tenant" in sql
    assert "e.delete_flag='N'" in sql and "e.status IN ('success','error','cancelled','partial')" in sql
    if updated:
        dirty.assert_called_once_with(session, "t")
    else:
        dirty.assert_not_called()


def test_backfill_rejects_nonfinite_samples_before_writing(mocker):
    connect = mocker.patch.object(statistics, "get_db_session")
    with pytest.raises(ValueError):
        statistics.save_samples("t", [{"samples": [float("nan")]}])
    connect.assert_not_called()


def test_ttft_aggregation_uses_readable_runs_and_preserves_zero_and_duplicates(session):
    cutoff = datetime(2026, 1, 1, tzinfo=UTC)
    values = {"ttft_sample_count": 3, "ttft_p50_ms": 7.5, "ttft_p90_ms": 7.5, "ttft_p99_ms": 7.5}
    session.execute.return_value.mappings.return_value.one.return_value = values
    assert statistics.ttft_statistics(["t"], cutoff) == values
    statement, params = session.execute.call_args.args
    assert params == {"tenants": ["t"], "asof": cutoff.replace(tzinfo=None)}
    sql = str(statement)
    assert "e.create_time<=:asof" in sql and "e.update_time<=:asof" in sql
    assert "e.status IN ('success','error','cancelled','partial')" in sql
    assert "unnest(runs.ttft_samples)" in sql and "DISTINCT" not in sql.upper()
    assert "sample >= 0" in sql and "sample < 'Infinity'" in sql
    assert "percentile_cont(ARRAY[0.5,0.9,0.99])" in sql
