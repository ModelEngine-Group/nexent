# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Query exact Ops latency percentiles from retained formal facts."""

from bisect import bisect_right
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from itertools import accumulate, groupby
from time import monotonic
from typing import Literal

from infrastructure.rdb.agent_monitoring import excluded_monitoring_agent_ids
from ops.monitoring.query import days_inclusive, group_scope_ids, mcp_fact_constraints
from ops.monitoring.search import FACTS, filters, partition, snapshot


LatencyMetric = Literal["agent_duration", "agent_ttft", "model_duration", "model_ttft", "mcp_duration"]
METRICS = {
    "agent_duration": ("agent", "duration_ms"),
    "agent_ttft": ("agent", "ttft_ms"),
    "model_duration": ("model", "duration_ms"),
    "model_ttft": ("model", "ttft_ms"),
    "mcp_duration": ("mcp_tool", "duration_ms"),
}
PERCENTILES = (50, 95, 99)
QUERY_BUDGET_SECONDS = 10
PAGE_SIZE = 1000
STATISTIC_DAY = {"field": "statistic_date", "fixed_interval": "1d"}


def summarize_latency(frequencies: Counter[int]) -> dict:
    """Compute linearly interpolated percentiles over the full weighted distribution."""
    values = sorted(frequencies)
    cumulative = list(accumulate(frequencies[value] for value in values))
    count = cumulative[-1] if cumulative else 0
    result = {"sample_count": count}
    for percentile in PERCENTILES:
        value = None
        if count:
            lower_rank, remainder = divmod((count - 1) * percentile, 100)
            lower = values[bisect_right(cumulative, lower_rank)]
            if remainder:
                upper = values[bisect_right(cumulative, lower_rank + 1)]
                value = lower + (upper - lower) * remainder / 100
            else:
                value = lower
        result[f"p{percentile}_ms"] = value
    return result


def _sample_query(query, metric, *, tenant, resource_group, agent_id, model_id, server_id, server_type, tool_name):
    kind, field = METRICS[metric]
    criteria = [{"exists": {"field": field}}]
    if metric == "agent_duration":
        criteria.append({"exists": {"field": "ended_at"}})
    elif metric in {"model_duration", "mcp_duration"}:
        criteria.append({"terms": {"outcome": ["succeeded", "failed"]}})

    if kind == "agent":
        if agent_id is not None:
            criteria.append({"term": {"agent_id": agent_id}})
        allowed = group_scope_ids(tenant, "agent", resource_group)
        if allowed is not None:
            criteria.append({"terms": {"agent_id": sorted(allowed)}} if allowed else {"match_none": {}})
    elif kind == "model" and model_id is not None:
        criteria.append({"term": {"model_id": model_id}})
    elif kind == "mcp_tool":
        criteria.extend(mcp_fact_constraints(tenant, [], server_id, server_type, tool_name, resource_group))
    return {"bool": {"filter": [query, *criteria]}}


def _fact_indices(start: date, end: date) -> str:
    # The physical partition follows UTC, while statistic_date follows the Ops timezone.
    first = start - timedelta(days=int(start > date.min))
    last = end + timedelta(days=int(end < date.max))
    return ",".join(sorted({partition(FACTS, day) for day in days_inclusive(first, last)}))


def _query_timeout(deadline: float) -> str:
    remaining_ms = int((deadline - monotonic()) * 1000)
    if remaining_ms <= 0:
        raise TimeoutError("Latency percentile query exceeded its budget")
    return f"{remaining_ms}ms"


def _day(value: int) -> date:
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date()


def _latency_buckets(point, query, field, deadline):
    composite = {
        "size": PAGE_SIZE,
        "sources": [
            {"day": {"date_histogram": STATISTIC_DAY}},
            {"latency": {"terms": {"field": field}}},
        ],
    }
    while True:
        result = point.aggregate(query, {"samples": {"composite": composite}}, _query_timeout(deadline))["samples"]
        yield from result["buckets"]
        if not result["buckets"] or "after_key" not in result:
            return
        composite["after"] = result["after_key"]


def read_latency_percentiles(
    service, *, metric: LatencyMetric, tenant: str | None, start: date, end: date,
    resource_group=None, agent_id=None, model_id=None, server_id=None, server_type=None, tool_name=None,
) -> dict:
    kind, field = METRICS[metric]
    query = filters(fact_kind=kind, usage_source="formal", **({"tenant_id": tenant} if tenant is not None else {}))
    bounds = {"gte": start.isoformat(), "lte": end.isoformat()}
    query["bool"]["filter"].append({"range": {"statistic_date": bounds}})
    if kind == "agent":
        excluded = excluded_monitoring_agent_ids()
        if excluded:
            query["bool"]["must_not"] = [{"terms": {"agent_id": sorted(excluded)}}]
    samples = _sample_query(query, metric, tenant=tenant, resource_group=resource_group, agent_id=agent_id,
                            model_id=model_id, server_id=server_id, server_type=server_type, tool_name=tool_name)
    deadline = monotonic() + QUERY_BUDGET_SECONDS
    observed = set()
    total: Counter[int] = Counter()
    daily = {}
    with snapshot(service.es, _fact_indices(start, end), missing_ok=True) as point:
        if point is not None:
            result = point.aggregate(query, {"days": {"date_histogram": STATISTIC_DAY}}, _query_timeout(deadline))
            observed = {_day(bucket["key"]) for bucket in result["days"]["buckets"]}
            if observed:
                for key, buckets in groupby(_latency_buckets(point, samples, field, deadline),
                                           key=lambda bucket: bucket["key"]["day"]):
                    frequencies = Counter({bucket["key"]["latency"]: bucket["doc_count"] for bucket in buckets})
                    daily[_day(key)] = summarize_latency(frequencies)
                    total.update(frequencies)
    empty = summarize_latency(Counter())
    return {
        "summary": summarize_latency(total),
        "days": [
            {"statistic_date": day, "has_facts": day in observed, **daily.get(day, empty)}
            for day in days_inclusive(start, end)
        ],
    }
