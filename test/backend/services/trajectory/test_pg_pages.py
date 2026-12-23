# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Fresh database-backed pages and facet cursors enforce bounds and trusted scopes."""

from contextlib import nullcontext
from unittest.mock import Mock, call

import pytest
from ops.db.trajectory.queries import ExecutionCatalog
from ops.services.trajectory.access import Actor
from ops.services.trajectory.pg_collection import facets, records
from ops.services.trajectory.primitives import QueryError, ReferenceStore

ACTOR = Actor("admin", "t", "OPS")


@pytest.fixture
def service():
    instance = Mock(max_candidates=100)
    instance.references = ReferenceStore()
    instance.catalog.actor_active.return_value = True
    instance.catalog.tenants.return_value = ["t", "v"]
    instance.catalog.names.return_value = {"t": "Tenant", "v": "Second"}
    instance.catalog.agent_names.return_value = {("t", "7"): "7", ("t", "8"): "Agent"}
    instance.catalog.builtin_agent_ids.return_value = set()
    instance.execution_catalog.statistics.return_value = {"complete": True}
    rows = [
        {
            "tenant_id": "t",
            "user_id": "u",
            "conversation_id": str(i),
            "root_agent_id": agent,
            "usage": {"total": tokens},
            "_runs": [],
        }
        for i, agent, tokens in ((1, "7", None), (2, "8", 20), (3, None, 10))
    ]
    instance.execution_catalog.list_records.return_value = rows, len(rows), 3
    return instance


@pytest.mark.parametrize("count,stale", [(12001, 1), (0, 10), (3, None)])
def test_scope_count_comes_from_current_page_query_even_without_metrics(service, mocker, count, stale):
    session = Mock()
    session.execute.return_value.mappings.return_value.all.return_value = [
        {"trajectory_id": None, "total": 0, "conversation_count": count},
    ]
    mocker.patch("ops.db.trajectory.queries._session", side_effect=lambda: nullcontext(session))
    service.execution_catalog = ExecutionCatalog()
    service.catalog.tenants.return_value = ["t"]
    snapshot = {"conversation_count": stale, "complete": stale is not None, "computed_at": None}
    mocker.patch.object(service.execution_catalog, "statistics", return_value=snapshot)

    result = records(service, ACTOR, {"model": "absent"}, view="conversation", page=20)

    assert result["items"] == [] and result["total"] == 0
    assert result["summary"] == {**snapshot, "conversation_count": count}
    assert snapshot["conversation_count"] == stale
    session.execute.assert_called_once()
    statement, params = session.execute.call_args.args
    assert "DISTINCT ON (conversation_id)" in str(statement)
    assert "count(*) FROM authorized" in str(statement)
    assert params["tenants"] == ["t"]


def test_database_order_is_used_without_resorting_or_leaking_private_fields(service):
    catalog = service.execution_catalog
    (unknown, highest, lowest), total, count = catalog.list_records.return_value
    catalog.list_records.return_value = [lowest, highest, unknown], total, count
    result = records(
        service, ACTOR, {}, sort_by="total_tokens", sort_order="asc", all_items=True
    )
    assert [i["conversation_id"] for i in result["items"]] == ["3", "2", "1"]
    assert result["items"][2]["root_agent_name"] is None
    assert result["items"][1]["root_agent_name"] == "Agent"
    assert all("_runs" not in i for i in result["items"])
    assert "query_id" not in result


def test_pg_records_flag_deleted_root_agents_and_keep_names(service):
    service.catalog.agent_names.return_value = {("t", "7"): "7", ("t", "8"): "Deleted Agent"}
    service.catalog.agent_deleted.return_value = {("t", "8")}

    result = records(service, ACTOR, {}, all_items=True)

    by_conversation = {item["conversation_id"]: item for item in result["items"]}
    assert by_conversation["2"]["root_agent_name"] == "Deleted Agent"
    assert by_conversation["2"]["root_agent_deleted"] is True
    assert by_conversation["1"]["root_agent_deleted"] is False
    assert by_conversation["3"]["root_agent_deleted"] is False


def test_next_pg_page_enriches_and_validates_only_its_rows(service):
    catalog = service.execution_catalog
    service.references = Mock()
    (first_row, later_row, _), _, _ = catalog.list_records.return_value
    catalog.list_records.side_effect = [([first_row], 3, 9), ([later_row], 10_012, 10_020)]
    filters = {"model": "model", "status": "success"}

    first = records(service, ACTOR, filters, view="conversation", page_size=1)
    assert first["total"] == 3 and first["items"][0]["conversation_id"] == "1"
    assert first["as_of"] and "query_id" not in first

    second = records(service, ACTOR, filters, view="conversation", page_size=1, page=2)
    assert second["total"] == 10_012 and second["items"][0]["conversation_id"] == "2"
    assert first["summary"]["conversation_count"] == 9
    assert second["summary"]["conversation_count"] == 10_020
    assert second["as_of"] and "query_id" not in second
    assert catalog.list_records.call_args_list == [
        call(
            ["t", "v"], filters, view="conversation", limit=1, offset=offset,
            sort_by="started_at", sort_order="desc",
        )
        for offset in (0, 1)
    ]
    assert catalog.validate.call_args_list == [
        call(["t"], [row]) for row in (first_row, later_row)
    ]
    assert service.catalog.agent_names.call_args_list == [
        call(["t"], {"7"}), call(["t"], {"8"}),
    ]
    assert service.references.mock_calls == []


def test_page_beyond_results_keeps_total_without_row_enrichment(service):
    catalog = service.execution_catalog
    catalog.list_records.return_value = [], 23, 27

    result = records(service, ACTOR, {}, page_size=10, page=4)

    assert result["items"] == [] and result["total"] == 23
    assert result["page"] == 4 and result["page_size"] == 10
    assert catalog.list_records.call_args.kwargs["offset"] == 30
    assert result["summary"] == {"complete": True, "conversation_count": 27}
    service.catalog.names.assert_not_called()
    service.catalog.agent_names.assert_not_called()
    service.catalog.builtin_agent_ids.assert_not_called()
    catalog.validate.assert_not_called()


@pytest.mark.parametrize(
    "params",
    [
        {"view": "bad"},
        {"page": 0},
        {"page_size": 101},
        {"sort_by": "private"},
        {"sort_order": "bad"},
    ],
)
def test_invalid_page_parameters_never_query_database(service, params):
    with pytest.raises(QueryError, match="invalid_parameters"):
        records(service, ACTOR, {}, **params)
    service.execution_catalog.list_records.assert_not_called()


def test_response_size_is_bounded(service):
    rows, _, _ = service.execution_catalog.list_records.return_value
    rows[0]["conversation_title"] = (
        "x" * (2 * 1024 * 1024)
    )
    with pytest.raises(QueryError, match="record_page_budget_exceeded"):
        records(service, ACTOR, {}, all_items=True)


def test_all_items_keeps_candidate_bound(service):
    catalog = service.execution_catalog
    rows, _, _ = catalog.list_records.return_value
    catalog.list_records.return_value = rows, service.max_candidates + 1, 3

    with pytest.raises(QueryError, match="candidate_budget_exceeded"):
        records(service, ACTOR, {}, all_items=True)

    catalog.list_records.assert_called_once_with(
        ["t", "v"],
        {},
        view="execution",
        limit=service.max_candidates,
        offset=0,
        sort_by="started_at",
        sort_order="desc",
    )
    catalog.validate.assert_not_called()


def test_global_statistics_scope_is_rechecked_before_return(service):
    actor = Actor("admin", "", "SU")
    service.catalog.tenants.side_effect = [["t"], ["t", "v"]]
    with pytest.raises(QueryError, match="snapshot_reset"):
        records(service, actor, {})
    service.execution_catalog.statistics.assert_called_once_with(
        ["t"], global_scope=True
    )


@pytest.mark.parametrize("facet,limit", [("bad", 20), ("users", 0), ("users", 101)])
def test_invalid_facet_rejected_before_lookup(service, facet, limit):
    with pytest.raises(QueryError, match="invalid_facet"):
        facets(service, ACTOR, {}, facet, limit=limit)
    service.catalog.user_page.assert_not_called()


def test_tenant_facet_search_and_cursor_are_bound_to_scope(service):
    actor = Actor("admin", "", "SU")
    first = facets(service, actor, {}, "tenants", limit=1)
    assert first["items"] == [{"id": "t", "name": "Tenant", "tenant_id": "t"}]
    second = facets(service, actor, {}, "tenants", limit=1, cursor=first["next_cursor"])
    assert second["items"][0]["id"] == "v" and second["next_cursor"] is None
    assert (
        facets(service, actor, {}, "tenants", search="SECOND")["items"][0]["id"] == "v"
    )
    with pytest.raises(QueryError, match="invalid_reference"):
        facets(
            service, actor, {}, "tenants", search="changed", cursor=first["next_cursor"]
        )


@pytest.mark.parametrize("facet", ["users", "agents", "models", "conversations"])
def test_facets_enrich_only_the_appropriate_labels_and_continue_by_key(service, facet):
    options = [
        {"id": "7", "tenant_id": "t", "name": "name"},
        {"id": "8", "tenant_id": "t", "name": "other"},
    ]
    service.catalog.user_page.return_value = options
    service.execution_catalog.facets.return_value = options
    first = facets(service, ACTOR, {"agent_id": "7"}, facet, search=" Q ", limit=1)
    state = service.references.resolve(first["next_cursor"], "facet")
    assert state["after"] == ["t", "7"] and state["search"] == "q"
    if facet == "users":
        assert first["items"][0]["tenant_name"] == "Tenant"
        service.catalog.user_page.assert_called_once_with(["t", "v"], "q", None, 1)
    elif facet == "agents":
        assert first["items"][0]["name"] == "7"
    else:
        service.execution_catalog.facets.assert_called_once_with(
            ["t", "v"], {"agent_id": "7"}, facet, "q", None, 1
        )
