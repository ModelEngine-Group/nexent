# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from contextlib import nullcontext
from types import SimpleNamespace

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


@pytest.mark.parametrize(("definition", "submitted", "saved"), [
    (SimpleNamespace(name="team_search", class_name="IdataSearchTool", source="local"),
     {"index_names": ["saved"], "top_k": 3}, {"dataset_ids": '["saved"]', "top_k": 3}),
    (SimpleNamespace(source="mcp"), {"index_names": ["remote"]}, {"index_names": ["remote"]}),
    (None, {"index_names": ["unknown"]}, {"index_names": ["unknown"]}),
    (None, {"dataset_ids": '["old"]'}, {"dataset_ids": '["old"]'}),
])
def test_creating_tool_instance_preserves_storage_contract(mocker, definition, submitted, saved):
    from management.db.tool import repository

    session = mocker.Mock()
    session.get.return_value = definition
    mocker.patch.object(repository, "get_db_session", return_value=nullcontext(session))

    repository.create_tool({"tool_id": 7, "agent_id": 2, "params": submitted})

    assert session.add.call_args.args[0].params == saved
    if "index_names" in submitted:
        session.get.assert_called_once_with(repository.ToolInfo, 7)
    else:
        session.get.assert_not_called()


def test_tool_configuration_rejects_conflicting_ids_before_persistence():
    from contracts.errors.exceptions import ValidationError
    from management.services.tool.configuration import prepare_tool_params

    with pytest.raises(ValidationError, match="index_names conflicts with dataset_ids"):
        prepare_tool_params(
            {"name": "dify_search", "source": "local"},
            {"index_names": ["one"], "dataset_ids": '["two"]'},
        )


@pytest.mark.parametrize(("source", "version", "selected_key"), [
    ("local", False, "dataset_ids"),
    ("local", True, "index_names"),
    ("mcp", True, "dataset_ids"),
])
def test_last_used_configuration_projects_the_storage_scope_on_request(mocker, source, version, selected_key):
    from management.services.skill import shared_tool
    from management.services.tool import configuration

    saved = {"dataset_ids": '["saved"]', "top_k": 3}
    mocker.patch.object(configuration, "search_last_tool_instance_by_tool_id", return_value={"params": saved})
    mocker.patch.object(configuration, "_get_tool_record", return_value={
        "name": "dify_search", "class_name": "DifySearchTool", "source": source,
    })
    mocker.patch.object(shared_tool, "project_tool_config", return_value=None)

    result = configuration.load_last_tool_config_impl(7, "tenant", "user", canonical_schema=version)

    expected = ["saved"] if selected_key == "index_names" else '["saved"]'
    assert result == {selected_key: expected, "top_k": 3}
    assert saved == {"dataset_ids": '["saved"]', "top_k": 3}


@pytest.mark.parametrize("implicit", [False, True])
@pytest.mark.parametrize("canonical", [False, True])
def test_agent_shared_tool_configuration_uses_requested_schema(mocker, implicit, canonical):
    from management.services.skill import shared_tool
    from management.services.tool import discovery

    saved = {"dataset_ids": '["saved"]'}
    instance = None if implicit else {"params": saved, "enabled": True}
    mocker.patch.object(discovery, "query_tool_instances_by_id", return_value=instance)
    mocker.patch.object(discovery, "query_tools_by_ids", return_value=[
        {"name": "dify_search", "class_name": "DifySearchTool", "source": "local"},
    ])
    mocker.patch.object(discovery, "_is_aidp_search_tool", return_value=False)
    mocker.patch.object(shared_tool, "implicit_tool_config", return_value={
        "params": saved, "enabled": True, "config_source": "tool", "configured_fields": [],
    })
    mocker.patch.object(shared_tool, "project_tool_config", return_value=(saved, []))

    result = discovery.search_tool_info_impl(2, 7, "tenant", "user", canonical_schema=canonical)

    assert result["enabled"] is True
    assert result["config_source"] == "tool"
    assert result["params"] == ({"index_names": ["saved"]} if canonical else saved)
    assert saved == {"dataset_ids": '["saved"]'}
