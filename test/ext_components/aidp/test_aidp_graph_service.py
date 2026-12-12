# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for the AIDP knowledge-graph adapter and temporary route map."""
from __future__ import annotations

import importlib.util
import os
import sys
from types import ModuleType
from unittest.mock import MagicMock

import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../"))
BACKEND_ROOT = os.path.join(PROJECT_ROOT, "backend")
SERVICE_PATH = os.path.join(
    BACKEND_ROOT, "ext_components", "aidp", "services", "aidp_graph_service.py"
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

    module_name = "ext_components.aidp.services.aidp_graph_service"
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


class TestTemporaryGraphPaths:
    def test_fixed_contract_operations_use_short_kg_paths(self):
        from ext_components.aidp.consts.aidp_graph_paths import (
            TEMPORARY_AIDP_GRAPH_PATH,
            build_temporary_graph_request,
        )

        short_path_operations = {
            "statistics",
            "subgraph",
            "nodes_query",
            "nodes_search_by_name",
            "edges_query",
        }
        for operation in TEMPORARY_AIDP_GRAPH_PATH:
            method, path = build_temporary_graph_request(
                operation, "aidp", "kb/with space"
            )
            assert method in {"GET", "POST"}
            assert "{" not in path
            if operation in short_path_operations:
                assert path.startswith("/kg_")
            else:
                suffixes = {
                    "triples_query": "Graph/Triples/Query",
                    "triples_add": "Triples/Add",
                    "triples_delete": "Triples/Delete",
                    "alias_mapping_update": "Triples/AliasMappings",
                    "alias_mappings_query": "Triples/AliasMappings/Query",
                }
                assert path == (
                    "/KnowledgeBase/Tenants/aidp/KnowledgeBases/"
                    f"kb%2Fwith%20space/{suffixes[operation]}"
                )

    def test_unknown_operation_fails_at_the_call_site(self):
        from ext_components.aidp.consts.aidp_graph_paths import (
            build_temporary_graph_request,
        )

        with pytest.raises(KeyError):
            build_temporary_graph_request("not-an-operation", "aidp", "kb-1")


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
    """Request bodies and response normalization follow the 2026-11-20 fields."""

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
            name="华为",
            node_type="entity",
            limit_begin=0,
            limit_count=20,
        )

        assert captured["operation"] == "nodes_query"
        assert captured["payload"] == {
            "kds_id": "kb-1",
            "limit_begin": 0,
            "limit_count": 20,
            "node_ids": ["entity:1"],
            "name": "华为",
            "node_type": "entity",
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
            "kds_id": "kb-1",
            "seed_node_ids": ["entity:1"],
            "hop": 2,
            "edge_limit_begin": 0,
            "edge_limit_count": 100,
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
            "kds_id": "kb-1",
            "edge_limit_begin": 0,
            "edge_limit_count": 20,
            "contains_count": True,
            "head_node_id": "entity:1",
            "relation_filter": ["rel"],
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
        assert captured["payload"]["seed_node_ids"] == []
        assert captured["payload"]["edge_limit_begin"] == 0
        assert captured["payload"]["edge_limit_count"] == 100
        assert captured["payload"]["kds_id"] == "kb-1"

    def test_subgraph_converts_numeric_kds_id_for_request_body(
        self, graph_module, monkeypatch
    ):
        captured = self._capture(
            graph_module, monkeypatch, {"nodes": [], "edges": []}
        )
        graph_module.get_graph_subgraph_impl(
            "http://aidp", "key", "42", [], 1, 0, 100
        )
        assert captured["payload"]["kds_id"] == 42

    def test_subgraph_rejects_too_many_seeds(self, graph_module):
        with pytest.raises(AppException) as exc:
            graph_module.get_graph_subgraph_impl(
                "http://aidp", "key", "kb-1",
                [f"n{index}" for index in range(101)], 1, 0, 100,
            )
        assert exc.value.error_code == ErrorCode.COMMON_PARAMETER_INVALID

    def test_add_terminology_normalizes_terms_and_optional_codes(
        self, graph_module, monkeypatch
    ):
        captured = self._capture(
            graph_module, monkeypatch, {"status": "success", "added_count": 1}
        )
        result = graph_module.add_graph_triples_impl(
            "http://aidp", "key", "kb-1", "terminology",
            [
                {
                    "source": {"term": " A ", "term_code": " c1 "},
                    "relation": " r ",
                    "target": {"term": " B "},
                    "group_id": " g ",
                }
            ],
        )
        assert result["added_count"] == 1
        assert captured["payload"] == {
            "type": "terminology",
            "items": [
                {
                    "source": {"term": "A", "term_code": "c1"},
                    "relation": "r",
                    "target": {"term": "B"},
                    "group_id": "g",
                }
            ],
        }

    def test_add_terminology_rejects_self_loop(self, graph_module):
        with pytest.raises(AppException) as exc:
            graph_module.add_graph_triples_impl(
                "http://aidp", "key", "kb-1", "terminology",
                [
                    {
                        "source": {"term": "A"},
                        "relation": "r",
                        "target": {"term": "A"},
                    }
                ],
            )
        assert exc.value.error_code == ErrorCode.COMMON_PARAMETER_INVALID

    def test_add_alias_requires_alias_field(self, graph_module):
        with pytest.raises(AppException):
            graph_module.add_graph_triples_impl(
                "http://aidp", "key", "kb-1", "alias",
                [{"source": {"term": "A"}, "target": {"term": "B"}}],
            )

    def test_add_rejects_batch_over_the_stricter_cap(self, graph_module):
        items = [
            {
                "source": {"term": f"A{index}"},
                "relation": "r",
                "target": {"term": f"B{index}"},
            }
            for index in range(graph_module.MAX_TRIPLES_PER_BATCH + 1)
        ]
        with pytest.raises(AppException) as exc:
            graph_module.add_graph_triples_impl(
                "http://aidp", "key", "kb-1", "terminology", items
            )
        assert exc.value.error_code == ErrorCode.COMMON_PARAMETER_INVALID

    def test_delete_requires_all_exact_match_fields(self, graph_module):
        with pytest.raises(AppException):
            graph_module.delete_graph_triples_impl(
                "http://aidp", "key", "kb-1",
                [{"source": {"term": "A"}, "relation": "r"}],
            )

    def test_alias_add_preserves_optional_fields(self, graph_module, monkeypatch):
        captured = self._capture(graph_module, monkeypatch, {})
        item = {"source": {"term": "AI", "term_code": "1"}, "target": {"alias": "A"}, "group_id": "g"}
        result = graph_module.add_graph_triples_impl("http://aidp", "key", "1", "alias", [item])
        assert captured["payload"] == {"type": "alias", "items": [item]}
        assert result.get("added_count") is None

    def test_delete_only_matches_terms_and_relation(self, graph_module, monkeypatch):
        captured = self._capture(graph_module, monkeypatch, {"deleted_count": 0})
        match = {"source": {"term": "A"}, "relation": "r", "target": {"term": "B"}}
        item = dict(match, group_id="g", source={"term": "A", "term_code": "c"})
        result = graph_module.delete_graph_triples_impl("http://aidp", "key", "1", [item])
        assert captured["payload"] == {"type": "terminology", "items": [match]}
        assert result["deleted_count"] == 0

    @pytest.mark.parametrize("action", ["confirm", "reject", "edit"])
    def test_flat_alias_change(self, graph_module, monkeypatch, action):
        captured = self._capture(graph_module, monkeypatch, {})
        graph_module.update_graph_alias_mapping_impl("http://aidp", "key", "1", action, "A", "B", "C")
        expected = {"action": action, "entity": "A", "standard": "B"}
        if action == "edit":
            expected["new_standard"] = "C"
        assert captured["payload"] == expected

    def test_query_alias_preserves_false_and_zero(self, graph_module, monkeypatch):
        captured = self._capture(graph_module, monkeypatch, {"mappings": [], "total_count": 2})
        result = graph_module.query_graph_alias_mappings_impl("http://aidp", "key", "1", " ", " B ", False, 1, 0)
        assert captured["operation"] == "alias_mappings_query"
        assert captured["payload"] == {"term": "B", "confirmed": False, "limit_offset": 1, "limit_count": 0}
        assert result == {"mappings": [], "total_count": 2}

    @pytest.mark.parametrize("entity,offset,count", [(" ", 0, 0), ("A", -1, 1), ("A", 0, -1)])
    def test_query_alias_rejects_invalid_input(self, graph_module, entity, offset, count):
        with pytest.raises(AppException) as exc:
            graph_module.query_graph_alias_mappings_impl("http://aidp", "key", "1", entity, None, None, offset, count)
        assert exc.value.error_code == ErrorCode.COMMON_PARAMETER_INVALID

    def test_alias_edit_requires_new_standard(self, graph_module):
        with pytest.raises(AppException):
            graph_module.update_graph_alias_mapping_impl(
                "http://aidp", "key", "kb-1",
                "edit", "alias", "standard", None,
            )


class TestTripleQueryAdapter:
    """The temporary query adapter keeps the three 2026-11-18 read models apart."""

    def _capture_query(self, module, monkeypatch, response):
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

    def test_query_normalizes_three_groups_without_guessing(
        self, graph_module, monkeypatch
    ):
        captured = self._capture_query(
            graph_module,
            monkeypatch,
            {
                "terminology": [
                    {
                        "source": {"term": " A ", "term_code": " C1 "},
                        "relation": " r ",
                        "target": {"term": " B ", "term_code": None},
                        "group_id": " g ",
                        "is_terminoligy": "true",
                    }
                ],
                "ordinary": [
                    {
                        "source": "A",
                        "relation": "r",
                        "target": "B",
                        "chunk_ids": [" c1 ", None, "", 42],
                    }
                ],
                "mappings": [
                    {
                        "entity": " A ",
                        "relation": "alias_of",
                        "standard": " S ",
                        "score": "0.96",
                        "is_confirmed": "yes",
                        "confrim_source": " manual ",
                    }
                ],
            },
        )

        result = graph_module.query_graph_triples_impl(
            "http://aidp", "key", "kb-1", page=2, page_size=50
        )

        assert captured["operation"] == "triples_query"
        assert captured["payload"] == {
            "kds_id": "kb-1",
            "page": 2,
            "page_size": 50,
        }
        assert result["counts"] == {
            "terminology": 1,
            "ordinary": 1,
            "mappings": 1,
        }
        assert result["pagination_supported"] is False
        assert result["source"] == "temporary"

        terminology = result["terminology"][0]
        assert terminology["source"] == {"term": "A", "term_code": "C1"}
        assert terminology["relation"] == "r"
        assert terminology["target"] == {"term": "B", "term_code": None}
        assert terminology["group_id"] == "g"
        assert terminology["is_terminoligy"] is True

        ordinary = result["ordinary"][0]
        assert ordinary["chunk_ids"] == ["c1", "42"]

        mapping = result["mappings"][0]
        assert mapping["entity"] == "A"
        assert mapping["standard"] == "S"
        assert mapping["score"] == pytest.approx(0.96)
        assert mapping["is_confirmed"] is True
        assert mapping["confirm_source"] == "manual"
        assert mapping["confrim_source"] == "manual"

    def test_new_confirm_source_wins_over_legacy_spelling(
        self, graph_module, monkeypatch
    ):
        self._capture_query(
            graph_module,
            monkeypatch,
            {
                "mappings": [
                    {
                        "entity": "别名",
                        "relation": "alias_of",
                        "standard": "标准",
                        "score": 1,
                        "is_confirmed": True,
                        "confirm_source": "human",
                        "confrim_source": "legacy",
                    }
                ]
            },
        )

        mapping = graph_module.query_graph_triples_impl(
            "http://aidp", "key", "kb-1"
        )["mappings"][0]

        assert mapping["confirm_source"] == "human"
        assert mapping["confrim_source"] == "legacy"

    def test_list_payload_requires_explicit_record_type(
        self, graph_module, monkeypatch
    ):
        self._capture_query(
            graph_module,
            monkeypatch,
            [
                {
                    "record_type": "terminology",
                    "source": {"term": "A"},
                    "relation": "r",
                    "target": {"term": "B"},
                },
                {
                    "type": "normal",
                    "source": "A",
                    "relation": "r",
                    "target": "B",
                    "chunk_ids": ["c1"],
                },
                {
                    "type": "alias",
                    "entity": "别名",
                    "relation": "alias_of",
                    "standard": "标准",
                },
                # No explicit record type: the adapter must not infer it from fields.
                {
                    "source": {"term": "X"},
                    "relation": "r",
                    "target": {"term": "Y"},
                },
            ],
        )

        result = graph_module.query_graph_triples_impl(
            "http://aidp", "key", "kb-1"
        )

        assert result["counts"] == {
            "terminology": 1,
            "ordinary": 1,
            "mappings": 1,
        }
        assert result["terminology"][0]["source"]["term"] == "A"
        assert result["ordinary"][0]["chunk_ids"] == ["c1"]
        assert result["mappings"][0]["entity"] == "别名"

    def test_non_object_and_unknown_group_records_are_dropped(
        self, graph_module, monkeypatch
    ):
        self._capture_query(
            graph_module,
            monkeypatch,
            {
                "terminology": ["not-an-object"],
                "ordinary": [None, {"source": "A"}],
                "mappings": [{"entity": "别名", "score": "not-a-number"}],
                "facts": [{"source": "ignored"}],
            },
        )

        result = graph_module.query_graph_triples_impl(
            "http://aidp", "key", "kb-1"
        )

        assert result["terminology"] == []
        assert result["ordinary"] == [
            {
                "source": "A",
                "relation": None,
                "target": None,
                "chunk_ids": [],
                "status": None,
            }
        ]
        mapping = result["mappings"][0]
        assert mapping["entity"] == "别名"
        assert mapping["score"] is None
        assert mapping["is_confirmed"] is None
