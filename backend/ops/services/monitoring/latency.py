# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Query exact Ops latency percentiles from retained formal facts."""

from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from itertools import accumulate, groupby
from time import monotonic
from typing import Literal

from infrastructure.rdb.agent_monitoring import excluded_monitoring_agent_ids
from ops.services.monitoring.query import days_inclusive, group_scope_ids, is_local_mcp_tool, mcp_fact_constraints
from ops.db.monitoring.index import FACTS, filters, partition, snapshot


LatencyMetric = Literal["agent_duration", "agent_ttft", "model_duration", "model_ttft", "mcp_duration"]
METRICS = {
    "agent_duration": ("agent", "duration_ms"),
    "agent_ttft": ("agent", "ttft_ms"),
    "model_duration": ("model", "duration_ms"),
    "model_ttft": ("model", "ttft_ms"),
    "mcp_duration": ("mcp_tool", "duration_ms"),
}
RESOURCE_FIELDS = {"agent": "agent_id", "model": "model_id", "mcp_tool": "mcp_server_id"}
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


def _sample_query(query, metric, *, tenant, resource_group, agent_id, model_id, server_id, server_type, tool_name,
                  groups=(), model_type=None):
    kind, field = METRICS[metric]
    criteria = [{"exists": {"field": field}}]
    if kind in {"agent", "model"} and groups:
        criteria.append({"terms": {"initiator_group_ids": groups}})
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
    elif kind == "model":
        if model_id is not None:
            criteria.append({"term": {"model_id": model_id}})
        if model_type is not None:
            criteria.append({"term": {"model_type": model_type}})
    elif kind == "mcp_tool":
        criteria.extend(mcp_fact_constraints(tenant, groups or [], server_id, server_type, tool_name, resource_group))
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


def _latency_buckets(point, query, field, dimensions, deadline):
    composite = {
        "size": PAGE_SIZE,
        "sources": [*dimensions, {"latency": {"terms": {"field": field}}}],
    }
    while True:
        result = point.aggregate(query, {"samples": {"composite": composite}}, _query_timeout(deadline))["samples"]
        yield from result["buckets"]
        if not result["buckets"] or "after_key" not in result:
            return
        composite["after"] = result["after_key"]


def _range_query(kind, tenant, start, end):
    query = filters(fact_kind=kind, usage_source="formal", **({"tenant_id": tenant} if tenant is not None else {}))
    bounds = {"gte": start.isoformat(), "lte": end.isoformat()}
    query["bool"]["filter"].append({"range": {"statistic_date": bounds}})
    if kind == "agent":
        excluded = excluded_monitoring_agent_ids()
        if excluded:
            query["bool"]["must_not"] = [{"terms": {"agent_id": sorted(excluded)}}]
    return query


def read_latency_percentiles(
    service, *, metric: LatencyMetric, tenant: str | None, start: date, end: date,
    resource_group=None, agent_id=None, model_id=None, server_id=None, server_type=None, tool_name=None,
) -> dict:
    kind, field = METRICS[metric]
    query = _range_query(kind, tenant, start, end)
    samples = _sample_query(query, metric, tenant=tenant, resource_group=resource_group, agent_id=agent_id,
                            model_id=model_id, server_id=server_id, server_type=server_type, tool_name=tool_name)
    deadline = monotonic() + QUERY_BUDGET_SECONDS
    observed = set()
    total: Counter[int] = Counter()
    daily = {}
    with snapshot(service.es, _fact_indices(start, end), missing_ok=True) as point:
        if point is not None:
            result = point.aggregate(query, {"days": {"date_histogram": STATISTIC_DAY}}, _query_timeout(deadline))
            observed = {_day(bucket["key"]) for bucket in result["days"]["buckets"] if bucket["doc_count"] > 0}
            if observed:
                dimensions = [{"day": {"date_histogram": STATISTIC_DAY}}]
                buckets = _latency_buckets(point, samples, field, dimensions, deadline)
                for key, day_buckets in groupby(buckets, key=lambda bucket: bucket["key"]["day"]):
                    frequencies = Counter({bucket["key"]["latency"]: bucket["doc_count"] for bucket in day_buckets})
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


def _page_resource_query(rows, kind, resource_field):
    ids_by_tenant = defaultdict(set)
    builtins = set()
    for row in rows:
        if row[resource_field] is not None:
            ids_by_tenant[row["tenant_id"]].add(row[resource_field])
        elif kind == "mcp_tool" and is_local_mcp_tool(row):
            builtins.add(row["tenant_id"])
    alternatives = [
        {"bool": {"filter": [{"term": {"tenant_id": tenant_id}},
                             {"terms": {resource_field: sorted(ids)}}]}}
        for tenant_id, ids in sorted(ids_by_tenant.items())
    ]
    if builtins:
        alternatives.append({"bool": {
            "filter": [
                {"terms": {"tenant_id": sorted(builtins)}},
                *mcp_fact_constraints(None, [], None, "builtin", None, None),
            ],
            "must_not": [{"exists": {"field": resource_field}}],
        }})
    return {"bool": {"should": alternatives, "minimum_should_match": 1}} if alternatives else {"match_none": {}}


def read_page_latency(service, *, metric: LatencyMetric, tenant, start, end, rows, resource_group=None,
                      groups=(), model_type=None, server_id=None, server_type=None, tool_name=None):
    """Attach exact interval percentiles to the already-authorized page of resource rows."""
    kind, field = METRICS[metric]
    resource_field = RESOURCE_FIELDS[kind]
    query = _range_query(kind, tenant, start, end)
    query["bool"]["filter"].append(_page_resource_query(rows, kind, resource_field))
    samples = _sample_query(
        query, metric, tenant=tenant, resource_group=resource_group, agent_id=None,
        model_id=None, groups=groups, model_type=model_type, server_id=server_id, server_type=server_type,
        tool_name=tool_name,
    )
    resource_terms = {"field": resource_field, "missing_bucket": kind == "mcp_tool"}
    dimensions = [{"tenant": {"terms": {"field": "tenant_id"}}}, {"resource": {"terms": resource_terms}}]
    deadline = monotonic() + QUERY_BUDGET_SECONDS

    def identity(bucket):
        return bucket["key"]["tenant"], bucket["key"]["resource"]

    values = {}
    with snapshot(service.es, _fact_indices(start, end), missing_ok=True) as point:
        if point is not None:
            buckets = _latency_buckets(point, samples, field, dimensions, deadline)
            for key, resource_buckets in groupby(buckets, key=identity):
                values[key] = summarize_latency(Counter(
                    {bucket["key"]["latency"]: bucket["doc_count"] for bucket in resource_buckets}
                ))
    empty = summarize_latency(Counter())
    return [
        {
            **row, "latency_percentiles": values.get((row["tenant_id"], row[resource_field]), empty)
            if row[resource_field] is not None or is_local_mcp_tool(row) else empty,
        }
        for row in rows
    ]
