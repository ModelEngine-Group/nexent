# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Publish and read daily aggregates of completed chat turn compaction."""

from collections.abc import Iterable

from infrastructure.monitoring.contracts import stable_key
from infrastructure.monitoring.facts import CompactionFact
from ops.monitoring.contracts import MonitoringKind
from ops.monitoring.query import _publication_status, _read_published_rows, agent_catalog_tenants, group_scope_ids


COUNTERS = ("known_turn_count", "compressed_turn_count", "applied_count", "savings_sample_count",
            "compaction_before_tokens_sum", "compaction_after_tokens_sum")
DIMENSIONS = ("tenant_id", "fact_kind", "statistic_date", "agent_id")


def accumulate_compaction(documents: Iterable[dict]) -> Iterable[tuple[str, dict]]:
    rows: dict[str, dict] = {}
    for fact in documents:
        dimensions = {key: fact[key] for key in DIMENSIONS}
        key = stable_key(*dimensions.values())
        if key not in rows:
            rows[key] = {**dimensions, **dict.fromkeys(COUNTERS, 0)}
        row = rows[key]
        count = fact["applied_count"]
        row["known_turn_count"] += 1
        row["compressed_turn_count"] += int(count > 0)
        row["applied_count"] += count
        if fact.get("before_tokens") is not None:
            row["savings_sample_count"] += 1
            row["compaction_before_tokens_sum"] += fact["before_tokens"]
            row["compaction_after_tokens_sum"] += fact["after_tokens"]
    return rows.items()


def summarize_compaction(rows: Iterable[dict]) -> dict:
    known = compressed = applied = samples = before = after = 0
    for row in rows:
        known += row["known_turn_count"]
        compressed += row["compressed_turn_count"]
        applied += row["applied_count"]
        samples += row.get("savings_sample_count", 0)
        before += row.get("compaction_before_tokens_sum", 0)
        after += row.get("compaction_after_tokens_sum", 0)
    return {
        "known_turn_count": known,
        "compressed_turn_count": compressed if known else None,
        "applied_count": applied if known else None,
        "compressed_turn_rate": compressed / known if known else None,
        "savings_sample_count": samples,
        "token_savings_amount": str(before - after) if samples else None,
        "token_savings_rate": (before - after) / before if before else None,
    }


COMPACTION_MONITORING = MonitoringKind(
    fact_model=CompactionFact,
    aggregate=accumulate_compaction,
    fact_fields=dict.fromkeys(("applied_count", "before_tokens", "after_tokens"), "long"),
    daily_fields=dict.fromkeys(COUNTERS, "long"),
)


def read_compaction(service, *, tenant, start, end, agent_id=None, resource_group=None):
    kind = "compaction"
    agent_ids = group_scope_ids(tenant, "agent", resource_group)
    rows, states, published = _read_published_rows(
        service, tenant=tenant, kind=kind, start=start, end=end, agent_id=agent_id,
        resource_scope=("agent_id", agent_ids) if agent_ids is not None else None,
    )
    tenants = {tenant} if tenant is not None else agent_catalog_tenants(agent_id) if published else set()
    status = _publication_status(
        service, kind=kind, start=start, end=end, tenants=tenants, states=states, published=published,
        write_failed=service.store.has_failed_batches(tenant, kind, start, end),
    )
    return {
        "data": {**summarize_compaction(rows), "sample_dates": sorted({row["statistic_date"] for row in rows})},
        **status,
    }
