# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from collections import Counter
from contextlib import nullcontext
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from ops.services.monitoring import latency
from ops.services.monitoring import query as monitoring_query
from ops.db.monitoring.index import PointInTime


@pytest.mark.parametrize(("samples", "values"), [
    ({}, (0, None, None, None)),
    ({0: 1}, (1, 0, 0, 0)),
    ({0: 3, 100: 1, 500: 1}, (5, 0, 420, 484)),
])
def test_exact_percentiles(samples, values):
    result = latency.summarize_latency(Counter(samples))
    assert tuple(result.values()) == values


def test_daily_and_range_merge_composite_pages(mocker):
    def day_key(day):
        return int(datetime(2026, 12, day, tzinfo=timezone.utc).timestamp()) * 1000

    def bucket(day, value, count):
        return {"key": {"day": day_key(day), "latency": value}, "doc_count": count}

    before, after = bucket(1, 0, 3), bucket(3, 100, 1)
    point = mocker.Mock()
    point.aggregate.side_effect = [
        {"days": {"buckets": [{"key": day_key(1), "doc_count": 3}, {"key": day_key(2), "doc_count": 0},
                              {"key": day_key(3), "doc_count": 1}, {"key": day_key(4), "doc_count": 1}]}},
        {"samples": {"buckets": [before], "after_key": before["key"]}},
        {"samples": {"buckets": [after]}},
    ]
    mocker.patch.object(latency, "snapshot", return_value=nullcontext(point))
    data = latency.read_latency_percentiles(
        SimpleNamespace(es=None), metric="model_duration", tenant="a",
        start=date(2026, 12, 1), end=date(2026, 12, 4), model_id=7,
    )
    assert data["summary"] == {"sample_count": 4, "p50_ms": 0, "p95_ms": 85, "p99_ms": 97}
    assert [day["p50_ms"] for day in data["days"]] == [0, None, 100, None]
    assert [day["has_facts"] for day in data["days"]] == [True, False, True, True]
    assert [day["sample_count"] for day in data["days"]] == [3, 0, 1, 0]
    args = point.aggregate.call_args.args
    assert args[1]["samples"]["composite"]["after"] == before["key"]
    assert {"term": {"model_id": 7}} in args[0]["bool"]["filter"]
    assert {"terms": {"outcome": ["succeeded", "failed"]}} in args[0]["bool"]["filter"]
    auth_query = args[0]["bool"]["filter"][0]["bool"]["filter"]
    assert {"term": {"tenant_id": "a"}} in auth_query
    assert {"term": {"usage_source": "formal"}} in auth_query


def test_statistic_day_search_includes_neighboring_utc_months():
    assert latency._fact_indices(date(2026, 12, 1), date(2026, 12, 31)) == (
        "monitoring-facts-2026.11,monitoring-facts-2026.12,monitoring-facts-2027.01"
    )


def test_partial_aggregation_raises_and_keeps_latest_snapshot_id(mocker):
    client = mocker.Mock()
    client.search.return_value = {"pit_id": "new", "timed_out": True, "_shards": {"failed": 0}}
    point = PointInTime(client, "old")
    with pytest.raises(RuntimeError, match="Incomplete monitoring aggregation"):
        point.aggregate({}, {}, "1s")
    assert point.id == "new"


def test_page_percentiles_merge_pages_and_keep_tenant_and_resource_separate(mocker):
    def bucket(tenant, resource, value, count):
        return {"key": {"tenant": tenant, "resource": resource, "latency": value}, "doc_count": count}

    first = bucket("a", 7, 0, 3)
    point = mocker.Mock()
    point.aggregate.side_effect = [
        {"samples": {"buckets": [first], "after_key": first["key"]}},
        {"samples": {"buckets": [bucket("a", 7, 100, 1), bucket("b", 7, 99, 2)]}},
    ]
    mocked_snapshot = mocker.patch.object(latency, "snapshot", return_value=nullcontext(point))
    rows = [{"tenant_id": "a", "model_id": 7}, {"tenant_id": "b", "model_id": 7},
            {"tenant_id": "b", "model_id": 8}]
    result = latency.read_page_latency(
        SimpleNamespace(es=None), metric="model_duration", tenant=None,
        start=date(2026, 12, 1), end=date(2026, 12, 4), rows=rows,
    )
    assert result[0]["latency_percentiles"] == {"sample_count": 4, "p50_ms": 0, "p95_ms": 85, "p99_ms": 97}
    assert result[1]["latency_percentiles"]["p95_ms"] == 99
    assert result[2]["latency_percentiles"]["sample_count"] == 0
    assert all("latency_percentiles" not in row for row in rows)
    scope = point.aggregate.call_args.args[0]["bool"]["filter"][0]["bool"]["filter"][-1]
    assert scope["bool"]["should"] == [
        {"bool": {"filter": [{"term": {"tenant_id": "a"}}, {"terms": {"model_id": [7]}}]}},
        {"bool": {"filter": [{"term": {"tenant_id": "b"}}, {"terms": {"model_id": [7, 8]}}]}},
    ]
    mocked_snapshot.assert_called_once()


def test_mcp_builtin_bucket_excludes_other_unidentified_services(mocker):
    point = mocker.Mock()
    point.aggregate.return_value = {"samples": {"buckets": [
        {"key": {"tenant": "a", "resource": None, "latency": 60}, "doc_count": 3},
        {"key": {"tenant": "a", "resource": 9, "latency": 120}, "doc_count": 1},
    ]}}
    mocker.patch.object(latency, "snapshot", return_value=nullcontext(point))
    base = {"tenant_id": "a", "mcp_server_id": None}
    rows = [{**base, "mcp_server_name": "outer-apis", "mcp_server_type": "builtin"},
            {**base, "mcp_server_name": "legacy", "mcp_server_type": "unknown"},
            {**base, "mcp_server_id": 9}]
    result = latency.read_page_latency(SimpleNamespace(es=None), metric="mcp_duration", tenant="a",
                                       start=date(2026, 12, 1), end=date(2026, 12, 1), rows=rows)
    assert [row["latency_percentiles"]["p95_ms"] for row in result] == [60, None, 120]
    query, aggregations, _ = point.aggregate.call_args.args
    assert aggregations["samples"]["composite"]["sources"][1] == {
        "resource": {"terms": {"field": "mcp_server_id", "missing_bucket": True}}
    }
    just_builtin = query["bool"]["filter"][0]["bool"]["filter"][-1]["bool"]["should"][-1]["bool"]
    assert just_builtin["must_not"] == [{"exists": {"field": "mcp_server_id"}}]


@pytest.mark.parametrize(("metric", "allowed", "expected"), [
    ("agent_duration", {7, 9}, [{"exists": {"field": "ended_at"}}, {"term": {"agent_id": 7}},
                               {"terms": {"agent_id": [7, 9]}}]),
    ("agent_ttft", set(), [{"term": {"agent_id": 7}}, {"match_none": {}}]),
    ("agent_ttft", None, [{"term": {"agent_id": 7}}]),
])
def test_agent_latency_matches_metric_specific_sample_and_group_scope(mocker, metric, allowed, expected):
    scope = mocker.patch.object(latency, "group_scope_ids", return_value=allowed)
    mocker.patch.object(latency, "excluded_monitoring_agent_ids", return_value={11})
    day = date(2026, 12, 1)
    key = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp() * 1000)
    point = mocker.Mock()
    point.aggregate.side_effect = [
        {"days": {"buckets": [{"key": key, "doc_count": 1}]}},
        {"samples": {"buckets": [{"key": {"day": key, "latency": 4}, "doc_count": 1}] if allowed != set() else []}},
    ]
    mocker.patch.object(latency, "snapshot", return_value=nullcontext(point))

    result = latency.read_latency_percentiles(SimpleNamespace(es=None), metric=metric, tenant="a",
                                             start=day, end=day, agent_id=7, resource_group=2)
    sample_filter = point.aggregate.call_args.args[0]["bool"]["filter"]
    assert sample_filter[0]["bool"]["must_not"] == [{"terms": {"agent_id": [11]}}]
    assert sample_filter[1] == {"exists": {"field": latency.METRICS[metric][1]}}
    assert sample_filter[2:] == expected
    assert result["summary"]["sample_count"] == int(allowed != set())
    scope.assert_called_once_with("a", "agent", 2)


@pytest.mark.parametrize("missing_index", [False, True])
def test_latency_keeps_no_facts_days_distinct_from_zero_latency(mocker, missing_index):
    point = mocker.Mock()
    point.aggregate.return_value = {"days": {"buckets": []}}
    mocker.patch.object(latency, "snapshot", return_value=nullcontext(None if missing_index else point))
    day = date(2026, 12, 1)
    result = latency.read_latency_percentiles(SimpleNamespace(es=None), metric="model_ttft", tenant="a",
                                             start=day, end=day)
    assert result["days"] == [{"statistic_date": day, "has_facts": False, "sample_count": 0,
                               "p50_ms": None, "p95_ms": None, "p99_ms": None}]
    assert point.aggregate.call_count == int(not missing_index)
    if missing_index:
        rows = [{"tenant_id": "a", "model_id": 7}]
        result = latency.read_page_latency(SimpleNamespace(es=None), metric="model_ttft", tenant="a",
                                           start=day, end=day, rows=rows)
        assert result == [{**rows[0], "latency_percentiles": {"sample_count": 0, "p50_ms": None,
                                                            "p95_ms": None, "p99_ms": None}}]


def test_expired_latency_budget_stops_before_elasticsearch_query(mocker):
    clock = mocker.patch.object(latency, "monotonic", side_effect=[0, latency.QUERY_BUDGET_SECONDS + 1])
    point = mocker.Mock()
    mocker.patch.object(latency, "snapshot", return_value=nullcontext(point))
    day = date(2026, 12, 1)
    with pytest.raises(TimeoutError, match="exceeded its budget"):
        latency.read_latency_percentiles(SimpleNamespace(es=None), metric="model_ttft", tenant="a",
                                         start=day, end=day)
    assert clock.call_count == 2
    point.aggregate.assert_not_called()


def test_mcp_latency_uses_registered_group_tool_and_server_scope(mocker):
    day = date(2026, 12, 1)
    key = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp()) * 1000
    inventory = mocker.patch.object(monitoring_query, "_filtered_mcp_inventory",
                                    return_value=[{"mcp_server_id": 9}])
    point = mocker.Mock()
    point.aggregate.side_effect = [
        {"days": {"buckets": [{"key": key, "doc_count": 2}]}},
        {"samples": {"buckets": [{"key": {"day": key, "latency": 12}, "doc_count": 2}]}},
    ]
    mocker.patch.object(latency, "snapshot", return_value=nullcontext(point))

    result = latency.read_latency_percentiles(
        SimpleNamespace(es=None), metric="mcp_duration", tenant="a", start=day, end=day,
        server_id=9, server_type="remote", tool_name="lookup", resource_group=7,
    )
    assert result["summary"] == {"sample_count": 2, "p50_ms": 12, "p95_ms": 12, "p99_ms": 12}
    inventory.assert_called_once_with("a", [], 9, "remote", 7)
    criteria = point.aggregate.call_args.args[0]["bool"]["filter"]
    assert criteria[-4:] == [
        {"terms": {"mcp_server_id": [9]}}, {"term": {"mcp_server_id": 9}},
        {"term": {"tool_name": "lookup"}}, {"term": {"mcp_server_type": "remote"}},
    ]
