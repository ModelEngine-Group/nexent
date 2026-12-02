# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Projection arithmetic and archive reconciliation use controlled database collaborators."""

from unittest.mock import Mock
from uuid import uuid4

import pytest

from infrastructure.trace.trajectory_reader import PREVIEW_BYTES
from infrastructure.trace.trajectory_store import CaptureIdentity, TrajectoryFileStore
from test.backend.services.trajectory.test_nodes import request, span


def test_projection_keeps_zero_and_unknown_categories_separate():
    from ops.services.trajectory.projection import execution_values

    run = {
        "trajectory_id": "00000000-0000-0000-0000-000000000001",
        "turn_no": 2,
        "root_agent_id": "7",
        "root_agent_version_no": 0,
        "capture_state": "ready",
        "business_status": "completed",
        "started_at": "2026-11-13T00:00:00Z",
        "finished_at": "2026-11-13T00:00:01Z",
        "publication_no": 2,
    }
    nodes = [
        {"id": "root", "kind": "agent", "duration_ms": 1000},
        {
            "id": "a",
            "kind": "model",
            "model": "m",
            "usage": {"input": 0, "output": 2, "total": 2},
        },
        {
            "id": "b",
            "kind": "model",
            "model": "m",
            "usage": {"input": None, "output": 3, "total": None},
        },
    ]
    result = execution_values("1", run, nodes, "root")
    assert result["models"] == ["m"]
    assert (
        result["input_tokens"] is None
        and result["output_tokens"] == 5
        and result["total_tokens"] is None
    )
    assert result["duration_ms"] == 1000 and result["agent_version_no"] == 0
    run["capture_state"] = "expired"
    assert execution_values("1", run, nodes, "root")["status"] == "expired"


def test_projection_rejects_model_overflow():
    from ops.services.trajectory.projection import model_names

    with pytest.raises(ValueError):
        model_names([{"kind": "model", "model": "x" * 101}])
    with pytest.raises(ValueError):
        model_names([{"kind": "model", "model": str(i)} for i in range(1001)])


@pytest.mark.parametrize(
    ("capture_gap", "expected_status"), [(False, "success"), (True, "partial")]
)
def test_projection_retains_metrics_for_large_jiuwen_archive(
    tmp_path, capture_gap, expected_status
):
    from ops.services.trajectory.projection import Projector

    store = TrajectoryFileStore(tmp_path / "traces", authorize=lambda _: None)
    identity = CaptureIdentity("t", "u", "1", "7")
    run_id = str(uuid4())
    ownership = {
        "tenant.id": identity.tenant_id,
        "nexent.owner_user_id": identity.owner_user_id,
        "conversation.id": identity.conversation_id,
        "session.id": identity.conversation_id,
        "nexent.trace_id": identity.conversation_id,
        "nexent.trajectory_id": run_id,
    }
    root_id = f"{1:016x}"
    root = span(root_id, **ownership)
    root["attributes"].extend(
        [
            {"key": "nexent.trajectory.root", "value": {"boolValue": True}},
            {"key": "agent.version_no", "value": {"intValue": "4"}},
        ]
    )
    # Two full previews per model span exceeded the default aggregate retained budget.
    model_count = 260
    model_attributes = {
        **ownership,
        "llm.model_name": "fixture-model",
        "llm.token_count.prompt": "3",
        "llm.token_count.completion": "2",
        "llm.token_count.total": "5",
        "input.value": "i" * PREVIEW_BYTES,
        "output.value": "o" * PREVIEW_BYTES,
    }
    requests = request(root)
    for index in range(model_count):
        model = span(
            f"{index + 2:016x}",
            root_id,
            "LLM",
            **model_attributes,
            **{"llm.ttft_ms": "0" if index == 0 else "5"},
        )
        requests.extend(request(model))
    with store.start(identity, run_id, str(uuid4()), core_type="jiuwen") as writer:
        writer.append(requests, batch_id=str(uuid4()), expected_offset=0)
        if capture_gap:
            writer.mark_incomplete("capture_gap")
        writer.finish("completed")

    repository = Mock()
    samples = Projector(store, repository).sync(identity)

    repository.expire.assert_called_once_with(identity, [])
    repository.sync.assert_called_once()
    owner, values = repository.sync.call_args.args
    assert owner == identity and values["trajectory_id"] == run_id
    assert values["status"] == expected_status
    assert values["agent_version_no"] == 4 and values["duration_ms"] == 20
    assert values["models"] == ["fixture-model"]
    assert (values["input_tokens"], values["output_tokens"], values["total_tokens"]) == (
        3 * model_count,
        2 * model_count,
        5 * model_count,
    )
    assert samples == [0] + [5] * (model_count - 1)


def test_records_never_open_files_and_freeze_pages():
    from ops.services.trajectory.access import Actor
    from ops.services.trajectory.cache import ByteCache
    from ops.services.trajectory.pg_collection import records
    from ops.services.trajectory.primitives import ReferenceStore

    service = Mock()
    service.references = ReferenceStore()
    service.queries = ByteCache(1024 * 1024)
    service.max_candidates = 1000
    service.catalog.names.return_value = {}
    service.catalog.agent_names.return_value = {}
    service.catalog.builtin_agent_ids.return_value = set()
    service.catalog.tenants.return_value = ["t"]
    service.catalog.actor_active.return_value = True
    service.execution_catalog.list_records.return_value = [
        {
            "conversation_id": "1",
            "tenant_id": "t",
            "user_id": "u",
            "_runs": [],
            "started_at": None,
        },
        {
            "conversation_id": "2",
            "tenant_id": "t",
            "user_id": "u",
            "_runs": [],
            "started_at": None,
        },
    ]
    service.execution_catalog.statistics.return_value = {
        "complete": False,
        "computed_at": None,
    }
    actor = Actor("admin", "t", "OPS")
    first = records(service, actor, {}, view="conversation", page_size=1)
    service.execution_catalog.list_records.return_value = []
    second = records(
        service,
        actor,
        {},
        view="conversation",
        query_id=first["query_id"],
        page=2,
        page_size=1,
    )
    assert (
        first["total"] == second["total"] == 2
        and second["items"][0]["conversation_id"] == "2"
    )
    service.archive.manifest.assert_not_called()
    service.load.assert_not_called()
    service.execution_catalog.list_records.assert_called_once()
    service.execution_catalog.statistics.assert_called_with(["t"], global_scope=False)


@pytest.mark.parametrize("values", [[], [0], [0, 10, 20], list(range(1000))])
def test_disk_quantiles_match_exact_interpolation_and_release_files(values):
    from ops.services.trajectory.primitives import percentiles
    from ops.services.trajectory.quantiles import DiskQuantiles

    with DiskQuantiles(chunk_size=3) as calculator:
        folder = calculator.root
        for value in reversed(values):
            calculator.add(value)
        assert calculator.result() == percentiles(values)
    assert not folder.exists()


def test_disk_quantiles_cancel_removes_owned_files():
    from ops.services.trajectory.quantiles import DiskQuantiles

    def cancelled():
        raise InterruptedError("controlled")

    with (
        pytest.raises(InterruptedError),
        DiskQuantiles(cancelled, chunk_size=2) as calculator,
    ):
        folder = calculator.root
        calculator.add(1)
        calculator.add(2)
    assert not folder.exists()


def test_projection_schema_only_has_approved_business_fields():
    from infrastructure.rdb.trajectory.models import (
        TrajectoryExecution,
        TrajectoryStatistics,
    )

    audit = {"created_by", "updated_by", "create_time", "update_time", "delete_flag"}
    assert set(TrajectoryExecution.__table__.columns.keys()) - audit == {
        "trajectory_id",
        "conversation_id",
        "turn_no",
        "agent_id",
        "agent_version_no",
        "models",
        "status",
        "started_at",
        "finished_at",
        "duration_ms",
        "input_tokens",
        "output_tokens",
        "total_tokens",
    }
    assert len(TrajectoryExecution.__table__.primary_key.columns) == 1
    assert "ttft_sample_count" in TrajectoryStatistics.__table__.columns
    assert not any(index.unique for index in TrajectoryExecution.__table__.indexes)


@pytest.mark.parametrize("status", ["error", "unarchived"])
def test_pg_queries_aggregate_nulls_match_same_execution_and_search_conversation_only(
    mocker, status,
):
    from contextlib import contextmanager

    from ops.db.trajectory.queries import ExecutionCatalog

    session = Mock()
    session.execute.return_value.mappings.return_value.all.return_value = []

    @contextmanager
    def scoped():
        yield session

    mocker.patch("ops.db.trajectory.queries._session", scoped)
    result = ExecutionCatalog().list_records(
        ["t"],
        {"id_query": " 12 ", "agent_id": "7", "model": "m", "status": status},
        view="conversation",
        limit=20,
        sort_by="duration_ms",
        sort_order="desc",
    )
    assert result == []
    statement, params = session.execute.call_args.args
    sql = str(statement)
    assert "CAST(b.conversation_id AS varchar) LIKE :id_query" in sql
    assert "l.status = :status" in sql and "g.matches" in sql
    assert params["status"] == status
    assert "b.agent_id = :agent_id AND b.models @> ARRAY[:model]::varchar(100)[]" in sql
    assert "count(input_tokens) FILTER" in sql and "THEN sum(input_tokens)" in sql
    assert params["id_query"] == "%12%" and "trace" not in params


def test_same_scope_statistics_survive_filters_and_reset_rejects_removed_members(
    mocker,
):
    from ops.services.trajectory.access import Actor
    from ops.services.trajectory.cache import ByteCache
    from ops.services.trajectory.pg_collection import records
    from ops.services.trajectory.primitives import QueryError, ReferenceStore

    service = Mock(max_candidates=100)
    service.references = ReferenceStore()
    service.queries = ByteCache()
    service.catalog.actor_active.return_value = True
    service.catalog.tenants.return_value = ["t"]
    service.catalog.names.return_value = {}
    service.catalog.agent_names.return_value = {}
    service.catalog.builtin_agent_ids.return_value = set()
    service.execution_catalog.list_records.return_value = []
    service.execution_catalog.statistics.return_value = {
        "complete": True,
        "conversation_count": 30,
    }
    first = records(
        service, Actor("a", "t", "OPS"), {"model": "unknown"}, view="conversation"
    )
    assert first["total"] == 0 and first["summary"]["conversation_count"] == 30
    service.execution_catalog.validate.side_effect = QueryError("snapshot_reset", 409)
    with pytest.raises(QueryError, match="snapshot_reset"):
        records(
            service,
            Actor("a", "t", "OPS"),
            {"model": "unknown"},
            view="conversation",
            query_id=first["query_id"],
        )


def test_list_rechecks_administrator_permission_before_returning_statistics():
    from ops.services.trajectory.access import Actor
    from ops.services.trajectory.cache import ByteCache
    from ops.services.trajectory.pg_collection import records
    from ops.services.trajectory.primitives import QueryError, ReferenceStore

    service = Mock(max_candidates=100)
    service.references = ReferenceStore()
    service.queries = ByteCache()
    service.catalog.actor_active.side_effect = [True, False]
    service.catalog.tenants.return_value = ["t"]
    service.catalog.names.return_value = {}
    service.catalog.agent_names.return_value = {}
    service.catalog.builtin_agent_ids.return_value = set()
    service.execution_catalog.list_records.return_value = []
    service.execution_catalog.statistics.return_value = {}
    with pytest.raises(QueryError) as caught:
        records(service, Actor("admin", "t", "OPS"), {}, view="conversation")
    assert caught.value.status == 403
