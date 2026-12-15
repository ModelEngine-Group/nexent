# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json

import pytest

from infrastructure.agent_preparation_tools import merge_runtime_tool_records
from infrastructure.knowledge_tool_parameters import project_knowledge_params, project_knowledge_tool, storage_knowledge_params


def test_catalog_projects_canonical_parameters_for_a_saved_alias():
    record = {
        "name": "team_search", "class_name": "IdataSearchTool", "source": "local",
        "params": [{"name": "dataset_ids", "type": "string", "default": '["id-b"]'}],
        "inputs": '{"question":{"type":"string"}}',
    }
    projected = project_knowledge_tool(record, canonical=True)
    assert projected["params"][0]["name"] == "index_names"
    assert projected["params"][0]["default"] == ["id-b"]
    assert json.loads(projected["inputs"]).keys() == {"query", "index_names"}
    legacy = project_knowledge_tool(record, canonical=False)
    assert legacy["params"] == record["params"]
    assert json.loads(legacy["inputs"]).keys() == {"question"}


def test_independent_aidp_catalog_hides_the_variadic_constructor_argument():
    record = {
        "name": "ind_aidp_search", "source": "local",
        "params": [{"name": "kds_list", "default": ["one"]}, {"name": "kwargs", "optional": False}],
    }
    projected = project_knowledge_tool(record, canonical=True)
    assert [param["name"] for param in projected["params"]] == ["index_names"]
    assert project_knowledge_tool(record, canonical=False)["params"] == record["params"]


@pytest.mark.parametrize(("tool", "field", "expected"), [
    ("dify_search", "dataset_ids", '["001"]'),
    ("idata_search", "dataset_ids", '["001"]'),
    ("haotian_search", "dataset_ids", ["001"]),
    ("aidp_search", "kds_list", ["001"]),
    ("ind_aidp_search", "kds_list", ["001"]),
])
def test_unified_parameters_keep_existing_storage_shape(tool, field, expected):
    params = {"index_names": ["001", "001"], field: '["001"]', "top_k": 5}
    assert storage_knowledge_params(tool, params) == {field: expected, "top_k": 5}
    assert "index_names" in params


def test_disagreeing_scope_fields_fail_before_configuration_is_saved():
    with pytest.raises(ValueError, match="index_names conflicts with dataset_ids"):
        storage_knowledge_params("idata_search", {"index_names": ["one"], "dataset_ids": '["two"]'})


def test_catalog_reads_historical_dataset_id_shapes():
    assert project_knowledge_params("haotian_search", {"dataset_ids": "legacy-a, legacy-b"}) == {
        "index_names": ["legacy-a", "legacy-b"],
    }
    assert project_knowledge_params("dify_search", {"dataset_ids": "[101, 201]"}) == {
        "index_names": ["101", "201"],
    }
    with pytest.raises(ValueError, match="non-empty strings"):
        storage_knowledge_params("haotian_search", {"index_names": "legacy-a, legacy-b"})


def test_refreshed_skill_uses_the_existing_instance_range():
    definition = {
        "tool_id": 12, "name": "dify_search", "class_name": "DifySearchTool", "source": "local",
        "params": [{"name": "dataset_ids", "default": "[]"}],
    }
    [tool] = merge_runtime_tool_records([], [(
        {"config_values": {"dataset_ids": '["saved"]'}},
        {"tool_ids": [12], "config_values": {"index_names": []}},
    )], lambda ids: [definition] if ids == [12] else [])
    assert tool["params"][0]["default"] == '["saved"]'
    assert definition["params"][0]["default"] == "[]"
