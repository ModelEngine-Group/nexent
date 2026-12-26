# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Projection arithmetic and archive reconciliation use controlled database collaborators."""

from contextlib import nullcontext
from unittest.mock import Mock
from uuid import uuid4

import pytest
from nexent.monitor.trajectory.reader import PREVIEW_BYTES
from nexent.monitor.trajectory.store import CaptureIdentity, TrajectoryFileStore
from ops.db.trajectory.queries import ExecutionCatalog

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
    assert result["ttft_samples"] == []
    assert (
        result["input_tokens"] is None
        and result["output_tokens"] == 5
        and result["total_tokens"] is None
    )
    assert result["duration_ms"] == 1000 and result["agent_version_no"] == 0
    run["capture_state"] = "expired"
    expired = execution_values("1", run, nodes, "root")
    assert expired["status"] == "expired" and expired["ttft_samples"] is None


def test_projection_rejects_model_overflow():
    from ops.services.trajectory.projection import model_names

    with pytest.raises(ValueError):
        model_names([{"kind": "model", "model": "x" * 101}])
    with pytest.raises(ValueError):
        model_names([{"kind": "model", "model": str(i)} for i in range(1001)])


@pytest.mark.parametrize(
    ("budget_bytes", "archive_bytes", "within_budget"),
    [
        pytest.param(1024**3, 97_829_960, True, id="reported-archive"),
        pytest.param(1024**3, 1024**3 // 3, True, id="largest-accepted-archive"),
        pytest.param(1024**3, 1024**3 // 3 + 1, False, id="first-oversized-archive"),
        pytest.param(256 * 1024**2, 97_829_960, False, id="lower-configured-budget"),
    ],
)
def test_projection_applies_summary_byte_budget(
    tmp_path, mocker, budget_bytes, archive_bytes, within_budget
):
    from ops.services.trajectory.primitives import QueryError
    from ops.services.trajectory.projection import Projector

    store = TrajectoryFileStore(tmp_path / "traces", authorize=lambda _: None)
    identity = CaptureIdentity("t", "u", "1", "7")
    run_id = str(uuid4())
    with store.start(identity, run_id, str(uuid4()), core_type="jiuwen") as writer:
        writer.finish("completed")
    with store._session(identity) as directory:
        meta = directory.read_json("meta.json")
        meta["runs"][0]["confirmed_bytes"] = archive_bytes
        store._save_manifest(directory, meta)

    # Simulate a large file while exercising the real budget checks in Archive and Projector.
    mocker.patch("contracts.constants.environment.TRAJECTORY_SUMMARY_MAX_BYTES", budget_bytes)
    mocker.patch("ops.services.trajectory.archive.Archive._verify")
    model = span("model", "root", "LLM", **{"llm.token_count.total": "5"})
    mocker.patch(
        "ops.services.trajectory.projection.JSONReader.requests",
        return_value=iter(request(span("root"), model)),
    )
    repository = Mock()
    projector = Projector(store, repository)

    if within_budget:
        projector.sync(identity)
        repository.sync.assert_called_once()
        owner, result = repository.sync.call_args.args
        assert owner == identity
        assert result["trajectory_id"] == run_id
        assert result["status"] == "success"
        assert result["total_tokens"] == 5
    else:
        with pytest.raises(QueryError, match="query_budget_exceeded"):
            projector.sync(identity)
        repository.sync.assert_not_called()


def test_targeted_projection_bypasses_oversized_earlier_run(tmp_path, mocker):
    from ops.services.trajectory.primitives import QueryError
    from ops.services.trajectory.projection import Projector

    identity = CaptureIdentity("t", "u", "1", "7")
    store = TrajectoryFileStore(tmp_path, authorize=lambda _: None)
    old, target = str(uuid4()), str(uuid4())
    for run_id in (old, target):
        with store.start(identity, run_id, str(uuid4()), core_type="jiuwen") as writer:
            writer.finish("completed")
    with store._session(identity) as directory:
        meta = directory.read_json("meta.json")
        store._run(meta, old)["confirmed_bytes"] = 8193
        store._save_manifest(directory, meta)
    mocker.patch("contracts.constants.environment.TRAJECTORY_SUMMARY_MAX_BYTES", 8192)
    mocker.patch(
        "ops.services.trajectory.projection.JSONReader.requests",
        return_value=iter(request(span("root"))),
    )
    repository = Mock()
    projector = Projector(store, repository)

    with pytest.raises(QueryError, match="query_budget_exceeded"):
        projector.sync(identity)
    repository.sync.assert_not_called()
    projector.sync(identity, trajectory_id=target)
    repository.sync.assert_called_once()
    assert repository.sync.call_args.args[1]["trajectory_id"] == target


def test_targeted_projection_ignores_unknown_or_unpublished_execution(tmp_path):
    from ops.services.trajectory.projection import Projector

    identity = CaptureIdentity("t", "u", "1", None)
    store = TrajectoryFileStore(tmp_path, authorize=lambda _: None)
    repository = Mock()
    projector = Projector(store, repository)
    pending = str(uuid4())
    with store.start(identity, pending, str(uuid4()), core_type="jiuwen"):
        assert projector.sync(identity, trajectory_id=pending) == []
        assert projector.sync(identity, trajectory_id=str(uuid4())) == []
    assert repository.mock_calls == []


def test_scan_does_not_publish_metrics_from_an_unpublished_snapshot(tmp_path, mocker):
    from ops.services.trajectory.projection import Projector

    identity = CaptureIdentity("t", "u", "1", None)
    store = TrajectoryFileStore(tmp_path, authorize=lambda _: None)
    repository = Mock()
    projector = Projector(store, repository)
    run_id = str(uuid4())
    model = span("model", "root", "LLM", **{"llm.token_count.total": "5"})
    mocker.patch(
        "ops.services.trajectory.projection.JSONReader.requests",
        return_value=iter(request(span("root"), model)),
    )
    with store.start(identity, run_id, str(uuid4()), core_type="jiuwen") as writer:
        repository.expire.side_effect = lambda *_: writer.finish("completed")
        projector.sync(identity)
    repository.sync.assert_not_called()

    repository.expire.side_effect = None
    projector.sync(identity, trajectory_id=run_id)
    values = repository.sync.call_args.args[1]
    assert values["status"] == "success" and values["total_tokens"] == 5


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
    assert values["ttft_samples"] == samples


def test_current_records_never_open_files():
    from ops.services.trajectory.access import Actor
    from ops.services.trajectory.pg_collection import records

    service = Mock()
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
    ], 2
    service.execution_catalog.statistics.return_value = {
        "complete": False,
        "computed_at": None,
    }
    actor = Actor("admin", "t", "OPS")
    first = records(service, actor, {}, view="conversation", page_size=1)
    service.execution_catalog.list_records.return_value = [], 0
    second = records(
        service,
        actor,
        {},
        view="conversation",
        page=2,
        page_size=1,
    )
    assert first["total"] == 2 and first["items"][0]["conversation_id"] == "1"
    assert second["total"] == 0 and second["items"] == []
    service.archive.manifest.assert_not_called()
    service.load.assert_not_called()
    assert service.execution_catalog.list_records.call_count == 2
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
        TrajectoryStep,
    )

    audit = {"created_by", "updated_by", "create_time", "update_time", "delete_flag"}
    assert set(TrajectoryExecution.__table__.columns.keys()) - audit == {
        "trajectory_id",
        "conversation_id",
        "source_run_id",
        "legacy_tenant_id",
        "legacy_user_message_id",
        "legacy_assistant_message_id",
        "turn_no",
        "agent_id",
        "agent_version_no",
        "models",
        "status",
        "execution_status",
        "capture_status",
        "step_index_state",
        "publication_no",
        "confirmed_sha256",
        "index_version",
        "indexed_at",
        "started_at",
        "finished_at",
        "duration_ms",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "ttft_samples",
    }
    for key in ("legacy_tenant_id", "legacy_user_message_id", "legacy_assistant_message_id"):
        assert TrajectoryExecution.__table__.columns[key].nullable
    for key in ("step_index_state", "index_version", "indexed_at", "publication_no", "confirmed_sha256",
                "capture_status", "execution_status"):
        assert TrajectoryExecution.__table__.columns[key].nullable
    assert set(TrajectoryStep.__table__.columns.keys()) - audit == {
        "step_id", "tenant_id", "trajectory_id", "node_id", "trace_id", "span_id", "parent_node_id",
        "step_order", "agent_id", "agent_version_no", "node_kind", "tool_name", "skill_id", "call_id",
        "request_id", "step_status", "error_code", "dispatched", "recovered_by", "same_target",
        "parameters_changed", "result_changed", "evidence_complete", "started_at", "duration_ms",
    }
    assert list(TrajectoryStep.__table__.primary_key.columns.keys()) == ["step_id"]
    assert {index.name for index in TrajectoryStep.__table__.indexes} == {
        "idx_trajectory_step_order", "idx_trajectory_step_agent_tool", "idx_trajectory_step_tool",
    }
    assert TrajectoryExecution.__table__.columns.source_run_id.nullable
    assert len(TrajectoryExecution.__table__.primary_key.columns) == 1
    assert "ttft_sample_count" in TrajectoryStatistics.__table__.columns
    assert not any(index.unique for index in TrajectoryExecution.__table__.indexes)


@pytest.mark.parametrize("status", ["error", "unarchived", ["error", "cancelled"]])
def test_pg_queries_aggregate_nulls_match_same_execution_and_search_conversation_only(
    mocker, status,
):
    session = Mock()
    session.execute.return_value.mappings.return_value.all.return_value = [{"trajectory_id": None, "total": 15}]

    mocker.patch("ops.db.trajectory.queries._session", lambda: nullcontext(session))
    result = ExecutionCatalog().list_records(
        ["t"],
        {"id_query": " 12 ", "conversation_query": r"月报_10%\x", "agent_id": "7", "model": "m", "status": status},
        view="conversation",
        limit=20,
        offset=40,
        sort_by="duration_ms",
        sort_order="desc",
    )
    assert result == ([], 15)
    assert session.execute.call_count == 2
    assert str(session.execute.call_args_list[0].args[0]) == "SET LOCAL jit = off"
    statement, params = session.execute.call_args.args
    sql = str(statement)
    assert "CAST(b.conversation_id AS varchar) LIKE :id_query" in sql
    assert "b.conversation_title ILIKE :conversation_query" in sql
    assert "CAST(b.conversation_id AS varchar) LIKE :conversation_query" in sql
    assert params["conversation_query"] == r"%月报\_10\%\\x%"
    assert "l.status = ANY(CAST(:status AS varchar[]))" in sql and "AND EXISTS" in sql
    assert params["status"] == (status if isinstance(status, list) else [status])
    assert "b.agent_id = :agent_id AND b.models && CAST(:model AS varchar[])" in sql
    assert params["model"] == ["m"]
    assert "count(input_tokens) FILTER" in sql and "THEN sum(input_tokens)" in sql
    assert params["id_query"] == "%12%" and "trace" not in params
    assert params["limit"] == 20 and params["offset"] == 40
    assert "page AS MATERIALIZED" in sql and "LIMIT :limit OFFSET :offset" in sql
    assert "SELECT count(*) AS total FROM candidates" in sql
    assert "FROM totals LEFT JOIN page" in sql
    assert sql.index("FROM totals LEFT JOIN page") < sql.index("jsonb_agg")


@pytest.mark.parametrize("view", ["conversation", "execution"])
@pytest.mark.parametrize("sort_order", ["asc", "desc"])
@pytest.mark.parametrize("tenants", [["t"], ["t", "u"]])
def test_pg_query_orders_nulls_and_ties_before_paging(mocker, view, sort_order, tenants):
    session = Mock()
    session.execute.return_value.mappings.return_value.all.return_value = [{"trajectory_id": None, "total": 0}]
    mocker.patch("ops.db.trajectory.queries._session", lambda: nullcontext(session))

    assert ExecutionCatalog().list_records(
        tenants, {}, view=view, limit=5, offset=10, sort_by="started_at", sort_order=sort_order,
    ) == ([], 0)
    assert str(session.execute.call_args_list[0].args[0]) == "SET LOCAL jit = off"
    statement, _ = session.execute.call_args.args
    sql = str(statement)
    paging_sort = sql.split("LIMIT :limit OFFSET :offset", 1)[0]
    assert f"c.sort_value {sort_order.upper()} NULLS LAST" in paging_sort
    assert 'c.tenant_id COLLATE "C", c.user_id COLLATE "C", c.conversation_id' in paging_sort
    assert "c.trajectory_id" in paging_sort.rsplit("ORDER BY", 1)[-1]
    if view == "conversation":
        assert "ranking.sort_value" not in sql
        assert "l.started_at AS sort_value" in sql
        order = "ORDER BY b.conversation_id" if len(tenants) == 1 else "ORDER BY s.conversation_id, s.tenant_id"
        assert order in sql.split("candidates AS MATERIALIZED", 1)[0]
    else:
        assert "c.readable, c.trajectory_id" in paging_sort


def test_pg_page_rechecks_each_tenant_association_for_shared_execution(mocker):
    from ops.services.trajectory.primitives import QueryError

    run_id = "00000000-0000-0000-0000-000000000001"
    members = [
        {
            "tenant_id": tenant,
            "user_id": "owner",
            "_runs": [{"id": run_id, "status": "success"}],
        }
        for tenant in ("a", "b")
    ]
    session = Mock()
    session.execute.return_value.all.side_effect = [
        [(run_id, "b", "owner", "success"), (run_id, "a", "owner", "success")],
        [(run_id, "b", "owner", "success")],
    ]
    mocker.patch("ops.db.trajectory.queries._session", lambda: nullcontext(session))
    catalog = ExecutionCatalog()

    catalog.validate(["a", "b"], members)
    with pytest.raises(QueryError, match="snapshot_reset") as error:
        catalog.validate(["a", "b"], members)

    assert error.value.status == 409
    assert session.execute.call_args.args[1] == {"tenants": ["a", "b"], "ids": [run_id]}


def test_same_scope_statistics_survive_filters_and_row_recheck_rejects_removed_members():
    from ops.services.trajectory.access import Actor
    from ops.services.trajectory.pg_collection import records
    from ops.services.trajectory.primitives import QueryError

    service = Mock(max_candidates=100)
    service.catalog.actor_active.return_value = True
    service.catalog.tenants.return_value = ["t"]
    service.catalog.names.return_value = {}
    service.catalog.agent_names.return_value = {}
    service.catalog.builtin_agent_ids.return_value = set()
    service.execution_catalog.list_records.return_value = [], 0
    service.execution_catalog.statistics.return_value = {
        "complete": True,
        "conversation_count": 30,
    }
    first = records(
        service, Actor("a", "t", "OPS"), {"model": "unknown"}, view="conversation"
    )
    assert first["total"] == 0 and first["summary"]["conversation_count"] == 30
    member = {"tenant_id": "t", "user_id": "u", "conversation_id": "1", "_runs": []}
    service.execution_catalog.list_records.return_value = [member], 1
    service.execution_catalog.validate.side_effect = QueryError("snapshot_reset", 409)
    with pytest.raises(QueryError, match="snapshot_reset"):
        records(
            service,
            Actor("a", "t", "OPS"),
            {"model": "unknown"},
            view="conversation",
        )
    service.execution_catalog.validate.assert_called_with(["t"], [member])


def test_list_rechecks_administrator_permission_before_returning_statistics():
    from ops.services.trajectory.access import Actor
    from ops.services.trajectory.pg_collection import records
    from ops.services.trajectory.primitives import QueryError

    service = Mock(max_candidates=100)
    service.catalog.actor_active.side_effect = [True, False]
    service.catalog.tenants.return_value = ["t"]
    service.catalog.names.return_value = {}
    service.catalog.agent_names.return_value = {}
    service.catalog.builtin_agent_ids.return_value = set()
    service.execution_catalog.list_records.return_value = [], 0
    service.execution_catalog.statistics.return_value = {}
    with pytest.raises(QueryError) as caught:
        records(service, Actor("admin", "t", "OPS"), {}, view="conversation")
    assert caught.value.status == 403
