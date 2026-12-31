# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Coverage for the ontology proxy service layer with a stubbed transport."""

from __future__ import annotations

import copy
import importlib
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[4]
for _p in (str(_REPO_ROOT), str(_REPO_ROOT / "backend"), str(_REPO_ROOT / "sdk")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SERVER = "http://aidp.example"
KEY = "key"

PAYLOAD = {
    "domain": {
        "id": 1,
        "name": "Demo",
        "api_name": "Phone",
        "domain_name": "Demo",
        "count": 1,
    },
    "value": [
        {"id": 1, "relation_id": 0, "name": "Demo", "rule_id": "1", "kds_id": "kb", "field_name": "f"}
    ],
    "next_link": None,
    "result": {"imported_count": 1},
    "total": 1,
    "total_count": 1,
    "entity": {"api_name": "Phone", "properties": []},
    "folder_path": "/",
    "count": 1,
}


@pytest.fixture
def transport(monkeypatch):
    calls: list[tuple] = []

    def fake(*args, **kwargs):
        calls.append((args, kwargs))
        return copy.deepcopy(PAYLOAD)

    modules = [
        importlib.import_module(f"ext_components.aidp.services.{name}")
        for name in (
            "aidp_ontology_domain_service",
            "aidp_ontology_task_service",
            "aidp_ontology_binding_service",
            "aidp_ontology_rule_service",
            "aidp_ontology_metadata_service",
        )
    ]
    for module in modules:
        monkeypatch.setattr(module, "_ontology_request", fake)
    return calls


def test_domain_and_entity_operations(transport):
    module = importlib.import_module(
        "ext_components.aidp.services.aidp_ontology_domain_service"
    )

    module.list_ontology_domains_impl(SERVER, KEY, search=" Demo ", page=2, page_size=5)
    module.get_ontology_domain_impl(SERVER, KEY, "1")
    module.create_ontology_domain_impl(SERVER, KEY, {"name": "Demo"})
    module.update_ontology_domain_impl(SERVER, KEY, "1", {"name": "Demo"})
    module.delete_ontology_domain_impl(SERVER, KEY, "1")
    module.list_ontology_entities_impl(
        SERVER, KEY, "1", keyword=" Phone ", kind="entity"
    )
    module.get_ontology_entity_impl(SERVER, KEY, "1", "2")
    module.create_ontology_entity_impl(SERVER, KEY, "1", {"api_name": "Phone"})
    module.update_ontology_entity_impl(SERVER, KEY, "1", "2", {"display_name": "x"})
    module.delete_ontology_entity_impl(SERVER, KEY, "1", "2")
    module.list_ontology_relations_impl(
        SERVER, KEY, "1", page=2, page_size=5, relation_type="is-a"
    )
    module.create_ontology_relation_impl(SERVER, KEY, "1", {"api_name": "r"})
    module.delete_ontology_relation_impl(SERVER, KEY, "1", "2")

    assert len(transport) == 13


def test_entity_pagination_preserves_filters_and_total(monkeypatch):
    from ext_components.aidp.services import aidp_ontology_domain_service as module

    row = {"entity_id": "42", "api_name": "Phone"}

    def request(server, key, method, path, *, operation, params):
        assert method == "GET" and path.endswith("/7/Entities")
        assert params == {"page": 2, "page_size": 1, "keyword": "Phone", "kind": "entity"}
        return {"value": [row], "total_count": 3, "next_link": "page-3"}

    monkeypatch.setattr(module, "_ontology_request", request)
    result = module.list_ontology_entities_impl(
        SERVER, KEY, "7", keyword=" Phone ", kind="entity", page=2, page_size=1
    )
    assert result == {"value": [row], "total_count": 3, "has_more": True}


def test_relation_pagination_normalizes_last_page(monkeypatch):
    from ext_components.aidp.services import aidp_ontology_domain_service as module

    def request(server, key, method, path, *, operation, params):
        assert method == "GET" and path.endswith("/7/Relations")
        assert params == {"page": 2, "page_size": 2, "relation_type": "is-a"}
        return {
            "value": [{"relation_id": 0, "subject_entity": {"entity_id": 4}, "object_entity": {"entity_id": 0}}],
            "total_count": 3,
            "next_link": None,
        }

    monkeypatch.setattr(module, "_ontology_request", request)
    result = module.list_ontology_relations_impl(
        SERVER, KEY, "7", page=2, page_size=2, relation_type="is-a"
    )
    assert result["total_count"] == 3
    assert result["has_more"] is False
    assert result["value"][0]["relation_id"] == "0"
    assert result["value"][0]["object_entity"]["entity_id"] == "0"
    assert result["value"][0]["subject_entity"]["entity_id"] == "4"


def test_domain_delete_tolerates_not_found(transport, monkeypatch):
    from ext_components.aidp.services import aidp_ontology_domain_service as module

    def missing(*args, **kwargs):
        raise module.AppException(
            None, "missing", details={"upstream_status": 404}
        )

    monkeypatch.setattr(module, "_ontology_request", missing)
    assert module.delete_ontology_domain_impl(SERVER, KEY, "1") is True


@pytest.mark.parametrize("task_id", [0, 6])
def test_task_operations(monkeypatch, task_id):
    """The final page keeps the filtered total and normalizes the task ID."""
    module = importlib.import_module(
        "ext_components.aidp.services.aidp_ontology_task_service"
    )

    request = MagicMock(
        side_effect=[
            {"value": [{"id": task_id, "task_type": "ontology_import", "status": "completed"}], "total_count": 6, "next_link": None},
            {"id": task_id, "task_type": "ontology_import", "status": "completed"},
        ]
    )
    monkeypatch.setattr(module, "_ontology_request", request)
    result = module.list_tasks_impl(
        SERVER,
        KEY,
        page=2,
        page_size=5,
        task_type=["ontology_import", "metadata_edit"],
    )
    request.assert_called_once()
    assert request.call_args.kwargs["params"] == {
        "page": 2,
        "page_size": 5,
        "task_type": ["ontology_import", "metadata_edit"],
    }
    assert result["total_count"] == 6
    assert result["has_more"] is False
    assert result["value"][0]["task_id"] == str(task_id)
    assert module.get_task_impl(SERVER, KEY, str(task_id))["task_id"] == str(task_id)
    assert request.call_count == 2


def test_task_list_forwards_array_filter_and_reads_value_envelope(monkeypatch):
    module = importlib.import_module(
        "ext_components.aidp.services.aidp_ontology_task_service"
    )
    captured = {}

    def fake_request(*args, **kwargs):
        captured["params"] = kwargs["params"]
        return {
            "value": [
                {
                    "id": 1,
                    "task_type": "ontology_edit",
                    "status": "completed",
                    "progress": 100,
                    "description": "seed",
                    "error_message": "",
                    "start_time": 1797895913,
                    "end_time": 1797896033,
                },
                {"id": 2, "task_type": "metadata_index_create", "status": "pending"},
            ],
            "next_link": "?page=2&page_size=2",
            "total_count": 4,
        }

    monkeypatch.setattr(module, "_ontology_request", fake_request)
    result = module.list_tasks_impl(
        SERVER,
        KEY,
        page=1,
        page_size=2,
        task_type=["ontology_edit", "metadata_index_create"],
    )

    assert captured["params"] == {
        "page": 1,
        "page_size": 2,
        "task_type": ["ontology_edit", "metadata_index_create"],
    }
    assert result["total_count"] == 4
    assert set(result) == {"value", "total_count", "has_more"}
    assert result["has_more"] is True
    assert [task["task_id"] for task in result["value"]] == ["1", "2"]
    assert result["value"][0]["task_type"] == "ontology_edit"


def test_task_list_omits_empty_array_filter(monkeypatch):
    module = importlib.import_module(
        "ext_components.aidp.services.aidp_ontology_task_service"
    )
    captured = {}

    def fake_request(*args, **kwargs):
        captured["params"] = kwargs["params"]
        return {"value": [], "next_link": None, "total_count": 0}

    monkeypatch.setattr(module, "_ontology_request", fake_request)
    result = module.list_tasks_impl(SERVER, KEY, task_type=["", ""])
    assert result == {"value": [], "total_count": 0, "has_more": False}
    assert captured["params"] == {"page": 1, "page_size": 20}


def test_binding_operations(transport, monkeypatch):
    module = importlib.import_module(
        "ext_components.aidp.services.aidp_ontology_binding_service"
    )

    monkeypatch.setitem(PAYLOAD, "value", [{"kb_id": 0, "domain_id": 1}])
    bindings = module.list_ontology_bindings_impl(SERVER, KEY, domain_id="1", kds_id="0")
    assert bindings == [{"kds_id": "0", "od_id": "1", "binding_type": "ontology"}]
    module.create_ontology_binding_impl(SERVER, KEY, domain_id="1", kds_id="kb")
    module.delete_ontology_binding_impl(SERVER, KEY, domain_id="1", kds_id="kb")
    assert len(transport) == 3


def test_rule_operations(transport):
    module = importlib.import_module(
        "ext_components.aidp.services.aidp_ontology_rule_service"
    )

    module.list_ontology_rules_impl(SERVER, KEY, "1")
    module.count_ontology_rules_impl(SERVER, KEY, "1")
    module.get_ontology_rule_impl(SERVER, KEY, "1", "2")
    module.create_ontology_rule_impl(SERVER, KEY, "1", {"name": "r"})
    module.update_ontology_rule_impl(SERVER, KEY, "1", "2", {"name": "r"})
    module.delete_ontology_rule_impl(SERVER, KEY, "1", "2")
    assert len(transport) == 6


def test_metadata_preserves_zero_id_and_column(monkeypatch):
    module = importlib.import_module("ext_components.aidp.services.aidp_ontology_metadata_service")
    field = {"id": 0, "column_index": 0, "field_name": "f", "field_type": "number"}
    request = MagicMock(return_value={"value": [field], "total_count": 1, "has_next": False})
    monkeypatch.setattr(module, "_ontology_request", request)
    result = module.list_ontology_metadata_fields_impl(SERVER, KEY, "1")
    assert result["value"] == [field]


def test_rules_use_size_with_total_count(monkeypatch):
    module = importlib.import_module("ext_components.aidp.services.aidp_ontology_rule_service")
    request = MagicMock(return_value={"value": [{"rule_id": 0}], "total_count": 3, "next_link": None})
    monkeypatch.setattr(module, "_ontology_request", request)
    result = module.list_ontology_rules_impl(SERVER, KEY, "1", page=2, size=2)
    assert request.call_args.kwargs["params"] == {"page": 2, "size": 2}
    assert result == {"value": [{"rule_id": 0}], "total_count": 3, "has_more": False}


def test_metadata_operations(transport):
    module = importlib.import_module(
        "ext_components.aidp.services.aidp_ontology_metadata_service"
    )

    module.list_ontology_metadata_fields_impl(SERVER, KEY, "1")
    module.create_ontology_metadata_field_impl(
        SERVER, KEY, "1", field_name="f", field_type="string"
    )
    module.rename_ontology_metadata_field_impl(
        SERVER, KEY, "1", metadata_id="2", new_field_name="new"
    )
    module.delete_ontology_metadata_field_impl(SERVER, KEY, "1", "2")
    module.export_chunk_metadata_impl(SERVER, KEY, "1", kds_id=3, chunk_id=4)
    module.import_chunk_metadata_impl(
        SERVER,
        KEY,
        "1",
        kds_id=3,
        metadata_json={"f": "v"},
        chunk_id_list=[4],
    )
    module.batch_unbind_metadata_sync_impl(SERVER, KEY, "1", metadata_ids=[2])
    assert len(transport) >= 7
