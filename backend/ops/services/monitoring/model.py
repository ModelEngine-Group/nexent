# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Model monitoring facts, mappings and metrics."""

from collections.abc import Iterable

from contracts.monitoring.events import stable_key
from contracts.monitoring.facts import ModelFact, SkillFact
from ops.contracts.monitoring import MonitoringKind
from ops.services.monitoring.token_usage import COUNTERS as USAGE_COUNTERS
from ops.services.monitoring.token_usage import PROJECTION, collect_token_usage


TOKEN_FIELDS = ("input_tokens", "output_tokens", "total_tokens")
SAMPLE_FIELDS = {
    "duration_ms": ("duration_sum_ms", "duration_sample_count"),
    "ttft_ms": ("ttft_sum_ms", "ttft_sample_count"),
    "generation_rate": ("generation_rate_sum", "generation_rate_sample_count"),
}
DIMENSIONS = ("tenant_id", "fact_kind", "statistic_date", "group_snapshot_state", "group_key",
              "initiator_group_ids", "model_id", "model_type", "agent_id", "has_agent_run")
COUNTERS = ("request_count", "error_count", "error_eligible_count") + tuple(
    field for names in SAMPLE_FIELDS.values() for field in names
) + tuple(f"{field}_{suffix}" for field in TOKEN_FIELDS for suffix in ("sum", "known_count"))


def accumulate_model(documents: Iterable[dict], *, usage_rows: dict | None = None) -> Iterable[tuple[str, dict]]:
    """Accumulate model facts without rounding integer sums or counting absent usage."""
    groups: dict[str, dict] = {}
    for fact in documents:
        if usage_rows is not None:
            collect_token_usage(usage_rows, fact)
        dimensions = {field: fact.get(field) for field in DIMENSIONS if field in fact}
        dimensions["has_agent_run"] = bool(fact.get("agent_run_id"))
        key = stable_key(*(dimensions.get(field) for field in DIMENSIONS))
        if key not in groups:
            groups[key] = {**dimensions, **dict.fromkeys(COUNTERS, 0)}
        row = groups[key]
        row["request_count"] += 1
        row["error_count"] += fact["outcome"] == "failed"
        row["error_eligible_count"] += fact["outcome"] in {"succeeded", "failed"}
        for field in TOKEN_FIELDS:
            if fact.get(field) is not None:
                row[f"{field}_sum"] += fact[field]
                row[f"{field}_known_count"] += 1
        for field, (total, count) in SAMPLE_FIELDS.items():
            if fact.get(field) is None or (field == "duration_ms" and fact["outcome"] not in {"succeeded", "failed"}):
                continue
            row[total] += fact[field]
            row[count] += 1
    return groups.items()


def summarize(rows: Iterable[dict]) -> dict:
    total = dict.fromkeys(COUNTERS, 0)
    for row in rows:
        for key in total:
            total[key] += row[key]
    count = total["request_count"]
    result = {key: total[key] for key in ("request_count", "error_count", "error_eligible_count")}
    eligible = total["error_eligible_count"]
    result["error_rate"] = total["error_count"] / eligible if eligible else None
    for field in TOKEN_FIELDS:
        known = total[f"{field}_known_count"]
        result[field] = {
            "value": str(total[f"{field}_sum"]) if known or not count else None,
            "known_count": known, "eligible_count": count,
            "coverage_rate": known / count if count else None,
        }
    for field, (value, samples) in SAMPLE_FIELDS.items():
        result[f"avg_{field}"] = total[value] / total[samples] if total[samples] else None
    return result


def accumulate_model_views(documents: Iterable[dict]) -> Iterable[tuple[str, dict]]:
    """Derive both daily views from the same pass over the confirmed snapshot."""
    usage_rows = {}
    yield from accumulate_model(documents, usage_rows=usage_rows)
    yield from usage_rows.items()


MODEL_MONITORING = MonitoringKind(
    fact_model=ModelFact,
    aggregate=accumulate_model_views,
    projection_kinds=(PROJECTION,),
    fact_fields={"model_id": "integer", "model_type": "keyword", "error_category": "keyword",
                 **dict.fromkeys(("initiator_source", "initiator_user_id", "initiator_source_id"), "keyword"),
                 "trace_id": "keyword", "span_id": "keyword",
                 **dict.fromkeys((*TOKEN_FIELDS, "ttft_ms"), "long"), "generation_rate": "double"},
    daily_fields={"model_id": "integer", "model_type": "keyword", "has_agent_run": "boolean",
                  **dict.fromkeys(("initiator_source", "initiator_user_id", "initiator_source_id"), "keyword"),
                  **dict.fromkeys(COUNTERS + USAGE_COUNTERS, "long"), "generation_rate_sum": "double"},
)


def accumulate_skill(documents: Iterable[dict]) -> Iterable[tuple[str, dict]]:
    """Accumulate one usage row per Skill/run identity."""
    groups: dict[str, dict] = {}
    dimensions_fields = (
        "tenant_id", "fact_kind", "statistic_date", "group_snapshot_state", "group_key",
        "initiator_group_ids", "skill_id", "skill_name", "agent_id",
    )
    for fact in documents:
        dimensions = {field: fact.get(field) for field in dimensions_fields if field in fact}
        key = stable_key(*(dimensions.get(field) for field in dimensions_fields))
        if key not in groups:
            groups[key] = {**dimensions, "usage_count": 0}
        groups[key]["usage_count"] += 1
    return groups.items()


SKILL_MONITORING = MonitoringKind(
    fact_model=SkillFact,
    aggregate=accumulate_skill,
    fact_fields={"skill_id": "keyword", "skill_name": "keyword", "triggered_at": "date",
                 "trigger_kind": "keyword"},
    daily_fields={"skill_id": "keyword", "skill_name": "keyword", "agent_id": "integer",
                  "usage_count": "long"},
)
