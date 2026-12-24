# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read current bounded PG results independently of the metric snapshots."""

import json
from datetime import UTC, datetime

from permission.authorization.roles import is_super_admin
from .access import authorize
from .primitives import QueryError, fingerprint
from .versions import apply_builtin_versions


def records(
    service,
    actor,
    filters,
    *,
    view="execution",
    page=1,
    page_size=10,
    sort_by="started_at",
    sort_order="desc",
    all_items=False,
):
    if (
        view not in {"conversation", "execution"}
        or not 1 <= page_size <= 100
        or not 1 <= page <= 1_000_000
        or sort_by not in {"started_at", "duration_ms", "total_tokens"}
        or sort_order not in {"asc", "desc"}
    ):
        raise QueryError("invalid_parameters")
    tenants = authorize(service.catalog, actor, filters.get("tenant_id"))
    page_result = service.execution_catalog.list_records(
        tenants,
        filters,
        view=view,
        limit=service.max_candidates if all_items else page_size,
        offset=0 if all_items else (page - 1) * page_size,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    reply_data = {}
    if filters.get("include_replies"):
        items, total, reply_data = page_result
    else:
        items, total = page_result
    if all_items and total > service.max_candidates:
        raise QueryError("candidate_budget_exceeded", 503, retry_after=2)
    as_of = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    if items:
        page_tenants = sorted({item["tenant_id"] for item in items})
        names = service.catalog.names(page_tenants)
        ids = {item["root_agent_id"] for item in items if item.get("root_agent_id")}
        agents = service.catalog.agent_names(page_tenants, ids)
        deleted_agents = service.catalog.agent_deleted(page_tenants, ids)
        if not isinstance(deleted_agents, (set, frozenset)):
            deleted_agents = set()
        for item in items:
            item["tenant_name"] = names.get(item["tenant_id"])
            agent_id = item.get("root_agent_id")
            name = agents.get((item["tenant_id"], agent_id))
            item["root_agent_name"] = name if name != agent_id else None
            item["root_agent_deleted"] = (item["tenant_id"], agent_id) in deleted_agents
        apply_builtin_versions(service.catalog, page_tenants, items)
        service.execution_catalog.validate(page_tenants, items)
    summary = service.execution_catalog.statistics(
        tenants, global_scope=is_super_admin(actor.role) and not filters.get("tenant_id")
    )
    if authorize(service.catalog, actor, filters.get("tenant_id")) != tenants:
        raise QueryError("snapshot_reset", 409)
    result = {
        "as_of": as_of,
        "total": total,
        **reply_data,
        "page": page,
        "page_size": page_size,
        "summary": summary,
        "items": [{k: v for k, v in item.items() if not k.startswith("_")} for item in items],
    }
    if len(json.dumps(result, ensure_ascii=False).encode()) > 2 * 1024 * 1024:
        raise QueryError("record_page_budget_exceeded", 503, retry_after=2)
    return result


def facets(service, actor, filters, facet, *, search="", cursor=None, limit=20):
    if (
        facet not in {"tenants", "users", "agents", "conversations", "models"}
        or not 1 <= limit <= 100
    ):
        raise QueryError("invalid_facet")
    tenants = authorize(service.catalog, actor, filters.get("tenant_id"))
    binding = {
        "actor": actor.binding,
        "facet": facet,
        "filters": fingerprint(filters),
        "search": search.strip().casefold(),
    }
    state = (
        service.references.resolve(cursor, "facet", **binding) if cursor else binding
    )
    if facet == "tenants":
        names = service.catalog.names(tenants)
        options = [{"id": i, "name": names.get(i), "tenant_id": i} for i in tenants]
        options = [
            i
            for i in options
            if not search or search.casefold() in (i["name"] or "").casefold()
        ]
        options.sort(key=lambda i: (i["tenant_id"], i["id"]))
        options = [
            i
            for i in options
            if not state.get("after")
            or (i["tenant_id"], i["id"]) > tuple(state["after"])
        ]
    elif facet == "users":
        options = service.catalog.user_page(
            tenants, binding["search"], state.get("after"), limit
        )
        names = service.catalog.names(tenants)
        for item in options:
            item["tenant_name"] = names.get(item["tenant_id"])
    else:
        options = service.execution_catalog.facets(
            tenants, filters, facet, binding["search"], state.get("after"), limit
        )
        if facet == "agents":
            names = service.catalog.agent_names(tenants, {i["id"] for i in options})
            for item in options:
                item["name"] = names.get((item["tenant_id"], item["id"]))
    authorize(service.catalog, actor, filters.get("tenant_id"))
    return {
        "items": options[:limit],
        "next_cursor": service.references.issue(
            "facet",
            {
                **binding,
                "after": [options[limit - 1]["tenant_id"], options[limit - 1]["id"]],
            },
        )
        if len(options) > limit
        else None,
    }
