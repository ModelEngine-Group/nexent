# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Directed edge columns and optional AIDP properties."""

from unittest.mock import MagicMock

import pytest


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

    def read(self, group, rows):
        self.request.return_value = {"edges": rows}
        page = self.service.query_graph_triples_impl("url", "key", "9", group=group)
        self.request.assert_called_once()
        assert page["total_edge_count"] == 80
        return page[group]

    def test_mapping_roles_follow_the_row_even_when_optional_flags_are_missing(self):
        alias = endpoint("Alias")
        term = endpoint("Standard", term_code="T1")
        mapping, = self.read("mappings", [row(alias, "alias_of", term, weight=1, score=0, is_confirmed=False)])
        assert (mapping["entity"], mapping["standard"]) == ("Alias", "Standard")
        assert mapping["standard_code"] == "T1"
        assert mapping["score"] == 0
        assert mapping["is_confirmed"] is False and mapping["confirm_source"] is None
        assert self.request.call_args.args[-1]["relation_filter"] == {"relation": "alias_of"}

    def test_nullable_relation_and_sparse_properties(self):
        chunk = endpoint("chunk", "original_text", chunk_id=0)
        edges = [
            row(endpoint("A"), None, chunk, chunk_ids=["x", 0], weight=0),
            row(endpoint("A"), "node_2_event", endpoint("E", "event")),
        ]
        first, second = self.read("ordinary", edges)
        assert first["relation"] is None and first["weight"] == 0
        assert first["chunk_ids"] == ["x", "0"] and first["target_type"] == "original_text"
        assert second["target_type"] == "event" and second["chunk_ids"] == []

    def test_mapping_projects_confirm_source_without_assuming_a_source(self):
        pending, confirmed = self.read("mappings", [
            row(endpoint("Alias"), "alias_of", endpoint("Term"), is_confirmed=False, confirm_source=""),
            row(endpoint("Alias2"), "alias_of", endpoint("Term"), is_confirmed=True, confirm_source="manual"),
        ])
        assert pending["confirm_source"] is None
        assert confirmed["is_confirmed"] is True and confirmed["confirm_source"] == "manual"

    def test_mapping_uses_endpoint_roles_and_never_invents_a_score(self):
        link = row(endpoint("A", is_standard=True), "alias_of", endpoint("B"), weight=1)
        mapping, = self.read("mappings", [link])
        assert (mapping["entity"], mapping["standard"], mapping["score"]) == ("A", "B", None)

    def test_names_and_codes_are_read_from_each_edge(self):
        links = [
            row(endpoint("A", term_code="001"), "uses", endpoint("B"), group_id=0),
            row(endpoint("A", term_code="002"), "uses", endpoint("C")),
        ]
        first, second = self.read("terminology", links)
        assert first["source"]["term_code"] == "001" and first["group_id"] == "0"
        assert second["source"]["term_code"] == "002" and second["group_id"] is None

    def test_fallback_id_is_not_a_writable_name(self):
        node = endpoint("A")
        node["name"] = node["id"]
        mapping, = self.read("mappings", [row(node, "alias_of", endpoint("B"))])
        assert not mapping["entity"]
