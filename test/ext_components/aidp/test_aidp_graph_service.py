# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise triple operations through the shared HTTP client."""

from unittest.mock import MagicMock

import httpx
import pytest
from contracts.errors.exceptions import AppException
from ext_components.aidp.services import aidp_client
from ext_components.aidp.services import aidp_graph_service as graph


ARGS = ("https://aidp.invalid", "fixture-key", "kb/1")
BASE = "/KnowledgeBase/Tenants/a%2Fb/KnowledgeBases/kb%2F1/"
TERM = {"source": {"term": "A"}, "relation": "uses", "target": {"term": "B"}}


@pytest.fixture
def transport(monkeypatch):
    http = MagicMock()
    factory = MagicMock(return_value=http)
    monkeypatch.setattr(aidp_client.http_client_manager, "get_sync_client", factory)
    monkeypatch.setattr(graph, "_resolve_tenant_id", lambda: "a/b")
    monkeypatch.setattr(aidp_client, "_current_aidp_accept_language", lambda: "zh-CN")
    return http.request, factory


def response(data, status=200):
    return httpx.Response(status, json=data, request=httpx.Request("POST", ARGS[0]))


class TestGraphPaths:
    @pytest.mark.parametrize("is_import,timeout", [(False, 30), (True, 300)])
    def test_add_uses_one_request_and_actual_count(self, transport, is_import, timeout):
        request, factory = transport
        request.return_value = response({"status": "success", "add_count": 0})
        result = graph.add_graph_triples_impl(*ARGS, "terminology", [TERM], is_import=is_import)
        assert result["added_count"] == 0
        assert factory.call_args.kwargs["timeout"] == timeout
        assert request.call_args.args == ("POST", ARGS[0] + BASE + "Triples/Add")
        assert request.call_args.kwargs["json"] == {"type": "terminology", "items": [TERM]}
        assert request.call_count == 1

    def test_delete_keeps_upstream_type_and_partial_count(self, transport):
        request, _ = transport
        request.return_value = response({"deleted_count": 1})
        items = [TERM, {**TERM, "relation": "missing"}]
        result = graph.delete_graph_triples_impl(*ARGS, items)
        assert result["deleted_count"] == 1
        assert request.call_args.args[1].endswith(BASE + "Triples/Delete")
        assert request.call_args.kwargs["json"] == {"type": "terminology", "items": items}
        request.return_value = response({"status": "success"})
        assert "deleted_count" not in graph.delete_graph_triples_impl(*ARGS, items)

    @pytest.mark.parametrize("action", ["edit", "reject"])
    def test_alias_change_is_one_batch(self, transport, action):
        request, _ = transport
        request.return_value = response({"status": "success", "action": action})
        items = [{"entity": "UPS", "standard": "Power"}]
        if action == "edit":
            items[0]["new_standard"] = "Backup"
        graph.update_graph_alias_mapping_impl(*ARGS, action, items)
        assert request.call_count == 1
        assert request.call_args.args[1].endswith(BASE + "Triples/AliasMappings")
        assert request.call_args.kwargs["json"] == {"action": action, "items": items}

    def test_write_timeout_is_not_replayed(self, transport):
        request, _ = transport
        request.side_effect = httpx.ReadTimeout("timed out")
        with pytest.raises(AppException) as caught:
            graph.add_graph_triples_impl(*ARGS, "terminology", [TERM], is_import=True)
        assert caught.value.details["reason"] == "triple_submission_timeout"
        assert request.call_count == 1

    @pytest.mark.parametrize("status,data", [
        (200, {"success": False, "error_code": 1600, "error_msg": "term missing"}),
        (400, {"error": {"code": 1600, "message": "term missing"}}),
        (503, {"error_code": 1600, "error_msg": "term missing"}),
    ])
    def test_provider_code_and_message_survive(self, transport, status, data):
        request, _ = transport
        request.return_value = response(data, status)
        with pytest.raises(AppException, match="term missing") as caught:
            graph.delete_graph_triples_impl(*ARGS, [TERM])
        assert caught.value.details["upstream_code"] == 1600
        assert request.call_count == 1


class TestTripleQueryAdapter:
    @pytest.mark.parametrize("group,filters", [
        ("ordinary", {"is_terminology": False}),
        ("terminology", {"is_terminology": True, "relation": {"ne": "alias_of"}}),
        ("mappings", {"relation": "alias_of"}),
    ])
    def test_one_page_and_shared_headers(self, transport, group, filters):
        request, factory = transport
        request.return_value = response({"success": True, "data": {"edges": [], "total_count": 40}})
        result = graph.query_graph_triples_impl(*ARGS, page=3, page_size=20, group=group)
        assert result[group] == [] and result["total_edge_count"] == 40 and not result["has_more"]
        assert request.call_count == 1 and factory.call_args.kwargs["timeout"] == 30
        assert request.call_args.args == ("POST", ARGS[0] + BASE + "KnowledgeGraph/Edges")
        assert request.call_args.kwargs["headers"]["Accept-Language"] == "zh-CN"
        assert request.call_args.kwargs["json"] == {
            "edge_limit_begin": 40, "edge_limit_count": 20, "contains_count": True, "relation_filter": filters,
        }

    def test_only_read_retries_transient_status(self, transport, monkeypatch):
        request, _ = transport
        monkeypatch.setattr(aidp_client.time, "sleep", lambda _: None)
        request.side_effect = [response({}, 503), response({"edges": []})]
        assert graph.query_graph_triples_impl(*ARGS, group="ordinary")["total_edge_count"] == 0
        assert request.call_count == 2

    def test_validation_error_keeps_field_and_reason(self, transport):
        request, _ = transport
        request.return_value = response(
            {"detail": [{"loc": ["body", "relation_filter"], "msg": "invalid value", "input": "private"}]}, 422,
        )
        with pytest.raises(AppException) as caught:
            graph.query_graph_triples_impl(*ARGS, group="ordinary")
        assert caught.value.details["upstream_reason"] == "body.relation_filter: invalid value"

    def test_string_validation_detail_survives(self, transport):
        transport[0].return_value = response({"detail": "invalid edge offset"}, 422)
        with pytest.raises(AppException) as caught:
            graph.query_graph_triples_impl(*ARGS, group="ordinary")
        assert caught.value.details["upstream_reason"] == "invalid edge offset"

    @pytest.mark.parametrize("data", [{}, {"data": None}, {"edges": None}, {"edges": [{}]}, {"success": False, "edges": []}])
    def test_malformed_result_is_not_empty_success(self, transport, data):
        transport[0].return_value = response(data)
        with pytest.raises(AppException):
            graph.query_graph_triples_impl(*ARGS, group="ordinary")

    def test_overflow_fails_before_http(self, transport):
        with pytest.raises(AppException, match="100000"):
            graph.query_graph_triples_impl(*ARGS, page=102, page_size=1000, group="ordinary")
        transport[0].assert_not_called()


class TestAliasMappingQuery:
    def test_entity_search_projects_mapping_and_pages_with_offset_limit(self, transport):
        request, _ = transport
        request.return_value = response({
            "mappings": [{"entity": "UPS", "standard": "不间断电源", "score": 0.8, "chunks": []}],
            "total": 25,
        })
        result = graph.query_graph_alias_mappings_impl(*ARGS, " UPS ", page=2, page_size=10)
        assert request.call_count == 1
        assert request.call_args.args == ("POST", ARGS[0] + BASE + "Triples/AliasMappings/Query")
        assert request.call_args.kwargs["json"] == {"entity": "UPS", "offset": 10, "limit": 10}
        assert result == {
            "terminology": [], "ordinary": [],
            "mappings": [{
                "edge_id": "UPS__alias_of__不间断电源", "relation": "alias_of",
                "entity": "UPS", "standard": "不间断电源", "standard_code": None,
                "group_id": None, "score": 0.8,
            }],
            "total_edge_count": 25, "has_more": True,
        }

    def test_empty_entity_result_falls_back_to_term(self, transport):
        request, _ = transport
        request.side_effect = [
            response({"mappings": [], "total": 0}),
            response({"mappings": [{"entity": "UPS", "standard": "Power", "score": 1}], "total": 1}),
        ]
        result = graph.query_graph_alias_mappings_impl(*ARGS, "Power")
        assert request.call_count == 2
        assert [call.kwargs["json"] for call in request.call_args_list] == [
            {"entity": "Power", "offset": 0, "limit": 20},
            {"term": "Power", "offset": 0, "limit": 20},
        ]
        assert result["mappings"][0]["edge_id"] == "UPS__alias_of__Power"
        assert result["total_edge_count"] == 1 and result["has_more"] is False

    def test_term_search_page_two_still_falls_back_when_entity_is_empty(self, transport):
        request, _ = transport
        request.side_effect = [
            response({"mappings": [], "total": 0}),
            response({"mappings": [], "total": 1}),
        ]
        result = graph.query_graph_alias_mappings_impl(*ARGS, "Power", page=2, page_size=20)
        assert [call.kwargs["json"] for call in request.call_args_list] == [
            {"entity": "Power", "offset": 20, "limit": 20},
            {"term": "Power", "offset": 20, "limit": 20},
        ]
        assert result["total_edge_count"] == 1 and result["has_more"] is False

    def test_entity_failure_still_tries_term_before_reporting_error(self, transport, monkeypatch):
        request, _ = transport
        monkeypatch.setattr(aidp_client.time, "sleep", lambda _: None)
        request.side_effect = [response({}, 500)] * 3 + [
            response({"mappings": [{"entity": "UPS", "standard": "Power", "score": 1}], "total": 1}),
        ]
        result = graph.query_graph_alias_mappings_impl(*ARGS, "Power")
        assert result["mappings"][0]["standard"] == "Power"
        assert [call.kwargs["json"] for call in request.call_args_list] == [
            {"entity": "Power", "offset": 0, "limit": 20},
        ] * 3 + [{"term": "Power", "offset": 0, "limit": 20}]

    def test_both_queries_failing_surfaces_error(self, transport):
        request, _ = transport
        request.return_value = response({"detail": "bad search"}, 400)
        with pytest.raises(AppException, match="bad search"):
            graph.query_graph_alias_mappings_impl(*ARGS, "UPS")
        assert [call.kwargs["json"] for call in request.call_args_list] == [
            {"entity": "UPS", "offset": 0, "limit": 20},
            {"term": "UPS", "offset": 0, "limit": 20},
        ]

    @pytest.mark.parametrize("keyword", ["", "   "])
    def test_empty_keyword_never_queries_upstream(self, transport, keyword):
        with pytest.raises(AppException):
            graph.query_graph_alias_mappings_impl(*ARGS, keyword)
        transport[0].assert_not_called()

    def test_offset_overflow_fails_before_http(self, transport):
        with pytest.raises(AppException, match="100000"):
            graph.query_graph_alias_mappings_impl(*ARGS, "UPS", page=102, page_size=1000)
        transport[0].assert_not_called()

    @pytest.mark.parametrize("item", ["not-a-record", None, 1])
    def test_non_object_mapping_record_is_rejected(self, transport, item):
        transport[0].return_value = response({"mappings": [item], "total": 1})
        with pytest.raises(AppException):
            graph.query_graph_alias_mappings_impl(*ARGS, "UPS")

    @pytest.mark.parametrize(("score", "expected"), [
        (True, None), ("0.8", None), (None, None), (0, 0), (1, 1),
    ])
    def test_mapping_score_keeps_only_numeric_values(self, transport, score, expected):
        transport[0].return_value = response({
            "mappings": [{"entity": "UPS", "standard": "Power", "score": score}],
            "total": 1,
        })
        result = graph.query_graph_alias_mappings_impl(*ARGS, "UPS")
        assert result["mappings"][0]["score"] == expected

    @pytest.mark.parametrize("total", [True, -1, "2", 1.5])
    def test_invalid_total_is_reported_as_unknown(self, transport, total):
        transport[0].return_value = response({"mappings": [], "total": total})
        result = graph.query_graph_alias_mappings_impl(*ARGS, "UPS")
        assert result["total_edge_count"] is None and result["has_more"] is False

    def test_entity_and_term_failures_prefer_entity_error(self, transport, monkeypatch):
        request, _ = transport
        monkeypatch.setattr(aidp_client.time, "sleep", lambda _: None)
        request.side_effect = [response({}, 500)] * 6
        with pytest.raises(AppException):
            graph.query_graph_alias_mappings_impl(*ARGS, "UPS")
        assert request.call_count == 6

    def test_entity_failure_with_empty_term_returns_empty(self, transport, monkeypatch):
        request, _ = transport
        monkeypatch.setattr(aidp_client.time, "sleep", lambda _: None)
        request.side_effect = [response({}, 500)] * 3 + [
            response({"mappings": [], "total": 0}),
        ]
        result = graph.query_graph_alias_mappings_impl(*ARGS, "UPS")
        assert result["mappings"] == [] and result["total_edge_count"] == 0

    def test_term_failure_surfaces_term_error_when_entity_succeeded(self, transport, monkeypatch):
        request, _ = transport
        monkeypatch.setattr(aidp_client.time, "sleep", lambda _: None)
        request.side_effect = [response({"mappings": [], "total": 0})] + [
            response({}, 500),
        ] * 3
        with pytest.raises(AppException):
            graph.query_graph_alias_mappings_impl(*ARGS, "UPS")
        assert request.call_count == 4

    @pytest.mark.parametrize("data", [
        {},
        {"mappings": None},
        {"mappings": [{}]},
        {"mappings": [{"entity": "UPS"}]},
    ])
    def test_malformed_result_is_not_empty_success(self, transport, data):
        transport[0].return_value = response(data)
        with pytest.raises(AppException):
            graph.query_graph_alias_mappings_impl(*ARGS, "UPS")
