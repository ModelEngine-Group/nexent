# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the monitoring metric routes and their error mapping."""

from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ops.api.monitoring import routes as monitoring


DAY = date(2026, 12, 15)
PARAMS = {"start_date": DAY.isoformat(), "end_date": DAY.isoformat(), "tenant_id": "tenant"}
PREFIX = "/ops/v1/monitoring"
STATUS = {"coverage_state": "covered"}
SAMPLE = {"sample_count": 1, "p50": 12, "p95": 12, "p99": 12}


@pytest.fixture
def client(mocker):
    app = FastAPI()
    app.include_router(monitoring.ops_router)
    app.state.monitoring = object()
    app.dependency_overrides[monitoring.ops_principal] = lambda: monitoring.OpsPrincipal(
        kind="session", user=SimpleNamespace(tenant_id="tenant"),
    )
    mocker.patch.object(monitoring, "operations_scope", side_effect=lambda user, tenant, _: tenant or user.tenant_id)
    mocker.patch.object(monitoring, "filter_tenant_group_ids", side_effect=lambda ids, _: [i for i in ids if i == 2])
    with TestClient(app) as test_client:
        yield test_client


def test_latency_routes_group_and_resource_to_the_query(client, mocker):
    read = mocker.patch.object(
        monitoring, "read_latency_percentiles", return_value={"summary": SAMPLE, "days": []},
    )
    response = client.get(PREFIX + "/latency-percentiles", params={
        **PARAMS, "metric": "agent_duration", "agent_id": 7, "resource_group": "2",
    })
    assert response.status_code == 200
    assert response.json() == {"data": {"summary": SAMPLE, "days": []}}
    read.assert_called_once_with(
        client.app.state.monitoring, metric="agent_duration", tenant="tenant", start=DAY, end=DAY, resource_group=2,
        agent_id=7, model_id=None, server_id=None, server_type=None, tool_name=None,
    )


@pytest.mark.parametrize(("metric", "filters", "status"), [
    ("model_duration", {"agent_id": 7}, 422),
    ("agent_ttft", {"model_id": 7}, 422),
    ("agent_duration", {"server_id": 7}, 422),
    ("model_ttft", {"resource_group": "ungrouped"}, 422),
    ("agent_duration", {"resource_group": "3"}, 404),
    ("agent_duration", {"resource_group": "2147483648"}, 422),
])
def test_latency_rejects_invalid_resource_scope(client, mocker, metric, filters, status):
    read = mocker.patch.object(monitoring, "read_latency_percentiles")
    result = client.get(PREFIX + "/latency-percentiles", params={**PARAMS, "metric": metric, **filters})
    assert result.status_code == status
    read.assert_not_called()


@pytest.mark.parametrize(("path", "reader", "filters"), [
    ("/latency-percentiles", "read_latency_percentiles", {"metric": "mcp_duration"}),
    ("/token-usage/summary", "read_token_usage", {}),
    ("/token-usage/users", "read_named_token_usage", {}),
    ("/compaction/summary", "read_compaction", {}),
])
def test_monitoring_routes_report_store_errors_and_disabled_state(client, mocker, path, reader, filters):
    read = mocker.patch.object(monitoring, reader, side_effect=TimeoutError("private external error"))
    result = client.get(PREFIX + path, params={**PARAMS, **filters})
    assert result.status_code == 503
    assert "temporarily unavailable" in result.json()["detail"]
    assert "private external error" not in result.text
    read.assert_called_once()
    read.reset_mock()
    client.app.state.monitoring = None
    assert client.get(PREFIX + path, params={**PARAMS, **filters}).status_code == 503
    read.assert_not_called()


def test_named_token_routes_forward_search_and_session_type(client, mocker):
    read = mocker.patch.object(
        monitoring, "read_named_token_usage", return_value={"data": {"items": [], "total": 0}, **STATUS},
    )
    extract = mocker.patch.object(monitoring, "extract_session_id_from_authorization", return_value="cas-session")
    mocker.patch.object(monitoring, "is_local_session_id", return_value=False)
    result = client.get(PREFIX + "/token-usage/users", params={
        **PARAMS, "resource_group": "ungrouped", "search": "Ada", "page": 3, "page_size": 2,
    }, headers={"Authorization": "Bearer session"})
    assert result.json() == {"data": {"items": [], "total": 0}, **STATUS}
    read.assert_called_once_with(
        client.app.state.monitoring, tenant="tenant", start=DAY, end=DAY, group="ungrouped",
        cas_viewer=True, search="Ada", page=3, page_size=2,
    )
    extract.assert_called_once_with("Bearer session")

    extract.return_value = "local-session"
    monitoring.is_local_session_id.return_value = True
    read.return_value = {"data": {"user_id": "ada", "username": "Ada"}, **STATUS}
    assert client.get(PREFIX + "/token-usage/users/ada", params=PARAMS).json()["data"]["user_id"] == "ada"
    assert read.call_args.kwargs == {
        "tenant": "tenant", "start": DAY, "end": DAY, "group": None, "cas_viewer": False, "user_id": "ada",
    }


def test_named_token_detail_guard_preserves_not_found_and_invalid_id(client, mocker):
    read = mocker.patch.object(monitoring, "read_named_token_usage", return_value=None)
    assert client.get(PREFIX + "/token-usage/users/absent", params=PARAMS).status_code == 404
    assert read.call_args.kwargs["cas_viewer"] is False
    read.reset_mock()
    assert client.get(PREFIX + "/token-usage/users/" + "x" * 101, params=PARAMS).status_code == 422
    read.assert_not_called()


def test_named_token_requires_a_session(client, mocker):
    client.app.dependency_overrides[monitoring.ops_principal] = lambda: monitoring.OpsPrincipal(kind="api_key")
    read = mocker.patch.object(monitoring, "read_named_token_usage")
    assert client.get(PREFIX + "/token-usage/users", params=PARAMS).status_code == 403
    read.assert_not_called()


def test_token_summary_and_compaction_scope(client, mocker):
    usage = mocker.patch.object(monitoring, "read_token_usage", return_value={"data": {"total_tokens": "5"}})
    compression = mocker.patch.object(monitoring, "read_compaction", return_value={"data": {"applied_count": 2}})
    assert client.get(PREFIX + "/token-usage/summary", params=PARAMS).json()["data"]["total_tokens"] == "5"
    usage.assert_called_once_with(client.app.state.monitoring, tenant="tenant", start=DAY, end=DAY)
    assert client.get(PREFIX + "/compaction/summary", params={**PARAMS, "group_ids": [2]}).status_code == 422
    compression.assert_not_called()
    result = client.get(PREFIX + "/compaction/summary", params={
        **PARAMS, "agent_id": 8, "resource_group": "2",
    })
    assert result.json()["data"]["applied_count"] == 2
    compression.assert_called_once_with(
        client.app.state.monitoring, tenant="tenant", start=DAY, end=DAY, agent_id=8, resource_group=2,
    )


def test_agent_list_queries_only_the_visible_page_and_survives_search_failure(client, mocker):
    items = [
        {"tenant_id": "tenant", "agent_id": agent_id, "name": name, "metrics": {"execution_count": agent_id}}
        for agent_id, name in [(1, "Ada"), (2, "Bea")]
    ]
    mocker.patch.object(monitoring, "_read_agent_views", return_value=(items, 2, [], STATUS))
    read = mocker.patch.object(monitoring, "read_page_latency", return_value=[
        {**items[1], "latency_percentiles": SAMPLE},
    ])
    filters = {**PARAMS, "page_size": 1, "latency_metric": "agent_ttft", "group_ids": [3, 5]}
    result = client.get(PREFIX + "/agents", params=filters)
    assert result.json()["data"] == {
        "items": [{**items[1], "latency_percentiles": SAMPLE}], "total": 2, "current_agent_count": 2,
    }
    read.assert_called_once_with(
        client.app.state.monitoring, metric="agent_ttft", tenant="tenant", start=DAY, end=DAY,
        rows=[items[1]], resource_group=None, groups=[3, 5],
    )
    read.side_effect = TimeoutError
    failed = client.get(PREFIX + "/agents", params=filters)
    assert failed.json()["data"]["items"] == [{**items[1], "latency_percentiles": None}]
    read.reset_mock()
    empty = client.get(PREFIX + "/agents", params={**filters, "page": 3})
    assert empty.json()["data"]["items"] == []
    read.assert_not_called()
