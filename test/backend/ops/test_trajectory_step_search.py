# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Validation, authorization and snapshot semantics of the metadata-only search."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from contracts.errors.trajectory import QueryError
from contracts.system.trajectory import StepSearchQuery
from ops.services.trajectory.access import Actor
from ops.services.trajectory.primitives import ReferenceStore
from ops.services.trajectory.step_search import search_steps
from pydantic import ValidationError

QUERY = {
    "agent_id": "42",
    "tool_name": "lookup",
    "started_from": "2026-10-01T00:00:00Z",
    "started_to": "2026-11-01T00:00:00Z",
    "page_size": 1,
}
ACTOR = Actor("owner", "tenant", "OPS")


def query(**changes):
    return StepSearchQuery.model_validate({**QUERY, **changes})


@pytest.mark.parametrize(
    "changes",
    [
        {"agent_id": "0"},
        {"agent_id": 42},
        {"tool_name": "  "},
        {"tool_name": "x" * 257},
        {"agent_version_no": -1},
        {"agent_version_no": False},
        {"started_to": QUERY["started_from"]},
        {"started_to": "2026-09-01T00:00:00Z"},
        {"started_from": "2026-10-01"},
        {"page_size": 0},
        {"page_size": 101},
        {"behavior": "maybe"},
        {"include_body": True},
        {"cursor": "c", "snapshot_id": "s"},
    ],
)
def test_step_search_rejects_invalid_or_ambiguous_filters(changes):
    with pytest.raises(ValidationError):
        query(**changes)


def test_step_search_keeps_draft_and_normalizes_offsets():
    actual = query(agent_version_no=0, started_from="2026-10-01T08:00:00+08:00", page_size=100)
    assert actual.agent_version_no == 0 and actual.started_from == datetime(2026, 10, 1, tzinfo=UTC)


@pytest.fixture
def service(mocker):
    catalog = Mock()
    catalog.tenants.return_value = ["tenant"]
    catalog.actor_active.return_value = True
    mocker.patch("ops.services.trajectory.step_search.check_sources")
    fetch = mocker.patch("ops.services.trajectory.step_search.search_page")
    fetch.return_value = {
        "items": [{"trajectory_id": "t"}],
        "execution_count": 2,
        "reply_count": 1,
        "unlinked_execution_count": 0,
        "coverage": "complete",
        "revision": "r1",
    }
    return SimpleNamespace(catalog=catalog, references=ReferenceStore(), max_candidates=100, fetch=fetch)


def test_opaque_cursor_binds_query_identity_and_source_revision(service):
    first = search_steps(service, ACTOR, query())
    assert "revision" not in first and first["snapshot_id"] and first["next_cursor"]
    cursor = first["next_cursor"]
    for actor, changes in [(Actor("other", "tenant", "OPS"), {}), (ACTOR, {"agent_version_no": 0})]:
        with pytest.raises(QueryError) as exc:
            search_steps(service, actor, query(cursor=cursor, **changes))
        assert exc.value.status == 409
    assert service.fetch.call_count == 1
    last = search_steps(service, ACTOR, query(cursor=cursor))
    assert last["next_cursor"] is None and last["snapshot_id"] == first["snapshot_id"]
    service.fetch.return_value["revision"] = "changed"
    for field, value in (("cursor", cursor), ("snapshot_id", first["snapshot_id"])):
        with pytest.raises(QueryError) as exc:
            search_steps(service, ACTOR, query(**{field: value}))
        assert exc.value.status == 409


def test_disabled_search_never_queries_the_index(service, monkeypatch):
    from contracts.constants import environment

    monkeypatch.setattr(environment, "TRAJECTORY_STEP_SEARCH_ENABLED", False)
    with pytest.raises(QueryError) as exc:
        search_steps(service, ACTOR, query())
    assert exc.value.status == 503
    service.fetch.assert_not_called()


def test_step_search_no_cross_tenant_or_revoked_page(service):
    with pytest.raises(QueryError) as exc:
        search_steps(service, Actor("admin", "tenant", "SU"), query(tenant_id="other"))
    assert exc.value.status == 404
    service.fetch.assert_not_called()
    service.catalog.actor_active.side_effect = [True, False]
    with pytest.raises(QueryError) as exc:
        search_steps(service, ACTOR, query())
    assert exc.value.status == 403
    assert not service.references.cache.entries
