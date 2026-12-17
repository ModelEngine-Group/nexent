# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest

from nexent.core import tools
from nexent.core.utils.tools_common_message import accept_legacy_knowledge_arguments, resolve_knowledge_search_scope


@pytest.mark.parametrize(
    "tool_name",
    [
        "KnowledgeBaseSearchTool", "AidpSearchTool", "IndependentAidpSearchTool",
        "DataMateSearchTool", "DifySearchTool", "IdataSearchTool", "HaotianSearchTool",
        "RAGFlowSearchTool",
    ],
)
def test_knowledge_tool_publishes_canonical_inputs(tool_name):
    inputs = getattr(tools, tool_name).inputs
    expected = {"query", "index_names"}
    if tool_name == "RAGFlowSearchTool":
        expected.add("doc_id")
    assert inputs.keys() == expected
    assert inputs["query"]["type"] == "string"
    assert inputs["index_names"]["type"] == "array"
    assert inputs["index_names"]["nullable"] is True


@pytest.mark.parametrize(
    ("requested", "expected"),
    [(None, ["a"]), ([], ["a"]), (["b"], []), (["b", "a", "a"], ["a"]), (["other"], [])],
)
def test_scope_never_widens_an_explicit_selection(requested, expected):
    scope = resolve_knowledge_search_scope(["a", "b"], ["a", "other"], requested)
    assert scope.used_scope == expected


class LegacySearch:
    @accept_legacy_knowledge_arguments(scope_alias="dataset_ids", query_alias="question", positional_scope=1)
    def forward(self, query, index_names=None):
        return query, index_names


@pytest.mark.parametrize(("args", "kwargs", "expected"), [
    ((), {"question": "term", "dataset_ids": '["kb-a"]'}, ("term", ["kb-a"])),
    (("term", '["kb-a"]'), {"question": "term", "dataset_ids": ["kb-a"]}, ("term", ["kb-a"])),
    (("term",), {"dataset_ids": None}, ("term", None)),
    (("term", '["kb-a"]'), {}, ("term", ["kb-a"])),
])
def test_historical_arguments_are_forwarded_as_canonical_values(args, kwargs, expected):
    assert LegacySearch().forward(*args, **kwargs) == expected


@pytest.mark.parametrize(("args", "kwargs", "message"), [
    (("term",), {"question": "different"}, "query conflicts with question"),
    ((), {"query": "term", "question": "different"}, "query conflicts with question"),
    (("term", ["kb-a"]), {"dataset_ids": ["kb-b"]}, "index_names conflicts with dataset_ids"),
    (("term",), {"dataset_ids": "invalid JSON"}, "index_names must be an array"),
])
def test_historical_arguments_reject_conflicts_and_invalid_values(args, kwargs, message):
    with pytest.raises(ValueError, match=message):
        LegacySearch().forward(*args, **kwargs)
