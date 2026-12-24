# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from collections import Counter
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ops.api.monitoring import routes as monitoring_api
from ops.api.monitoring.routes import authenticate, ops_router
from ops.services.monitoring import latency
from permission.authorization import rbac
from permission.authorization.models import CurrentUser


pytestmark = [pytest.mark.case_id("OPS-LATENCY-PERCENTILES-D2-001"), pytest.mark.stage("D2")]
ENDPOINT = "/api/ops/v1/monitoring/latency-percentiles"
DATES = {"start_date": "2026-12-01", "end_date": "2026-12-03"}


def _day_key(day):
    return int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()) * 1000


def _matches(row, query):
    if "bool" in query:
        clauses = query["bool"]
        should = sum(_matches(row, term) for term in clauses.get("should", []))
        return (all(_matches(row, term) for term in clauses.get("filter", []))
                and not any(_matches(row, term) for term in clauses.get("must_not", []))
                and should >= clauses.get("minimum_should_match", 0))
    if "match_none" in query:
        return False
    kind, spec = next(iter(query.items()))
    if kind == "exists":
        return row.get(spec["field"]) is not None
    field, value = next(iter(spec.items()))
    if kind == "range":
        return value["gte"] <= row[field] <= value["lte"]
    if kind == "term":
        return row.get(field) == value
    assert kind == "terms"
    if isinstance(row.get(field), list):
        return any(entry in value for entry in row[field])
    return row.get(field) in value


class FactSearch:
    def __init__(self, rows):
        self.rows = rows
        self.reads = 0

    def open_point_in_time(self, **kwargs):
        self.reads += 1
        return {"id": "fixture"}

    def close_point_in_time(self, **kwargs):
        return {"succeeded": True}

    def search(self, *, query, aggregations, **kwargs):
        rows = [row for row in self.rows if _matches(row, query)]
        if "days" in aggregations:
            counts = Counter(_day_key(row["statistic_date"]) for row in rows)
            days = range(min(counts), max(counts) + 1, 86_400_000) if counts else ()
            values = {"days": {"buckets": [{"key": day, "doc_count": counts[day]} for day in days]}}
        else:
            sources = aggregations["samples"]["composite"]["sources"]
            dimensions = {name: list(spec.values())[0]["field"]
                          for source in sources for name, spec in source.items()}
            counts = Counter(tuple(_day_key(row[field]) if name == "day" else row.get(field)
                                   for name, field in dimensions.items()) for row in rows)
            values = {"samples": {"buckets": [
                {"key": dict(zip(dimensions, keys)), "doc_count": count}
                for keys, count in sorted(counts.items())
            ]}}
        return {"aggregations": values, "timed_out": False, "_shards": {"failed": 0}}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(rbac, "_INITIALIZED", True)
    monkeypatch.setattr(rbac, "_ROLE_PERMISSIONS", {"OPS": {"ops.dashboard:read"}})
    monkeypatch.setattr(latency, "excluded_monitoring_agent_ids", lambda: set())
    facts = []
    for kind in ("agent", "model", "mcp_tool"):
        base = {"fact_kind": kind, "tenant_id": "a", "usage_source": "formal", "agent_id": 1, "model_id": 1,
                "mcp_server_id": 1, "tool_name": "tool", "outcome": "succeeded", "ended_at": "present"}
        for day, duration, ttft, overrides in [
            ("2026-12-01", 0, 1, {}),
            ("2026-12-01", 10, 2, {"initiator_group_ids": [3, 5], "tool_name": "lookup"}),
            ("2026-12-03", 100, 3, {}),
            ("2026-12-03", 900, 4, {"outcome": "cancelled", "ended_at": None}),
            ("2026-12-01", 900, 800, {"tenant_id": "b"}),
            ("2026-12-01", 900, 800, {"usage_source": "debug"}),
        ]:
            facts.append({**base, "statistic_date": day, "duration_ms": duration, "ttft_ms": ttft, **overrides})
    app = FastAPI()
    app.include_router(ops_router, prefix="/api")
    app.dependency_overrides[authenticate] = lambda: CurrentUser("operator", "a", "OPS")
    app.state.monitoring = SimpleNamespace(es=FactSearch(facts))
    with TestClient(app) as http:
        yield http, app.state.monitoring.es


@pytest.mark.parametrize(("metric", "count", "p50", "p95", "p99", "field"), [
    ("agent_duration", 3, 10, 91, 98.2, "agent_id"),
    ("agent_ttft", 4, 2.5, 3.85, 3.97, "agent_id"),
    ("model_duration", 3, 10, 91, 98.2, "model_id"),
    ("model_ttft", 4, 2.5, 3.85, 3.97, "model_id"),
    ("mcp_duration", 3, 10, 91, 98.2, "server_id"),
])
def test_range_and_daily_contract(client, metric, count, p50, p95, p99, field):
    http, _ = client
    response = http.get(ENDPOINT, params={**DATES, "metric": metric})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["summary"]["sample_count"] == count
    assert [data["summary"][f"p{p}_ms"] for p in (50, 95, 99)] == pytest.approx([p50, p95, p99])
    assert [day["statistic_date"] for day in data["days"]] == ["2026-12-01", "2026-12-02", "2026-12-03"]
    assert data["days"][1] == {"statistic_date": "2026-12-02", "has_facts": False, "sample_count": 0,
                               "p50_ms": None, "p95_ms": None, "p99_ms": None}
    params = {**DATES, "metric": metric, "start_date": "2026-12-03", field: 1}
    matching = http.get(ENDPOINT, params=params).json()["data"]
    assert len(matching["days"]) == 1
    assert matching["summary"]["sample_count"] > 0
    empty = http.get(ENDPOINT, params={**params, field: 9}).json()["data"]
    assert empty["summary"]["p50_ms"] is None
    assert empty["days"][0]["has_facts"] is True


def test_tenant_and_filter_rejections_do_not_read_facts(client):
    http, facts = client
    params = {**DATES, "metric": "model_duration"}
    assert http.get(ENDPOINT, params={**params, "tenant_id": "b"}).status_code == 403
    assert http.get(ENDPOINT, params={**params, "agent_id": 2}).status_code == 422
    assert facts.reads == 0


def test_model_list_percentiles_are_opt_in_and_page_scoped(client, monkeypatch):
    http, facts = client
    monkeypatch.setattr(monitoring_api, "_read", lambda *args: ([], [], [], {}))
    monkeypatch.setattr(monitoring_api, "_items", lambda *args: [
        {"tenant_id": "a", "model_id": 1}, {"tenant_id": "a", "model_id": 2},
    ])
    url = "/api/ops/v1/monitoring/models"
    params = {**DATES, "page_size": 1}
    assert http.get(url, params=params).json()["data"]["items"] == [{"tenant_id": "a", "model_id": 1}]
    assert facts.reads == 0
    params["latency_metric"] = "model_duration"
    first = http.get(url, params=params)
    assert first.status_code == 200
    assert first.json()["data"]["items"][0]["latency_percentiles"] == {
        "sample_count": 3, "p50_ms": 10, "p95_ms": 91, "p99_ms": 98.2,
    }
    assert http.get(url, params={**params, "page": 2}).json()["data"]["items"][0]["latency_percentiles"] == {
        "sample_count": 0, "p50_ms": None, "p95_ms": None, "p99_ms": None,
    }
    assert http.get(url, params={**params, "latency_metric": "agent_duration"}).status_code == 422
    assert http.get(url, params={**params, "tenant_id": "b"}).status_code == 403
    assert facts.reads == 2
    filtered = http.get(url, params={**params, "group_ids": [5]})
    assert filtered.json()["data"]["items"][0]["latency_percentiles"] == {
        "sample_count": 1, "p50_ms": 10, "p95_ms": 10, "p99_ms": 10,
    }


def test_mcp_service_percentiles_only_include_selected_tool(client, monkeypatch):
    http, _ = client
    monkeypatch.setattr(monitoring_api, "_read_tools", lambda *args, **kwargs: ([], [], [], {}))
    monkeypatch.setattr(monitoring_api, "_server_items", lambda *args: [{"tenant_id": "a", "mcp_server_id": 1}])
    response = http.get("/api/ops/v1/monitoring/mcp-tools", params={
        **DATES, "tool_name": "lookup", "latency_metric": "mcp_duration",
    })
    assert response.status_code == 200
    assert response.json()["data"]["items"][0]["latency_percentiles"] == {
        "sample_count": 1, "p50_ms": 10, "p95_ms": 10, "p99_ms": 10,
    }
