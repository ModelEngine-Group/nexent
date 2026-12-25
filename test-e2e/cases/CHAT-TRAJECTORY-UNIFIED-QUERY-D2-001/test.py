# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise all three typed queries through the original authenticated HTTP routes."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

# isort: split
from contracts.constants import environment
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from contracts.system.trajectory_queries import (
    DiagnosisHistoryQuery,
    RecordsQuery,
    StepSearchQuery,
)
from infrastructure.trajectory_index.gateway import gateway_queries
from management.api.evolution import attribution, tasks
from management.db.evaluation import runs
from management.db.evolution import diagnosis
from nexent.core.concurrency import LanePolicy, ThreadManager
from ops.api.trajectory import routes
from ops.services.trajectory import step_search
from ops.services.trajectory.inspection import TrajectoryService
from ops.services.trajectory.primitives import ReferenceStore

pytestmark = [pytest.mark.case_id("CHAT-TRAJECTORY-UNIFIED-QUERY-D2-001"), pytest.mark.stage("D2")]
START = datetime(2026, 12, 1, tzinfo=UTC)
END = START + timedelta(days=1)
STEPS = {
    "agent_id": "42",
    "agent_version_no": 0,
    "tool_name": "lookup",
    "behavior": "failed",
    "started_from": START,
    "started_to": END,
    "page_size": 1,
}


def _history_row(number):
    source = {"agent_evaluation_id": number, "agent_evaluation_case_id": number}
    finding = {"phenomenon": f"结果异常 {number}", "cause": {5: "revoked-only", 2: "other"}.get(number, "Timeout")}
    item = {"findings": [finding], "missing": []}
    return {
        "history_id": number,
        "snapshot": {"request": {"sources": [source]}, "report": {"items": [item]}},
    }


def _evaluation(number, tenant):
    assert tenant == "alpha"
    if number == 5:
        raise AppException(ErrorCode.COMMON_RESOURCE_NOT_FOUND)
    return {"agent_name": "Other" if number == 3 else "Delivery"}


@pytest.fixture
def api(monkeypatch):
    app = FastAPI()
    app.include_router(routes.router, prefix="/api")
    app.include_router(attribution.router, prefix="/api")
    monkeypatch.setattr(environment, "TRAJECTORY_STEP_SEARCH_ENABLED", True)
    monkeypatch.setattr(
        routes,
        "get_current_user_context",
        lambda auth: (auth, "alpha", ("OPS" if auth == "operator" else "USER",)),
    )
    monkeypatch.setattr(tasks, "get_current_user_info", lambda auth, request: (auth, "alpha", "en"))
    catalog, executions, index = Mock(), Mock(), Mock()
    catalog.actor_active.return_value = True
    catalog.tenants.return_value = ["alpha"]
    catalog.names.return_value = {"alpha": "Alpha"}
    catalog.agent_names.return_value = {("alpha", "42"): "Delivery"}
    catalog.agent_deleted.return_value = catalog.builtin_agent_ids.return_value = set()
    executions.statistics.return_value = {"execution_count": 7}
    service = TrajectoryService(None, catalog, ReferenceStore(), execution_catalog=executions, step_index=index)
    monkeypatch.setattr(routes, "get_service", lambda: service)
    monkeypatch.setattr(step_search, "database_time", lambda: END)
    monkeypatch.setattr(step_search, "check_sources", Mock())
    step_pages = Mock()
    monkeypatch.setattr(step_search, "search_page", step_pages)

    def read_history(user, tenant, offset, limit, since, until, source, result):
        assert tenant == "alpha" and user in {"operator", "member"}
        ids = [5, 4, 3, 2, 1] if user == "member" else [6]
        return len(ids), [_history_row(number) for number in ids[offset : offset + limit]]

    history = Mock(side_effect=read_history)
    monkeypatch.setattr(diagnosis, "history", history)
    monkeypatch.setattr(runs, "get_agent_evaluation", _evaluation)
    monkeypatch.setattr(runs, "get_agent_evaluation_case", lambda number, tenant: {"agent_evaluation_id": number})
    writes = Mock(side_effect=AssertionError("Query submitted analysis or saved a diagnosis"))
    monkeypatch.setattr(diagnosis, "save", writes)
    monkeypatch.setattr(attribution.diagnosis_jobs, "submit", writes)
    monkeypatch.setattr(attribution, "analyze", writes)
    manager = ThreadManager("unified-query-http", {"trajectory-read": LanePolicy("trajectory-read", 1, 1)})
    manager.start()
    app.state.thread_manager = manager
    try:
        with TestClient(app, headers={"Authorization": "operator"}) as client:
            yield SimpleNamespace(
                client=client,
                queries=gateway_queries(client),
                executions=executions,
                index=index,
                step_pages=step_pages,
                history=history,
            )
    finally:
        asyncio.run(manager.shutdown(timeout=5))
        assert manager.snapshot().active_count == 0
        writes.assert_not_called()


def test_query_preserves_record_facets_and_step_snapshot(api):
    query = api.queries.query
    records = api.executions
    records.list_records.return_value = ([{"tenant_id": "alpha", "root_agent_id": "42", "_private": True}], 7)
    models = ["a,b", "c+d"]
    statuses = ["error", "success"]
    request = RecordsQuery(
        model=models,
        status=statuses,
        view="conversation",
        page=3,
        page_size=2,
        sort_by="total_tokens",
        sort_order="asc",
    )
    page = query(request)
    assert (page["page"], page["page_size"], page["total"]) == (3, 2, 7)
    assert page["items"][0]["root_agent_name"] == "Delivery" and "_private" not in page["items"][0]
    records.list_records.assert_called_once_with(
        ["alpha"], request.filters, view="conversation", limit=2, offset=4, sort_by="total_tokens", sort_order="asc"
    )
    assert request.filters["model"] == models and request.filters["status"] == statuses

    options = [{"tenant_id": "alpha", "id": value, "name": value} for value in ("model-a", "model-b")]
    records.facets.side_effect = [options, options[1:]]
    facet = RecordsQuery(facet="models", limit=1, search="Model")
    first = query(facet)
    assert first["items"] == options[:1] and first["next_cursor"]
    last = query(facet.model_copy(update={"cursor": first["next_cursor"]}))
    assert last == {"items": options[1:], "next_cursor": None}
    records.facets.assert_called_with(["alpha"], facet.filters, "models", "model", ["alpha", "model-a"], 1)
    assert api.index.mock_calls == []

    ids = [str(uuid4()), str(uuid4())]
    api.index.generation.return_value = "one"
    api.index.search.return_value = ids
    api.step_pages.side_effect = [
        {
            "items": [{"trajectory_id": key}],
            "revision": ids,
            "execution_count": 2,
            "step_count": 3,
            "dispatch_count": 3,
            "reply_count": 1,
            "unlinked_execution_count": 0,
            "coverage": "complete",
        }
        for key in ids
    ]
    first = query(StepSearchQuery(**STEPS))
    assert first["next_cursor"] and first["snapshot_id"]
    second = query(StepSearchQuery(**STEPS, cursor=first["next_cursor"]))
    assert second["next_cursor"] is None and first["snapshot_id"] == second["snapshot_id"]
    assert [row["trajectory_id"] for row in first["items"] + second["items"]] == ids
    for page in (first, second):
        assert (page["execution_count"], page["step_count"], page["reply_count"]) == (2, 3, 1)
        assert "revision" not in page
    for offset, call in enumerate(api.step_pages.call_args_list):
        tenant, filters, cutoff, actual_offset, _ = call.args
        assert tenant == "alpha" and actual_offset == offset and cutoff == api.step_pages.call_args.args[2]
        assert all(getattr(filters, key) == value for key, value in STEPS.items())
        assert call.kwargs["candidates"].ids == tuple(ids)

    changed = dict(STEPS, tool_name="changed", cursor=first["next_cursor"])
    with pytest.raises(httpx.HTTPStatusError) as failure:
        query(StepSearchQuery(**changed))
    assert failure.value.response.status_code == 409
    assert failure.value.response.json()["detail"]["code"] == "snapshot_reset"
    assert api.index.search.call_count == api.step_pages.call_count == 2
    assert query(DiagnosisHistoryQuery())["items"][0]["history_id"] == 6


def test_member_history_filters_before_offset_and_keeps_ops_denial(api):
    api.client.headers["Authorization"] = "member"
    query = api.queries.query
    for request in (RecordsQuery(), StepSearchQuery(**STEPS)):
        with pytest.raises(httpx.HTTPStatusError) as failure:
            query(request)
        assert failure.value.response.status_code == 403
        assert failure.value.response.json()["detail"]["code"] == "administrator_required"
    api.executions.list_records.assert_not_called()
    api.step_pages.assert_not_called()
    assert api.index.mock_calls == []

    request = DiagnosisHistoryQuery(
        agent="deliv",
        keyword="TIMEOUT",
        offset=1,
        limit=1,
        source="evaluation",
        result="findings",
        since=START,
        until=END,
    )
    page = query(request)
    api.history.assert_called_once_with("member", "alpha", 0, 25, START, END, "evaluation", "findings")
    assert page["total"] == 2 and [item["history_id"] for item in page["items"]] == [1]
    assert page["items"][0]["agents"] == ["Delivery"]
    assert query(DiagnosisHistoryQuery(keyword="revoked-only")) == {"items": [], "total": 0}
    all_reports = query(DiagnosisHistoryQuery(limit=1))
    assert all_reports["total"] == 5 and all_reports["items"] == [{"history_id": 5, "unavailable": True}]
    assert "revoked-only" not in str(page) + str(all_reports)
    assert api.index.mock_calls == []
