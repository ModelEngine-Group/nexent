# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Daily token usage by verified owner and tenant-only aggregate reads."""

from collections.abc import Iterable

from infrastructure.monitoring.contracts import stable_key


PROJECTION = "model_usage"
SOURCES = ("interactive", "scheduled_task", "api_key", "system", "unknown")
TOKEN_FIELDS = ("input_tokens", "output_tokens", "total_tokens")
COUNTERS = ("usage_request_count", "usage_eligible_count", "usage_reported_count") + tuple(
    f"usage_{field}_{suffix}" for field in TOKEN_FIELDS for suffix in ("sum", "known")
)


def collect_token_usage(rows: dict, fact: dict) -> None:
    source = fact.get("initiator_source") or "unknown"
    user = fact.get("initiator_user_id") if source == "interactive" else None
    if source == "interactive" and user is None:
        source = "unknown"
    dimensions = {
        "tenant_id": fact["tenant_id"], "statistic_date": fact["statistic_date"], "fact_kind": PROJECTION,
        "initiator_source": source,
    }
    if user is not None:
        dimensions["initiator_user_id"] = user
    elif source != "unknown" and fact.get("initiator_source_id"):
        dimensions["initiator_source_id"] = fact["initiator_source_id"]
    key = stable_key(*dimensions.values())
    if key not in rows:
        rows[key] = {**dimensions, **dict.fromkeys(COUNTERS, 0)}
    row = rows[key]
    row["usage_request_count"] += 1
    reported = fact.get("total_tokens") is not None
    row["usage_eligible_count"] += int(reported or fact.get("ended_at") is not None)
    row["usage_reported_count"] += int(reported)
    for field in TOKEN_FIELDS:
        if fact.get(field) is not None:
            row[f"usage_{field}_sum"] += fact[field]
            row[f"usage_{field}_known"] += 1


def _summary_values(row: dict, *, covered: bool) -> dict:
    eligible, reported = row["usage_eligible_count"], row["usage_reported_count"]
    return {
        **{
            field: str(row[f"usage_{field}_sum"]) if row[f"usage_{field}_known"]
                or (covered and not row["usage_request_count"]) else None
            for field in TOKEN_FIELDS
        },
        "request_count": row["usage_request_count"] if covered or row["usage_request_count"] else None,
        "eligible_request_count": eligible,
        "reported_request_count": reported,
        "reporting_coverage": reported / eligible if eligible else None,
    }


def summarize_usage_values(rows: Iterable[dict], *, covered: bool = False) -> dict:
    totals = dict.fromkeys(COUNTERS, 0)
    for row in rows:
        for key in COUNTERS:
            totals[key] += row[key]
    return _summary_values(totals, covered=covered)


def summarize_token_usage(rows: Iterable[dict], *, covered: bool = False) -> dict:
    total = dict.fromkeys(COUNTERS, 0)
    by_source = {source: dict.fromkeys(COUNTERS, 0) for source in SOURCES}
    for row in rows:
        source = by_source[row["initiator_source"]]
        for key in COUNTERS:
            total[key] += row[key]
            source[key] += row[key]
    return {
        "total": _summary_values(total, covered=covered),
        "sources": {name: _summary_values(counters, covered=covered) for name, counters in by_source.items()},
    }
