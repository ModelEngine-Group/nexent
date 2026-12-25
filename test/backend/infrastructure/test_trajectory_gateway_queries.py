# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Query serialization and failure handling at the session-authenticated gateway."""

import json

import httpx
import pytest

# isort: split
from contracts.system.trajectory_queries import (
    DiagnosisHistoryQuery,
    RecordsQuery,
    StepSearchQuery,
)

from infrastructure.trajectory_index.gateway import gateway_queries


def test_gateway_passes_each_native_query_without_losing_zero_or_repeated_fields():
    received = []
    responses = [
        {
            "code": 0,
            "data": {
                "items": [],
                "total": 0,
                "page": 2,
                "page_size": 10,
                "summary": {},
                "as_of": "now",
                "extra_metric": 1,
            },
        },
        {"code": 0, "data": {"items": [], "next_cursor": "more"}},
        {
            "code": 0,
            "data": {
                "items": [],
                "snapshot_id": "s",
                "next_cursor": None,
                "coverage": "partial",
                "execution_count": 0,
                "step_count": 0,
                "dispatch_count": 0,
                "reply_count": 0,
                "unlinked_execution_count": 0,
            },
        },
        {"items": [], "total": 0},
    ]

    def answer(request):
        received.append(request)
        assert request.headers["Authorization"] == "session"
        return httpx.Response(200, json=responses[len(received) - 1])

    with httpx.Client(
        base_url="https://nexent.test", transport=httpx.MockTransport(answer), headers={"Authorization": "session"}
    ) as client:
        queries = gateway_queries(client)
        records = RecordsQuery(
            view="conversation",
            page=2,
            include_replies=True,
            has_comment=False,
            agent_id="7",
            agent_version_no=0,
            model=["a,b", "c+d"],
            status=["error", "success"],
        )
        assert queries.query(records) == responses[0]["data"]
        assert queries.query(RecordsQuery(facet="users", cursor="f")) == responses[1]["data"]
        op = StepSearchQuery(
            agent_id="7",
            agent_version_no=0,
            tool_name="lookup",
            started_from="2026-01-01T08:00+08:00",
            started_to="2026-01-01T09:00+08:00",
            cursor="s2",
        )
        assert queries.query(op) == responses[2]["data"]
        assert queries.query(DiagnosisHistoryQuery(offset=12, keyword="  a+b  ")) == responses[3]
        assert not client.is_closed

    assert [(r.method, r.url.path) for r in received] == [
        ("GET", "/api/trajectory/records"),
        ("GET", "/api/trajectory/records"),
        ("POST", "/api/trajectory/steps/search"),
        ("GET", "/api/attribution/history"),
    ]
    params = received[0].url.params
    assert params.get_list("model") == records.model and params.get_list("status") == records.status
    assert params["has_comment"] == "false" and params["agent_version_no"] == "0"
    assert received[1].url.params["cursor"] == "f"
    payload = json.loads(received[2].content)
    assert payload["started_from"] == "2026-01-01T00:00:00Z" and payload["agent_version_no"] == 0
    assert payload["cursor"] == "s2" and "snapshot_id" not in payload
    assert received[3].url.params["keyword"] == "a+b" and received[3].url.params["offset"] == "12"


@pytest.mark.parametrize(
    "request_model,body",
    [
        (RecordsQuery(), {"code": 1, "data": {"items": []}}),
        (RecordsQuery(facet="agents"), {"code": 0, "data": {"items": [], "total": 0}}),
        (RecordsQuery(), {"code": 0, "data": {"items": [], "total": 0}}),
        (DiagnosisHistoryQuery(), {"code": 0, "data": {"items": [], "total": 0}}),
        (DiagnosisHistoryQuery(), {"items": [], "total": "not-a-count"}),
        (DiagnosisHistoryQuery(), None),
    ],
)
def test_malformed_success_cannot_masquerade_as_an_empty_page(request_model, body):
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=body))
    with (
        httpx.Client(base_url="https://nexent.test", transport=transport) as client,
        pytest.raises(ValueError, match="Invalid trajectory query response"),
    ):
        gateway_queries(client).query(request_model)


@pytest.mark.parametrize("status", [302, 401, 403, 409, 422, 503])
def test_http_failures_are_not_retried_or_followed(status):
    calls = []

    def answer(request):
        calls.append(request)
        return httpx.Response(status, headers={"Location": "/other"}, json={"detail": {"code": "denied"}})

    with (
        httpx.Client(
            base_url="https://nexent.test", transport=httpx.MockTransport(answer), follow_redirects=True
        ) as client,
        pytest.raises(httpx.HTTPStatusError) as exc,
    ):
        gateway_queries(client).query(DiagnosisHistoryQuery())
    assert exc.value.response.status_code == status and len(calls) == 1
