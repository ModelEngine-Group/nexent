# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Directed edge columns and optional AIDP properties."""

from unittest.mock import MagicMock

import pytest
from contracts.errors.exceptions import AppException


def endpoint(name, kind="entity", **attrs):
    return {"id": f"{kind}:{name}", "node_type": kind, "name": name, "attrs": attrs}


def row(head, relation, tail, **attrs):
    return {"head": head, "tail": tail, "total_count": 80,
            "edge": {"id": "edge:1", "relation": relation, "attrs": attrs}}


class TestEdgeColumns:
    @pytest.fixture(autouse=True)
    def setup(self, monkeypatch):
        from ext_components.aidp.services import aidp_graph_service

        self.service = aidp_graph_service
        self.request = MagicMock()
        monkeypatch.setattr(self.service, "_graph_request", self.request)

    def read(self, group, rows, **filters):
        self.request.return_value = {"edges": rows}
        page = self.service.query_graph_triples_impl("url", "key", "9", group=group, **filters)
        self.request.assert_called_once()
        assert page["total_edge_count"] == 80
        return page[group]

    def test_mapping_roles_follow_the_row_even_when_optional_flags_are_missing(self):
        alias = endpoint("Alias")
        term = endpoint("Standard", term_code="T1")
        mapping, = self.read("mappings", [row(alias, "alias_of", term, weight=1, score=0, is_confirmed=False)])
        assert (mapping["entity"], mapping["standard"]) == ("Alias", "Standard")
        assert mapping["standard_code"] == "T1" and mapping["direction_known"]
        assert mapping["score"] == 0 and mapping["is_confirmed"] is False
        assert self.request.call_args.args[-1]["relation_filter"] == {"relation": "alias_of"}

    @pytest.mark.parametrize("left,right", [(True, False), (True, True), (False, False)])
    def test_conflicting_endpoint_flags_never_reverse_a_write(self, left, right):
        link = row(endpoint("A", is_standard=left), "alias_of", endpoint("B", is_standard=right))
        self.request.return_value = {"edges": [link]}
        with pytest.raises(AppException):
            self.service.query_graph_triples_impl("url", "key", "9", group="mappings")

    @pytest.mark.parametrize("filters", [{"entity_name": "B"}, {"standard_name": "A"}, {"is_confirmed": True}])
    def test_mapping_filters_must_match_endpoints_and_state(self, filters):
        self.request.return_value = {"edges": [row(endpoint("A"), "alias_of", endpoint("B"), is_confirmed=False)]}
        with pytest.raises(AppException):
            self.service.query_graph_triples_impl("url", "key", "9", group="mappings", **filters)
        self.request.assert_called_once()

    @pytest.mark.parametrize("filters", [
        {"entity_name": "A"}, {"is_confirmed": False}, {"relation": "alias_of"},
        {"relation": ["uses", " alias_of "]},
    ])
    def test_ordinary_filter_cannot_route_to_mapping_table(self, filters):
        with pytest.raises(AppException):
            self.service.query_graph_triples_impl("url", "key", "9", group="ordinary", **filters)
        self.request.assert_not_called()

    @pytest.mark.parametrize("total", [0, 40])
    def test_empty_page_preserves_top_level_total(self, total):
        self.request.return_value = {"edges": [], "total_count": total}
        page = self.service.query_graph_triples_impl("url", "key", "9", page=5, page_size=10, group="mappings")
        assert page["total_edge_count"] == total and not page["has_more"]

    def test_nullable_relation_and_sparse_properties(self):
        first, second = self.read("ordinary", [
            row(endpoint("A"), None, endpoint("B", "event"), type="related_to", label="ignore", weight=0),
            row(endpoint("B", "event"), "event_2_chunk", endpoint("C", "original_text", chunk_id=0)),
        ])
        assert first["relation"] is None and first["weight"] == 0
        assert first["target_type"] == "event" and first["chunk_ids"] == []
        assert second["source_type"] == "event" and second["chunk_ids"] == ["0"]
        assert second["weight"] is None

    def test_builtin_exact_filter_keeps_the_single_window(self):
        link = row(endpoint("A"), "text_conclude", endpoint("C", "original_text", chunk_id="1"), chunk_ids=["1", "2"])
        record, = self.read("ordinary", [link], relation="text_conclude")
        assert self.request.call_args.args[-1]["relation_filter"] == {
            "relation": "text_conclude", "is_terminology": False,
        }
        assert record["chunk_ids"] == ["1", "2"]

    def test_terminology_excludes_aliases_at_source_and_blocks_alias_delete(self):
        self.request.return_value = {"edges": [row(endpoint("A"), "alias_of", endpoint("B"), is_terminology=True)]}
        with pytest.raises(AppException):
            self.service.query_graph_triples_impl("url", "key", "9", group="terminology")
        assert self.request.call_args.args[-1]["relation_filter"] == {
            "is_terminology": True, "relation": {"ne": "alias_of"},
        }
        record = {"source": {"term": "A"}, "relation": "alias_of", "target": {"term": "B"}}
        with pytest.raises(AppException):
            self.service.delete_graph_triples_impl("url", "key", "9", [record])
        self.request.assert_called_once()

    def test_fallback_name_and_missing_relation_are_read_only(self):
        missing = endpoint("A")
        missing["name"] = missing["id"]
        records = self.read("terminology", [
            row(missing, "is_a", endpoint("B"), is_terminology=True),
            row(endpoint("C"), None, endpoint("B"), is_terminology=True),
        ])
        assert len(records) == 2 and not any(record["can_delete"] for record in records)

    def test_fallback_mapping_is_read_only_and_weight_does_not_supply_score(self):
        alias = endpoint("Alias")
        alias["name"] = alias["id"]
        mapping, = self.read("mappings", [row(alias, "alias_of", endpoint("Standard"), weight=1)])
        assert not mapping["direction_known"] and mapping["entity"] is None
        assert mapping["score"] is None and mapping["is_confirmed"] is None

    def test_maximum_relation_list(self):
        names = [f"r{i}" for i in range(50)]
        self.read("ordinary", [row(endpoint("A"), "r49", endpoint("B"))], relation=names)
        assert self.request.call_args.args[-1]["relation_filter"]["relation"] == names
