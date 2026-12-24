# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Authorize step searches and issue opaque, revision-bound continuations."""

import json
from datetime import UTC, datetime

from contracts.constants import environment as config
from contracts.errors.trajectory import QueryError
from contracts.system.trajectory import StepSearchQuery
from ops.db.trajectory.step_search import check_sources, search_page

from .access import Actor, authorize
from .primitives import fingerprint


def _resolve(references, token, kind, bindings):
    try:
        return references.resolve(token, kind, **bindings)
    except QueryError as error:
        if error.code != "invalid_reference":
            raise
        raise QueryError("snapshot_reset", 409) from error


def search_steps(service, actor: Actor, query: StepSearchQuery):
    """A new page never trusts a cached grant, a client-supplied owner or an earlier result."""
    if query.tenant_id is not None and query.tenant_id != actor.tenant_id:
        raise QueryError("trajectory_not_found", 404)
    authorize(service.catalog, actor, actor.tenant_id)
    if not config.TRAJECTORY_STEP_SEARCH_ENABLED:
        raise QueryError("query_unavailable", 503)
    filters = query.model_dump(mode="json", exclude={"cursor", "snapshot_id"})
    binding = {"actor": actor.binding, "filters": fingerprint(filters)}
    offset, snapshot_id = 0, query.snapshot_id
    if query.cursor:
        cursor = _resolve(service.references, query.cursor, "step-page", binding)
        offset, snapshot_id = cursor["offset"], cursor["snapshot_id"]
    previous = _resolve(service.references, snapshot_id, "step-snapshot", binding) if snapshot_id else None
    cutoff = datetime.fromisoformat(previous["cutoff"]) if previous else datetime.now(UTC)
    page = search_page(actor.tenant_id, query, cutoff, offset, service.max_candidates)
    authorize(service.catalog, actor, actor.tenant_id)
    check_sources(actor.tenant_id, cutoff, page["revision"])
    revision = fingerprint(page["revision"])
    result = {key: value for key, value in page.items() if key != "revision"}
    if previous and revision != previous["revision"]:
        raise QueryError("snapshot_reset", 409)
    if len(json.dumps(result, ensure_ascii=False).encode()) > 2 * 1024 * 1024:
        raise QueryError("record_page_budget_exceeded", 503)
    if snapshot_id is None:
        snapshot_id = service.references.issue(
            "step-snapshot", dict(binding, cutoff=cutoff.isoformat(), revision=revision)
        )
    after = offset + len(result["items"])
    next_cursor = None
    if after < result["execution_count"]:
        next_cursor = service.references.issue("step-page", dict(binding, snapshot_id=snapshot_id, offset=after))
    return dict(result, snapshot_id=snapshot_id, next_cursor=next_cursor)
