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

    service_stub = ModuleType("ext_components.aidp.services.aidp_client")
    service_stub._AIDP_READ_TIMEOUT_SECONDS = 30.0
    service_stub._raise_aidp_http_error = MagicMock()
    service_stub._request_with_retry = lambda request_fn, context: request_fn()
    service_stub._validate_params = lambda url, key: url.rstrip("/")
    service_stub._resolve_tenant_id = lambda tenant_id=None: "aidp"
    register("ext_components.aidp.services.aidp_client", service_stub)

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
            "ext_components.aidp.services.aidp_client",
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
    def test_edge_page_preserves_provider_validation_details(self, graph_module):
        detail = [{"loc": ["body", "relation_filter"], "msg": "Invalid filter"}]
        client = graph_module.http_client_manager.get_sync_client.return_value
        client.post.return_value = httpx.Response(
            422, json={"detail": detail}, request=httpx.Request("POST", "https://aidp")
        )
        with pytest.raises(graph_module.GraphValidationError) as exc:
            graph_module.query_graph_triples_impl("https://aidp", "key", "9", group="terminology")
        assert exc.value.detail == detail
        client.post.assert_called_once()

    def test_unwraps_data_on_success(self, graph_module):
        payload = {"success": True, "error_code": 0, "data": {"ok": 1}}
        assert graph_module._unwrap_graph_envelope(payload, "edges_query") == {"ok": 1}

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


class TestFixedGraphContract:
    def test_nested_rows_and_flat_edges_keep_provider_order(self, graph_module):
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
        }] * 3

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


class TestGraphValidation:
    def _capture(self, module, monkeypatch, response):
        captured = {}

        def fake_request(server_url, api_key, operation, kds_id, payload, *, timeout=30.0):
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

    @pytest.mark.parametrize("is_import, timeout", [(False, 30.0), (True, 300.0)])
    @pytest.mark.parametrize("triple_type", ["alias", "terminology"])
    def test_batch_timeout_and_payload(self, graph_module, is_import, timeout, triple_type):
        factory = graph_module.http_client_manager.get_sync_client
        post = factory.return_value.post
        post.return_value = httpx.Response(200, json={"add_count": 1}, request=httpx.Request("POST", "https://aidp"))
        item = {"source": {"term": "A"}, "target": {"alias": "B"}}
        if triple_type == "terminology":
            item = {"source": {"term": "A"}, "relation": "r", "target": {"term": "B"}}
        graph_module.add_graph_triples_impl("https://aidp", "key", "kb", triple_type, [item], is_import=is_import)
        assert factory.call_args.kwargs["timeout"] == timeout
        post.assert_called_once()
        assert post.call_args.kwargs["json"] == {"type": triple_type, "items": [item]}

    def test_timeout_does_not_replay_import_or_change_next_request(self, graph_module):
        factory = graph_module.http_client_manager.get_sync_client
        post = factory.return_value.post
        post.side_effect = httpx.ReadTimeout("timeout")
        item = {"source": {"term": "A"}, "target": {"alias": "B"}}
        with pytest.raises(AppException) as exc:
            graph_module.add_graph_triples_impl("https://aidp", "key", "kb", "alias", [item], is_import=True)
        assert exc.value.error_code == ErrorCode.AIDP_CONNECTION_ERROR
        assert exc.value.details["reason"] == "triple_submission_timeout"
        post.assert_called_once()
        post.side_effect = None
        post.return_value = httpx.Response(200, json={"edges": []}, request=httpx.Request("POST", "https://aidp"))
        graph_module.query_graph_triples_impl("https://aidp", "key", "kb", group="ordinary")
        assert [call.kwargs["timeout"] for call in factory.call_args_list] == [300.0, 30.0]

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
    def test_alias_change_in_items(self, graph_module, monkeypatch, action):
        captured = self._capture(graph_module, monkeypatch, {})
        graph_module.update_graph_alias_mapping_impl("http://aidp", "key", "1", action, "A", "B", "C")
        expected = {"entity": "A", "standard": "B"}
        if action == "edit":
            expected["new_standard"] = "C"
        assert captured["payload"] == {"action": action, "items": [expected]}

    def test_query_alias_preserves_false_and_zero(self, graph_module, monkeypatch):
        captured = self._capture(graph_module, monkeypatch, {"mappings": [], "total": 2})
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
    """One filtered edge page per management query."""

    def _capture_query(self, module, monkeypatch, response):
        captured = {}

        def fake_request(server_url, api_key, operation, kds_id, payload, *, timeout=30.0):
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

    @staticmethod
    def row(relation, **attrs):
        return {
            "head": {"id": "a", "name": "A", "attrs": {"term_code": "a1", "is_standard": True}},
            "tail": {"id": "b", "name": "B"},
            "edge": {"relation": relation, "attrs": attrs}, "total_count": 23,
        }

    def test_term_page_uses_one_filtered_request(self, graph_module, monkeypatch):
        row = self.row("r", is_terminology=True, group_id="group")
        request = MagicMock(return_value={"edges": [row]})
        monkeypatch.setattr(graph_module, "_graph_request", request)
        data = graph_module.query_graph_triples_impl("url", "key", "9", 2, 10, "terminology")
        request.assert_called_once_with("url", "key", "edges_query", "9", {
            "edge_limit_begin": 10, "edge_limit_count": 10, "contains_count": True,
            "relation_filter": {"is_terminology": True, "relation": {"ne": "alias_of"}},
        })
        assert data["total_edge_count"] == 23 and data["has_more"]
        assert data["terminology"][0]["source"] == {"term": "A", "term_code": "a1"}
        assert data["terminology"][0]["group_id"] == "group"
        assert data["terminology"][0]["is_terminoligy"] is True
        assert data["ordinary"] == data["mappings"] == []

    def test_default_ordinary_page_reads_one_non_terminology_window(self, graph_module, monkeypatch):
        request = MagicMock(return_value={"edges": [
            self.row("alias_of"), self.row("CHUNK_HOP"), self.row("rare", chunk_ids=["c1"]),
        ]})
        monkeypatch.setattr(graph_module, "_graph_request", request)
        data = graph_module.query_graph_triples_impl("url", "key", "9", 2, 3, "ordinary")
        request.assert_called_once_with("url", "key", "edges_query", "9", {
            "edge_limit_begin": 3, "edge_limit_count": 3, "contains_count": True,
            "relation_filter": {"is_terminology": False},
        })
        assert data["counts"] == {"ordinary": 3, "terminology": 0, "mappings": 0}
        assert [row["relation"] for row in data["ordinary"]] == ["alias_of", "CHUNK_HOP", "rare"]
        assert data["total_edge_count"] == 23 and data["has_more"]

    def test_ordinary_system_only_page_keeps_next_page_without_count(self, graph_module, monkeypatch):
        link = self.row("alias_of")
        del link["total_count"]
        self._capture_query(graph_module, monkeypatch, {"edges": [link, link]})
        data = graph_module.query_graph_triples_impl("url", "key", "9", 1, 2, "ordinary")
        assert len(data["ordinary"]) == 2 and not data["mappings"]
        assert data["total_edge_count"] is None and data["has_more"]

    def test_ordinary_filters_before_paging(self, graph_module, monkeypatch):
        captured = self._capture_query(graph_module, monkeypatch, {"edges": [self.row("业务", chunk_ids=["c1"])]})
        result = graph_module.query_graph_triples_impl("url", "key", "9", 3, 10, "ordinary", "业务")
        assert captured["payload"]["relation_filter"] == {"relation": "业务", "is_terminology": False}
        assert result["ordinary"][0]["chunk_ids"] == ["c1"]
        assert result["has_more"] is False
        graph_module.query_graph_triples_impl("url", "key", "9", group="ordinary", relation=["业务", "uses"])
        assert captured["payload"]["relation_filter"] == {"relation": ["业务", "uses"], "is_terminology": False}
        for relation in ("", [], ["uses", ""], ["uses"] * 51):
            with pytest.raises(AppException):
                graph_module.query_graph_triples_impl("url", "key", "9", group="ordinary", relation=relation)

    def test_mapping_name_and_pending_filter(self, graph_module, monkeypatch):
        link = self.row("alias_of", score=0.87, weight=1, is_confirmed=False)
        link["head"]["attrs"] = {"is_standard": False}
        link["tail"]["attrs"] = {"is_standard": True}
        captured = self._capture_query(graph_module, monkeypatch, {"edges": [link], "total_count": 1})
        data = graph_module.query_graph_triples_impl(
            "url", "key", "9", group="mappings", entity_name=" A ", standard_name="B", is_confirmed=False,
        )
        assert captured["payload"]["relation_filter"] == {
            "relation": "alias_of", "entity_name": "A", "standard_name": "B", "is_confirmed": False,
        }
        assert data["total_edge_count"] == 1 and not data["has_more"]
        record, = data["mappings"]
        assert (record["standard"], record["entity"]) == ("B", "A")
        assert record["score"] == 0.87 and record["is_confirmed"] is False

    def test_legacy_read_separates_groups(self, graph_module, monkeypatch):
        self._capture_query(graph_module, monkeypatch, {"edges": [
            self.row("alias_of", confirm_source="manual", confrim_source="old"),
            self.row("r", is_terminology=True), self.row("uses"), self.row("text_conclude"), None,
        ]})
        data = graph_module.query_graph_triples_impl("url", "key", "9")
        assert data["counts"] == {"terminology": 1, "ordinary": 1, "mappings": 1}
        assert data["mappings"][0]["confirm_source"] == "manual"

    @pytest.mark.parametrize("group,flag", [("terminology", False), ("ordinary", True)])
    def test_refuses_ignored_filters(self, graph_module, monkeypatch, group, flag):
        self._capture_query(graph_module, monkeypatch, {"edges": [self.row("uses", is_terminology=flag)]})
        with pytest.raises(AppException):
            graph_module.query_graph_triples_impl("url", "key", "9", group=group)

    def test_batch_mapping_and_provider_add_count(self, graph_module, monkeypatch):
        captured = self._capture_query(graph_module, monkeypatch, {"add_count": 0})
        added = graph_module.add_graph_triples_impl("url", "key", "9", "alias", [
            {"source": {"term": "A"}, "target": {"alias": "B"}},
        ])
        assert added["added_count"] == 0
        items = [{"entity": name, "standard": "A"} for name in ["B", "C"]]
        graph_module.update_graph_alias_mapping_impl("url", "key", "9", "reject", items=items)
        assert captured["payload"] == {"action": "reject", "items": items}
