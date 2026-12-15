# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from collections import Counter
from contextlib import nullcontext
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from ops.monitoring import latency
from ops.monitoring.search import PointInTime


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
        {"days": {"buckets": [{"key": day_key(1)}, {"key": day_key(2)}, {"key": day_key(3)}]}},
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
    assert [day["has_facts"] for day in data["days"]] == [True, True, True, False]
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
