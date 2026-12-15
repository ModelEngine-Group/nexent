# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest

from nexent.core import tools
from nexent.core.utils.tools_common_message import resolve_knowledge_search_scope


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
