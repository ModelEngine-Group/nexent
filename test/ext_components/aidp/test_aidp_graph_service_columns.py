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

    def test_reverse_rows_preserve_direction_and_share_operation_roles(self):
        term = endpoint("Standard", is_standard=True, term_code="T1")
        alias = endpoint("Alias", is_standard=False)
        first, last = self.read("mappings", [
            row(term, "alias_of", alias, weight=0), row(alias, "alias_of", term, score=0, confirmed=False),
        ])
        assert (first["source"], first["target"]) == ("Standard", "Alias")
        assert (last["source"], last["target"]) == ("Alias", "Standard")
        for mapping in (first, last):
            assert mapping["standard"] == "Standard" and mapping["standard_code"] == "T1"
            assert mapping["entity"] == "Alias" and mapping["direction_known"]
        assert first["score"] is None and first["is_confirmed"] is None
        assert last["score"] == 0 and last["is_confirmed"] is False

    @pytest.mark.parametrize("left,right", [(True, True), (False, False), (None, None), (None, True), (1, False)])
    def test_ambiguous_roles(self, left, right):
        link = row(endpoint("A", is_standard=left), "alias_of", endpoint("B", is_standard=right))
        mapping, = self.read("mappings", [link])
        assert (mapping["source"], mapping["target"]) == ("A", "B")
        assert not mapping["direction_known"]
        assert mapping["entity"] is None and mapping["standard"] is None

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

    def test_terminology_alias_readable_but_not_deletable(self):
        link = row(endpoint("A", is_standard=False), "alias_of", endpoint("B", is_standard=True), is_terminology=True)
        record, = self.read("terminology", [link])
        assert record["source"]["term"] == "A" and record["target"]["term"] == "B"
        assert not record["can_delete"]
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

    def test_same_nodes_do_not_leak_roles_to_other_rows(self):
        alias = endpoint("Alias", is_standard=False)
        standard = endpoint("Standard", is_standard=True)
        missing = endpoint("Standard")
        first, second = self.read("mappings", [
            row(missing, "alias_of", alias, score="nan", confirmed="unknown"),
            row(standard, "alias_of", alias, confirm_source="manual"),
        ])
        assert first["direction_known"] is False
        assert first["score"] is None and first["is_confirmed"] is None
        assert second["standard"] == "Standard" and second["is_confirmed"] is None

    def test_maximum_relation_list(self):
        names = [f"r{i}" for i in range(50)]
        self.read("ordinary", [row(endpoint("A"), "r49", endpoint("B"))], relation=names)
        assert self.request.call_args.args[-1]["relation_filter"]["relation"] == names
