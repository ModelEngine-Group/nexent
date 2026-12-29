# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for the AIDP knowledge-graph adapter and route map."""
from __future__ import annotations

import importlib.util
import os
import sys
from types import ModuleType
from unittest.mock import MagicMock

import httpx
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../"))
BACKEND_ROOT = os.path.join(PROJECT_ROOT, "backend")
SERVICE_PATH = os.path.join(
    BACKEND_ROOT, "ext_components", "aidp", "services", "aidp_canvas_service.py"
)

if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)

from contracts.errors.codes import ErrorCode  # noqa: E402
from contracts.errors.exceptions import AppException  # noqa: E402


@pytest.fixture
def graph_module():
    """Load the graph service with only its transport collaborators stubbed."""
    original_modules = {}

    def register(name: str, module: ModuleType):
        if name in sys.modules:
            original_modules[name] = sys.modules[name]
        sys.modules[name] = module

    nexent_pkg = ModuleType("nexent")
    nexent_pkg.__path__ = []
    register("nexent", nexent_pkg)

    nexent_utils_pkg = ModuleType("nexent.utils")
    nexent_utils_pkg.__path__ = []
    register("nexent.utils", nexent_utils_pkg)

    http_client_mod = ModuleType("nexent.utils.http_client_manager")
    http_client_mod.http_client_manager = MagicMock()
    register("nexent.utils.http_client_manager", http_client_mod)

    service_stub = ModuleType("ext_components.aidp.services.aidp_service")
    service_stub._AIDP_READ_TIMEOUT_SECONDS = 30.0
    service_stub._raise_aidp_http_error = MagicMock()
    service_stub._request_with_retry = lambda request_fn, context: request_fn()
    service_stub._validate_params = lambda url, key: url.rstrip("/")
    service_stub._resolve_tenant_id = lambda tenant_id=None: "aidp"
    register("ext_components.aidp.services.aidp_service", service_stub)

    module_name = "ext_components.aidp.services.aidp_canvas_service"
    spec = importlib.util.spec_from_file_location(module_name, SERVICE_PATH)
    module = importlib.util.module_from_spec(spec)
    register(module_name, module)
    spec.loader.exec_module(module)

    try:
        yield module
    finally:
        for name in [
            module_name,
            "ext_components.aidp.services.aidp_service",
            "nexent.utils.http_client_manager",
            "nexent.utils",
            "nexent",
        ]:
            if name in original_modules:
                sys.modules[name] = original_modules[name]
            else:
                sys.modules.pop(name, None)


class TestGraphPaths:
    def test_operations_use_escaped_tenant_and_kb_paths(self):
        from ext_components.aidp.consts.aidp_graph_paths import (
            AIDP_GRAPH_PATHS,
            build_graph_request,
        )

        suffixes = {
            "statistics": "KnowledgeGraph/Statistics",
            "subgraph": "KnowledgeGraph/Subgraph",
            "nodes_query": "KnowledgeGraph/Nodes",
            "nodes_search_by_name": "KnowledgeGraph/EntityNodes",
            "edges_query": "KnowledgeGraph/Edges",
            "triples_add": "Triples/Add",
            "triples_delete": "Triples/Delete",
            "alias_mapping_update": "Triples/AliasMappings",
            "alias_mappings_query": "Triples/AliasMappings/Query",
        }
        assert AIDP_GRAPH_PATHS.keys() == suffixes.keys()
        for operation, suffix in suffixes.items():
            method, path = build_graph_request(operation, "a/b", "kb/with space")
            assert method == "POST"
            assert path == f"/KnowledgeBase/Tenants/a%2Fb/KnowledgeBases/kb%2Fwith%20space/{suffix}"

    def test_unknown_operation_fails_at_the_call_site(self):
        from ext_components.aidp.consts.aidp_graph_paths import (
            build_graph_request,
        )

        with pytest.raises(KeyError):
            build_graph_request("not-an-operation", "aidp", "kb-1")


class TestGraphEnvelope:
    def test_unwraps_data_on_success(self, graph_module):
        payload = {"success": True, "error_code": 0, "data": {"ok": 1}}
        assert graph_module._unwrap_graph_envelope(payload, "subgraph") == {"ok": 1}

    def test_raises_upstream_message_on_business_error(self, graph_module):
        payload = {
            "success": False,
            "error_code": 40007,
            "error_msg": "alias standard term does not exist",
            "data": None,
        }
        with pytest.raises(AppException) as exc:
            graph_module._unwrap_graph_envelope(payload, "triples_add")
        assert exc.value.error_code == ErrorCode.AIDP_SERVICE_ERROR
        assert "alias standard" in exc.value.message
        assert exc.value.details["upstream_error_code"] == 40007

    def test_nested_business_error_is_not_a_success(self, graph_module):
        with pytest.raises(AppException) as exc:
            graph_module._unwrap_graph_envelope({"error": {"code": 1600, "message": "Missing term"}}, "triples_add")
        assert exc.value.error_code == ErrorCode.AIDP_SERVICE_ERROR

    def test_non_object_payload_is_a_response_error(self, graph_module):
        with pytest.raises(AppException) as exc:
            graph_module._unwrap_graph_envelope([], "edges_query")
        assert exc.value.error_code == ErrorCode.AIDP_RESPONSE_ERROR


class TestGraphNormalization:
    def test_head_edge_tail_rows_become_nodes_and_edges(self, graph_module):
        payload = [
            {
                "head": {
                    "node_id": "entity:a",
                    "node_type": "entity",
                    "name": "A",
                    "description": "first",
                },
                "edge": {"edge_id": "e-1", "relation": "rel"},
                "tail": {
                    "node_id": "entity:b",
                    "node_type": "entity",
                    "name": "B",
                },
            }
        ]
        result = graph_module._normalize_graph_payload(payload)

        assert {node["id"] for node in result["nodes"]} == {"entity:a", "entity:b"}
        assert result["edges"] == [
            {
                "id": "e-1",
                "source": "entity:a",
                "target": "entity:b",
                "relation": "rel",
                "properties": {},
            }
        ]
        node_a = next(node for node in result["nodes"] if node["id"] == "entity:a")
        assert node_a["properties"]["description"] == "first"

    def test_nodes_and_edges_payload_keeps_full_node_attributes(self, graph_module):
        payload = {
            "nodes": [
                {"node_id": "n1", "node_type": "entity", "name": "A", "x": 1},
                {"node_id": "n2", "node_type": "event", "name": "B"},
            ],
            "edges": [
                {"source": "n1", "target": "n2", "relation": "rel", "weight": 2}
            ],
        }
        result = graph_module._normalize_graph_payload(payload)

        assert len(result["nodes"]) == 2
        assert result["edges"][0]["properties"] == {"weight": 2}

    def test_flat_edge_creates_stub_nodes(self, graph_module):
        result = graph_module._normalize_graph_payload(
            [{"source": "n1", "target": "n2", "relation": "rel"}]
        )
        assert {node["id"] for node in result["nodes"]} == {"n1", "n2"}
        assert result["edges"][0]["source"] == "n1"

    def test_statistics_aliases_are_normalized(self, graph_module):
        result = graph_module._normalize_statistics(
            {
                "total_node_count": "12",
                "total_edge_count": 7,
                "node_type_statistics": {"entity": "9", "event": 3},
                "relation_statistics": {"rel": 7},
            }
        )
        assert result == {
            "total_node_count": 12,
            "total_edge_count": 7,
            "node_statistics": {"entity": 9, "event": 3},
            "edge_statistics": {"rel": 7},
        }


class TestFixedGraphContract:
    def test_subgraph_timeout_is_not_retried(self, graph_module, monkeypatch):
        client = graph_module.http_client_manager.get_sync_client.return_value
        client.post.side_effect = httpx.ReadTimeout("subgraph timeout")
        retry = MagicMock(wraps=graph_module._request_with_retry)
        monkeypatch.setattr(graph_module, "_request_with_retry", retry)

        with pytest.raises(AppException) as exc:
            graph_module.get_graph_subgraph_impl("http://aidp", "key", "9", ["entity:a"])

        assert exc.value.error_code == ErrorCode.AIDP_CONNECTION_ERROR
        client.post.assert_called_once()
        retry.assert_not_called()

    def test_real_read_requests_and_validation(self, graph_module):
        client = graph_module.http_client_manager.get_sync_client.return_value
        request = httpx.Request("POST", "http://aidp")
        client.post.return_value = httpx.Response(200, json={"nodes": []}, request=request)
        args = ("http://aidp", "key", "9")
        for service, kwargs, operation, payload in (
            (graph_module.get_graph_statistics_impl, {}, "Statistics", {}),
            (graph_module.get_graph_subgraph_impl, {"seed_node_ids": []}, "Subgraph", {"hop": 1, "edge_limit_begin": 0}),
            (graph_module.get_graph_subgraph_impl, {"seed_node_ids": ["entity:x"], "hop": 2},
             "Subgraph", {"seed_node_ids": ["entity:x"], "hop": 2, "edge_limit_begin": 0}),
            (graph_module.query_graph_edges_impl,
             {"head_node_id": "a", "tail_node_id": "b", "relation_filter": {"relation": ["uses"]}, "edge_limit_count": 1},
             "Edges", {"head_node_id": "a", "tail_node_id": "b", "relation_filter": {"relation": ["uses"]},
                       "edge_limit_begin": 0, "edge_limit_count": 1, "contains_count": False}),
            (graph_module.get_graph_nodes_impl, {"name": "Host"}, "Nodes", {"name": "Host", "limit_begin": 0, "limit_count": 20}),
            (graph_module.search_graph_nodes_impl, {"node_name": "Host"}, "EntityNodes", {"node_name": "Host", "topk": 10}),
        ):
            if operation == "Edges":
                client.post.return_value = httpx.Response(200, json={"edges": []}, request=request)
            service(*args, **kwargs)
            assert client.post.call_args.args == (f"http://aidp/KnowledgeBase/Tenants/aidp/KnowledgeBases/9/KnowledgeGraph/{operation}",)
            assert client.post.call_args.kwargs["json"] == payload
        detail = [{"loc": ["body", "node_name"], "msg": "Field required", "type": "missing", "input": {}}]
        client.post.return_value = httpx.Response(422, json={"detail": detail}, request=request)
        with pytest.raises(graph_module.GraphValidationError) as exc:
            graph_module.search_graph_nodes_impl(*args, "Host")
        assert exc.value.detail == detail

    def test_nested_rows_and_flat_edges_share_ids_and_deduplicate(self, graph_module):
        head = {"id": "entity:a", "name": "Database", "node_type": "entity"}
        tail = {"id": "entity:b", "name": "Host", "node_type": "entity"}
        attrs = {"source": head["id"], "target": tail["id"], "relation": "deployed_on",
                 "is_terminology": True, "text": "Database deployed_on Host"}
        row = {"head": head, "edge": {"relation": "deployed_on", "attrs": attrs}, "tail": tail}
        result = graph_module._normalize_graph_payload({"edges": [row, row, {"attrs": attrs}]})
        assert len(result["nodes"]) == 2
        assert result["edges"] == [{
            "id": "entity:a__deployed_on__entity:b", "source": head["id"], "target": tail["id"],
            "relation": "deployed_on", "properties": {"text": attrs["text"], "is_terminology": True},
        }]


    def _capture(self, module, monkeypatch, response):
        captured = {}

        def fake_request(server_url, api_key, operation, kds_id, payload):
            captured.update(
                server_url=server_url,
                api_key=api_key,
                operation=operation,
                kds_id=kds_id,
                payload=payload,
            )
            return response

        monkeypatch.setattr(module, "_graph_request", fake_request)
        return captured

    @pytest.mark.parametrize("rows", [
        [{"source": "a", "target": "c", "relation": "uses"}],
        [{"source": "a", "target": "b", "relation": "contains"}],
        [{"source": "a", "target": "b", "relation": "uses"}] * 2,
    ])
    def test_ignored_filters_do_not_trigger_a_second_read(self, graph_module, monkeypatch, rows):
        request = MagicMock(return_value={"edges": rows})
        monkeypatch.setattr(graph_module, "_graph_request", request)
        with pytest.raises(AppException) as exc:
            graph_module.query_graph_edges_impl(
                "http://aidp", "key", "9", head_node_id="a", tail_node_id="b",
                relation_filter=["uses"], edge_limit_count=1,
            )
        assert exc.value.error_code == ErrorCode.AIDP_RESPONSE_ERROR
        request.assert_called_once()
        assert request.call_args.args[-1]["edge_limit_count"] == 1

    def test_edges_use_upstream_window_and_total(self, graph_module, monkeypatch):
        rows = [{"source": "a", "target": "d", "relation": "uses", "total_count": 2}]
        captured = self._capture(graph_module, monkeypatch, {"edges": rows})
        result = graph_module.query_graph_edges_impl(
            "http://aidp", "key", "9", head_node_id="a", relation_filter=["uses"],
            edge_limit_begin=1, edge_limit_count=1, contains_count=True,
        )
        assert captured["payload"] == {
            "head_node_id": "a", "relation_filter": {"relation": ["uses"]}, "edge_limit_begin": 1,
            "edge_limit_count": 1, "contains_count": True,
        }
        assert result["total_edge_count"] == 2
        assert [edge["target"] for edge in result["edges"]] == ["d"]
        assert {node["id"] for node in result["nodes"]} == {"a", "d"}

    @pytest.mark.parametrize("limits", [{}, {"edge_statistics_topk": 100}, {"node_statistics_topk": 3}])
    def test_statistics_preserve_all_returned_types_and_totals(self, graph_module, monkeypatch, limits):
        response = {
            "total_node_count": 50,
            "total_edge_count": 200,
            "node_statistics": {"entity": 30, "event": 10, "original_text": 8, "other": 2},
            "edge_statistics": {f"relation_{index}": 1 for index in range(137)},
        }
        captured = self._capture(graph_module, monkeypatch, response)
        stats = graph_module.get_graph_statistics_impl("http://aidp", "key", "9", **limits)
        assert captured["payload"] == limits
        assert stats == response

    def test_nodes_request_and_attrs_normalization(self, graph_module, monkeypatch):
        captured = self._capture(
            graph_module,
            monkeypatch,
            {
                "nodes": [
                    {
                        "id": "entity:1",
                        "node_type": "entity",
                        "name": "华为",
                        "attrs": {
                            "type": "entity",
                            "chunk_ids": ["c1", "c2"],
                            "is_standard": True,
                            "term_code": "STD_1",
                        },
                    }
                ],
                "total_count": 1,
            },
        )

        result = graph_module.get_graph_nodes_impl(
            "http://aidp",
            "key",
            "kb-1",
            node_ids=["entity:1"],
            node_type="entity",
            limit_begin=0,
            limit_count=20,
        )

        assert captured["operation"] == "nodes_query"
        assert captured["payload"] == {
            "node_ids": ["entity:1"], "node_type": "entity", "limit_begin": 0, "limit_count": 20,
        }
        assert result["total_count"] == 1
        node = result["nodes"][0]
        assert node["id"] == "entity:1"
        assert node["type"] == "entity"
        assert node["properties"]["chunk_ids"] == ["c1", "c2"]
        assert node["properties"]["is_standard"] is True
        assert node["properties"]["term_code"] == "STD_1"
        assert "attrs" not in node["properties"]

    def test_nodes_requires_a_selector(self, graph_module):
        with pytest.raises(AppException) as exc:
            graph_module.get_graph_nodes_impl(
                "http://aidp", "key", "kb-1"
            )
        assert exc.value.error_code == ErrorCode.COMMON_PARAMETER_INVALID

    def test_subgraph_request_and_total_edge_count(self, graph_module, monkeypatch):
        captured = self._capture(
            graph_module,
            monkeypatch,
            {"nodes": [], "edges": [], "total_edge_count": 7},
        )

        result = graph_module.get_graph_subgraph_impl(
            "http://aidp",
            "key",
            "kb-1",
            ["entity:1"],
            hop=2,
            edge_limit_begin=0,
            edge_limit_count=100,
            chunk_id="c1",
        )

        assert captured["operation"] == "subgraph"
        assert captured["payload"] == {
            "seed_node_ids": ["entity:1"],
            "hop": 2,
            "edge_limit_begin": 0, "edge_limit_count": 100,
            "chunk_id": "c1",
        }
        assert result["total_edge_count"] == 7

    def test_edges_request_and_attrs_normalization(self, graph_module, monkeypatch):
        captured = self._capture(
            graph_module,
            monkeypatch,
            {
                "edges": [
                    {
                        "head": {
                            "id": "entity:1",
                            "node_type": "entity",
                            "name": "A",
                        },
                        "edge": {
                            "id": "e-1",
                            "relation": "rel",
                            "attrs": {
                                "weight": 0.5,
                                "chunk_ids": ["c1"],
                                "is_terminology": True,
                                "group_id": "g1",
                                "confirm_source": "manual",
                            },
                        },
                        "tail": {
                            "id": "entity:2",
                            "node_type": "entity",
                            "name": "B",
                        },
                        "total_count": 9,
                    }
                ]
            },
        )

        result = graph_module.query_graph_edges_impl(
            "http://aidp",
            "key",
            "kb-1",
            edge_limit_count=20,
            head_node_id="entity:1",
            relation_filter=["rel"],
            contains_count=True,
        )

        assert captured["operation"] == "edges_query"
        assert captured["payload"] == {
            "head_node_id": "entity:1", "relation_filter": {"relation": ["rel"]}, "edge_limit_begin": 0,
            "edge_limit_count": 20, "contains_count": True,
        }
        assert result["total_edge_count"] == 9
        edge = result["edges"][0]
        assert edge["properties"] == {
            "weight": 0.5,
            "chunk_ids": ["c1"],
            "is_terminology": True,
            "group_id": "g1",
            "confirm_source": "manual",
        }
        assert edge["source"] == "entity:1"
        assert edge["target"] == "entity:2"

    def test_search_keeps_score_as_a_node_property(self, graph_module, monkeypatch):
        self._capture(
            graph_module,
            monkeypatch,
            {
                "nodes": [
                    {
                        "id": "entity:1",
                        "node_type": "entity",
                        "name": "华为",
                        "score": 0.87,
                        "attrs": {"chunk_ids": ["c1"]},
                    }
                ]
            },
        )

        result = graph_module.search_graph_nodes_impl(
            "http://aidp", "key", "kb-1", "华为", 10
        )

        node = result["nodes"][0]
        assert node["properties"]["score"] == 0.87
        assert node["properties"]["chunk_ids"] == ["c1"]


class TestGraphValidation:
    def _capture(self, module, monkeypatch, response):
        captured = {}

        def fake_request(server_url, api_key, operation, kds_id, payload):
            captured.update(
                server_url=server_url,
                api_key=api_key,
                operation=operation,
                kds_id=kds_id,
                payload=payload,
            )
            return response

        monkeypatch.setattr(module, "_graph_request", fake_request)
        return captured

    def test_subgraph_allows_empty_seed_list(self, graph_module, monkeypatch):
        captured = self._capture(
            graph_module, monkeypatch, {"nodes": [], "edges": []}
        )
        graph_module.get_graph_subgraph_impl(
            "http://aidp", "key", "kb-1", [], 1, 0, 100
        )
        assert captured["operation"] == "subgraph"
        assert captured["payload"] == {"hop": 1, "edge_limit_begin": 0, "edge_limit_count": 100}

    def test_nodes_intersection_and_provider_paging(self, graph_module, monkeypatch):
        captured = self._capture(graph_module, monkeypatch, {"nodes": [{"id": "entity:a"}], "total_count": 7})
        result = graph_module.get_graph_nodes_impl("http://aidp", "key", "9", ["entity:a"], "Hos", "entity", 2, 1)
        assert captured["payload"] == {
            "node_ids": ["entity:a"], "name": "Hos", "node_type": "entity", "limit_begin": 2, "limit_count": 1,
        }
        assert result["total_count"] == 7 and result["nodes"][0]["id"] == "entity:a"

    def test_subgraph_chunk_offset_uses_provider_page_size(self, graph_module, monkeypatch):
        captured = self._capture(graph_module, monkeypatch, {"nodes": [], "edges": []})
        graph_module.get_graph_subgraph_impl(
            "http://aidp", "key", "9", [], edge_limit_begin=37, chunk_id="lg42_0",
        )
        assert captured["payload"] == {"chunk_id": "lg42_0", "hop": 1, "edge_limit_begin": 37}

    @pytest.mark.parametrize("params", [
        {"edge_limit_begin": -1},
        {"edge_limit_begin": 100001},
        {"edge_limit_count": 0},
        {"edge_limit_count": 1001},
    ])
    def test_subgraph_validates_provided_paging(self, graph_module, params):
        with pytest.raises(AppException) as exc:
            graph_module.get_graph_subgraph_impl("http://aidp", "key", "9", [], **params)
        assert exc.value.error_code == ErrorCode.COMMON_PARAMETER_INVALID

    def test_subgraph_does_not_slice_twice(self, graph_module, monkeypatch):
        captured = self._capture(graph_module, monkeypatch, {
            "edges": [{"source": "A", "target": "B", "relation": "uses"}], "total_edge_count": 101,
        })
        result = graph_module.get_graph_subgraph_impl("http://aidp", "key", "9", ["A"], 2, 100, 1, "c")
        assert captured["payload"] == {
            "seed_node_ids": ["A"], "hop": 2, "chunk_id": "c", "edge_limit_begin": 100, "edge_limit_count": 1,
        }
        assert len(result["edges"]) == 1 and result["total_edge_count"] == 101

    def test_paged_neighborhood_keeps_seeds_and_visible_endpoints(self, graph_module, monkeypatch):
        self._capture(graph_module, monkeypatch, {
            "nodes": [{"id": f"e{i}"} for i in range(5000)] + [
                {"id": "original_text:source", "node_type": "original_text", "attrs": {"chunk_id": "lg42_0"}}
            ],
            "edges": [{"source": "e12", "target": "e4999", "relation": "uses"}],
            "total_edge_count": 5000,
        })
        result = graph_module.get_graph_subgraph_impl("http://aidp", "key", "9", ["e6"], 1, 0, 1, "lg42_0")
        assert {row["id"] for row in result["nodes"]} == {"e6", "e12", "e4999", "original_text:source"}
        assert result["total_edge_count"] == 5000
        assert len(result["edges"]) == 1

    def test_subgraph_rejects_too_many_seeds(self, graph_module):
        with pytest.raises(AppException) as exc:
            graph_module.get_graph_subgraph_impl(
                "http://aidp", "key", "kb-1",
                [f"n{index}" for index in range(101)], 1, 0, 100,
            )
        assert exc.value.error_code == ErrorCode.COMMON_PARAMETER_INVALID
