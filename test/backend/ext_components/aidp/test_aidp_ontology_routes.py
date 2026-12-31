# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Route-level coverage for the ontology proxy using the shared management app."""

from __future__ import annotations

import copy
import importlib
from unittest.mock import MagicMock

import httpx
import pytest
from pydantic import TypeAdapter, ValidationError

from test.ext_components.aidp.test_aidp_mgmt_app import (  # noqa: F401
    _bearer,
    _client,
    _isolated_imports,
    configure_aidp_constants,
)

pytestmark = pytest.mark.usefixtures("configure_aidp_constants")

_TRANSPORT_PAYLOAD = {
    "domain": {"id": 1, "name": "Demo"},
    "metadata_id": 2,
    "field_name": "g",
    "value": [
        {
            "id": 1,
            "name": "Demo",
            "domain_id": 1,
            "api_name": "Phone",
        }
    ],
    "next_link": None,
    "total": 1,
    "total_count": 1,
    "folder_path": "/",
}


@pytest.fixture(autouse=True)
def _load_ontology_modules():
    global ontology_common, ontology_models, ontology_validation
    from ext_components.aidp.apps import aidp_ontology_models as models_module
    from ext_components.aidp.apps import aidp_ontology_validation as validation_module
    from ext_components.aidp.services import aidp_ontology_common as common_module

    ontology_common = common_module
    ontology_models = models_module
    ontology_validation = validation_module


@pytest.fixture(autouse=True)
def _stub_ontology_transport(monkeypatch):
    for name in (
        "aidp_ontology_domain_service",
        "aidp_ontology_task_service",
        "aidp_ontology_binding_service",
        "aidp_ontology_rule_service",
        "aidp_ontology_metadata_service",
    ):
        module = importlib.import_module(f"ext_components.aidp.services.{name}")
        monkeypatch.setattr(
            module, "_ontology_request", lambda *a, **kw: copy.deepcopy(_TRANSPORT_PAYLOAD)
        )


@pytest.mark.parametrize("value", [1, 0])
def test_list_domains_route(monkeypatch, value):
    from ext_components.aidp.apps import aidp_ontology_domain_routes as routes

    monkeypatch.setattr(
        routes,
        "list_ontology_domains_impl",
        lambda *a, **kw: {
            "value": [{"domain_id": value, "name": "Demo", "description": "d", "create_time": 0}],
            "total_count": 1,
            "has_more": False,
        },
    )
    monkeypatch.setattr(
        routes, "list_ontology_bindings_impl", lambda *a, **kw: [{"kds_id": "kb"}]
    )
    response = _client().get(
        "/aidp-mgmt/ontology/domains?page=1&page_size=20", headers=_bearer()
    )
    assert response.status_code == 200
    row, = response.json()["value"]
    assert row["domain_id"] == str(value)
    assert row["bound_kb_count"] == 1
    assert row["create_time"] == 0


@pytest.mark.parametrize("resource,default_size", [("entities", 20), ("relations", 100)])
def test_ontology_page_size(monkeypatch, resource, default_size):
    from ext_components.aidp.services import aidp_ontology_domain_service as service

    request = MagicMock(return_value={"value": [], "total_count": 0, "next_link": None})
    monkeypatch.setattr(service, "_ontology_request", request)
    url = f"/aidp-mgmt/ontology/domains/7/{resource}"
    client = _client()
    response = client.get(url, params={"page": 2, "page_size": 7}, headers=_bearer())
    assert response.status_code == 200
    assert request.call_args.kwargs["params"] == {"page": 2, "page_size": 7}
    assert response.json() == {"value": [], "total_count": 0, "has_more": False}
    invalid = client.get(url, params={"page_size": 101}, headers=_bearer())
    assert invalid.status_code == 422
    request.assert_called_once()

    # FastAPI ignores unknown query parameters. Only page_size sets the page length.
    response = client.get(url, params={"size": 7}, headers=_bearer())
    assert response.status_code == 200
    assert request.call_args.kwargs["params"] == {"page": 1, "page_size": default_size}


def _allow_manager(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_validation as validation

    monkeypatch.setattr(
        validation, "get_user_role_by_tenant", lambda *_a, **_kw: ["ADMIN"]
    )


def _patch_domain_helpers(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_domain_routes as routes

    async def binding_count(*_args, **_kwargs):
        return 1

    async def reconcile(*_a, **_kw):
        return None

    monkeypatch.setattr(routes, "_binding_count", binding_count)
    monkeypatch.setattr(routes, "_add_entity_relation", reconcile)
    monkeypatch.setattr(routes, "_remove_entity_relation", reconcile)
    return routes


def test_domain_crud_routes(monkeypatch):
    routes = _patch_domain_helpers(monkeypatch)
    _allow_manager(monkeypatch)
    monkeypatch.setattr(
        routes, "create_ontology_domain_impl", lambda *a, **kw: {"domain_id": 1}
    )
    monkeypatch.setattr(
        routes, "update_ontology_domain_impl", lambda *a, **kw: {"id": 1}
    )
    monkeypatch.setattr(
        routes, "delete_ontology_domain_impl", lambda *a, **kw: True
    )
    monkeypatch.setattr(
        routes, "get_ontology_domain_impl", lambda *a, **kw: {"id": 1}
    )
    monkeypatch.setattr(
        routes,
        "list_ontology_entities_impl",
        lambda *a, **kw: {"value": [], "total_count": 0},
    )
    monkeypatch.setattr(
        routes,
        "list_ontology_metadata_fields_impl",
        lambda *a, **kw: {"value": [], "total_count": 0},
    )

    client = _client()
    assert client.post(
        "/aidp-mgmt/ontology/domains",
        headers=_bearer(),
        json={"name": "Demo", "description": "d"},
    ).status_code == 200
    assert client.get(
        "/aidp-mgmt/ontology/domains/1", headers=_bearer()
    ).status_code == 200
    assert client.patch(
        "/aidp-mgmt/ontology/domains/1",
        headers=_bearer(),
        json={"description": "new"},
    ).status_code == 200
    assert client.delete(
        "/aidp-mgmt/ontology/domains/1", headers=_bearer()
    ).status_code == 200


def test_entity_and_relation_routes(monkeypatch):
    routes = _patch_domain_helpers(monkeypatch)
    _allow_manager(monkeypatch)
    monkeypatch.setattr(
        routes,
        "list_ontology_entities_impl",
        lambda *a, **kw: {
            "value": [{"id": 0, "api_name": "Phone"}],
            "total_count": 1,
            "has_more": False,
        },
    )
    monkeypatch.setattr(
        routes, "get_ontology_entity_impl", lambda *a, **kw: {"api_name": "Phone", "properties": []}
    )
    monkeypatch.setattr(
        routes,
        "create_ontology_entity_impl",
        lambda *a, **kw: {"entity_id": "1"},
    )
    monkeypatch.setattr(
        routes,
        "update_ontology_entity_impl",
        lambda *a, **kw: {"id": 2, "name": "Phone"},
    )
    monkeypatch.setattr(
        routes, "delete_ontology_entity_impl", lambda *a, **kw: True
    )
    monkeypatch.setattr(
        routes,
        "list_ontology_relations_impl",
        lambda *a, **kw: {"value": [], "total_count": 0},
    )
    monkeypatch.setattr(
        routes,
        "create_ontology_relation_impl",
        lambda *a, **kw: {"relation_id": 0},
    )
    monkeypatch.setattr(
        routes, "delete_ontology_relation_impl", lambda *a, **kw: True
    )

    client = _client()
    assert client.get(
        "/aidp-mgmt/ontology/domains/1/entities", headers=_bearer()
    ).status_code == 200
    assert client.post(
        "/aidp-mgmt/ontology/domains/1/entities",
        headers=_bearer(),
        json={"api_name": "Phone", "display_name": "Phone"},
    ).status_code == 200
    assert client.get(
        "/aidp-mgmt/ontology/domains/1/entities/2", headers=_bearer()
    ).status_code == 200
    assert client.patch(
        "/aidp-mgmt/ontology/domains/1/entities/2",
        headers=_bearer(),
        json={"display_name": "P"},
    ).status_code == 200
    assert client.delete(
        "/aidp-mgmt/ontology/domains/1/entities/2", headers=_bearer()
    ).status_code == 200
    assert client.get(
        "/aidp-mgmt/ontology/domains/1/relations", headers=_bearer()
    ).status_code == 200
    created = client.put(
        "/aidp-mgmt/ontology/domains/1/relations",
        headers=_bearer(),
        json={
            "api_name": "is-a",
            "display_name": "is-a",
            "source_kind": "entity",
            "source_id": "1",
            "object_kind": "type",
            "object_id": "2",
        },
    )
    assert created.status_code == 200
    assert created.json()["relation_id"] == "0"
    assert client.delete(
        "/aidp-mgmt/ontology/domains/1/relations/2", headers=_bearer()
    ).status_code == 200


@pytest.mark.parametrize("method", ["PATCH", "DELETE"])
def test_metadata_zero_id_is_not_confused_with_a_field_name(monkeypatch, method):
    from ext_components.aidp.apps import aidp_ontology_metadata_routes as routes
    from ext_components.aidp.services import aidp_ontology_metadata_service as service

    _allow_manager(monkeypatch)

    async def load_fields(*_args, **_kwargs):
        return [
            {"id": 42, "field_name": "0", "field_type": "number"},
            {"id": 0, "field_name": "a" * 64, "field_type": "string"},
        ]

    monkeypatch.setattr(routes, "_load_metadata_fields", load_fields)
    receipt = {"metadata_id": 0, "field_name": "renamed", "updated": True}
    upstream = MagicMock(return_value=receipt if method == "PATCH" else {"deleted": True})
    monkeypatch.setattr(service, "_ontology_request", upstream)
    path = "/aidp-mgmt/ontology/domains/1/metadata-fields/0"
    if method == "PATCH":
        response = _client().patch(path, headers=_bearer(), json={"new_field_name": "renamed"})
        assert response.status_code == 200
        assert response.json()["field_name"] == "renamed"
        assert upstream.call_args.kwargs["json_body"] == {"fieldName": "renamed"}
    else:
        response = _client().delete(path, headers=_bearer())
        assert response.status_code == 200
        assert response.json()["deleted"] is True
    upstream.assert_called_once()
    assert upstream.call_args.args[2] == method
    assert upstream.call_args.args[3].endswith("/OntologyDomain/1/Metadata/0")


def test_metadata_routes(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_metadata_routes as routes

    _allow_manager(monkeypatch)
    monkeypatch.setattr(routes.perms, "require_permission", lambda *a, **kw: None)
    async def load_fields(*_a, **_kw):
        return [{"id": 2, "field_name": "f", "field_type": "string"}]

    monkeypatch.setattr(routes, "_load_metadata_fields", load_fields)
    monkeypatch.setattr(
        routes,
        "_find_metadata_field",
        lambda _fields, ref: {"id": 2, "field_name": "f", "field_type": "string"}
        if str(ref) in ("2", "f")
        else None,
    )

    client = _client()
    assert client.get(
        "/aidp-mgmt/ontology/domains/1/metadata-fields", headers=_bearer()
    ).status_code == 200
    monkeypatch.setattr(
        routes,
        "create_ontology_metadata_field_impl",
        lambda *a, **kw: {"metadata_id": 0, "column_index": 0, "field_name": "g", "field_type": "string"},
    )
    created = client.post(
        "/aidp-mgmt/ontology/domains/1/metadata-fields",
        headers=_bearer(),
        json={"field_name": "g", "field_type": "string"},
    )
    assert created.status_code == 200
    assert created.json()["id"] == 0
    assert created.json()["column_index"] == 0
    assert client.patch(
        "/aidp-mgmt/ontology/domains/1/metadata-fields/2",
        headers=_bearer(),
        json={"new_field_name": "g"},
    ).status_code == 200
    assert client.delete(
        "/aidp-mgmt/ontology/domains/1/metadata-fields/2", headers=_bearer()
    ).status_code == 200
    assert client.post(
        "/aidp-mgmt/ontology/domains/1/chunks/metadata/export",
        headers=_bearer(),
        json={"kds_id": 1, "chunk_id": 2},
    ).status_code == 200
    assert client.post(
        "/aidp-mgmt/ontology/domains/1/chunks/metadata/import",
        headers=_bearer(),
        json={"kds_id": 1, "metadata_json": {"f": "v"}, "chunk_id_list": [2]},
    ).status_code == 200
    assert client.post(
        "/aidp-mgmt/ontology/domains/1/metadata/batch-unbind-sync",
        headers=_bearer(),
        json={"metadata_id_list": [2]},
    ).status_code == 200
    assert client.post(
        "/aidp-mgmt/ontology/tags/sync",
        headers=_bearer(),
        json={"kb_ids": [1]},
    ).status_code == 200


def test_rule_and_task_routes(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_rule_routes as rules
    from ext_components.aidp.apps import aidp_ontology_task_routes as tasks
    from ext_components.aidp.services import aidp_ontology_task_service as task_service

    _allow_manager(monkeypatch)
    monkeypatch.setattr(
        rules,
        "list_ontology_rules_impl",
        lambda *a, **kw: {"value": [], "total_count": 0},
    )
    monkeypatch.setattr(
        rules, "count_ontology_rules_impl", lambda *a, **kw: 1
    )
    monkeypatch.setattr(
        rules, "get_ontology_rule_impl", lambda *a, **kw: {"rule_id": 0, "created_time": 0}
    )
    monkeypatch.setattr(
        rules, "create_ontology_rule_impl", lambda *a, **kw: {"rule_id": "2"}
    )
    monkeypatch.setattr(
        rules, "update_ontology_rule_impl", lambda *a, **kw: {"rule_id": "2"}
    )
    monkeypatch.setattr(
        rules, "delete_ontology_rule_impl", lambda *a, **kw: True
    )
    task_request = MagicMock(return_value={"value": [], "next_link": None, "total_count": 0})
    monkeypatch.setattr(task_service, "_ontology_request", task_request)
    monkeypatch.setattr(tasks, "get_task_impl", lambda *a, **kw: {"task_id": "1"})

    client = _client()
    assert client.get(
        "/aidp-mgmt/ontology/domains/1/rules", headers=_bearer()
    ).status_code == 200
    assert client.get(
        "/aidp-mgmt/ontology/domains/1/rules/count", headers=_bearer()
    ).status_code == 200
    rule = client.get("/aidp-mgmt/ontology/domains/1/rules/0", headers=_bearer())
    assert rule.status_code == 200
    assert rule.json()["rule_id"] == "0"
    assert rule.json()["created_at"] == 0
    rule_body = {
        "name": "r",
        "description": "",
        "enabled": True,
        "condition": {"type": "json", "value": {"logical_operator": "and", "conditions": []}},
        "action": {"type": "json", "value": {"effect_mode": "add", "coefficient": 0.1}},
    }
    assert client.put(
        "/aidp-mgmt/ontology/domains/1/rules",
        headers=_bearer(),
        json=rule_body,
    ).status_code == 200
    assert client.patch(
        "/aidp-mgmt/ontology/domains/1/rules/2",
        headers=_bearer(),
        json=rule_body,
    ).status_code == 200
    assert client.delete(
        "/aidp-mgmt/ontology/domains/1/rules/2", headers=_bearer()
    ).status_code == 200
    response = client.get(
        "/aidp-mgmt/ontology/tasks?page=1&page_size=20", headers=_bearer()
    )
    assert response.status_code == 200
    assert response.json() == {"value": [], "total_count": 0, "has_more": False}
    assert task_request.call_args.kwargs["params"] == {"page": 1, "page_size": 20}
    assert client.get(
        "/aidp-mgmt/ontology/tasks?page=2&page_size=5"
        "&task_type=ontology_import&task_type=metadata_edit",
        headers=_bearer(),
    ).status_code == 200
    assert task_request.call_args.kwargs["params"] == {
        "page": 2,
        "page_size": 5,
        "task_type": ["ontology_import", "metadata_edit"],
    }
    assert client.get(
        f"/aidp-mgmt/ontology/tasks?task_type={'a' * 65}", headers=_bearer()
    ).status_code == 422
    assert client.get(
        "/aidp-mgmt/ontology/tasks/1", headers=_bearer()
    ).status_code == 200


def test_task_list_surfaces_aidp_error_message(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_task_routes as tasks

    _allow_manager(monkeypatch)

    def failing_list(*args, **kwargs):
        raise ontology_common.AppException(
            ontology_common.ErrorCode.AIDP_SERVICE_ERROR,
            "upstream task list failed",
            details={"upstream_code": 141820, "upstream_status": 500},
        )

    monkeypatch.setattr(tasks, "list_tasks_impl", failing_list)
    response = _client().get(
        "/aidp-mgmt/ontology/tasks?page=1&page_size=20", headers=_bearer()
    )
    assert response.status_code == 502
    assert response.json()["message"] == "upstream task list failed"
    assert response.json()["details"]["upstream_code"] == 141820


@pytest.mark.parametrize(("status", "code", "expected"), [
    (409, 1025, "COMMON_RESOURCE_ALREADY_EXISTS"),
    (409, 1774, "COMMON_PARAMETER_INVALID"),
    (500, 1774, "AIDP_SERVICE_ERROR"),
])
@pytest.mark.parametrize("nested", [False, True])
def test_export_preserves_http_error_message(monkeypatch, client, status, code, expected, nested):
    _allow_manager(monkeypatch)
    error = {"code": code, "message": "Tagging task 42 is running"}
    client.request.return_value = _response(status, json_body={"error": error} if nested else error)
    response = _client().post(
        "/aidp-mgmt/ontology/domains/1/export",
        headers=_bearer(),
        json={"include_properties": True, "include_relations": True},
    )
    assert response.is_error
    assert response.json()["code"] == ontology_common.ErrorCode[expected].value
    assert response.json()["message"] == error["message"]


@pytest.mark.parametrize("name", ["error_message", "error_msg", "error", "code"])
def test_export_accepts_domain_named_like_error_field(monkeypatch, name):
    from ext_components.aidp.apps import aidp_ontology_batch_routes as routes

    _allow_manager(monkeypatch)
    document = {name: {"types": [], "entities": [], "relations": []}}
    monkeypatch.setattr(routes, "export_ontology_impl", lambda *a, **kw: document)
    monkeypatch.setattr(routes, "get_ontology_domain_impl", lambda *a, **kw: {"name": name})
    response = _client().post("/aidp-mgmt/ontology/domains/1/export", headers=_bearer(), json={})
    assert response.status_code == 200
    assert name in response.text


def test_batch_routes(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_batch_routes as routes

    _allow_manager(monkeypatch)
    monkeypatch.setattr(
        routes,
        "export_ontology_impl",
        lambda *a, **kw: {"Demo": {"types": [], "entities": [], "relations": []}},
    )
    monkeypatch.setattr(
        routes,
        "get_ontology_domain_impl",
        lambda *a, **kw: {"name": "Demo"},
    )
    monkeypatch.setattr(
        routes,
        "import_ontology_impl",
        lambda *a, **kw: {
            "execution_mode": "sync",
            "task_id": None,
            "result": {
                "imported_count": 0, "failed_count": 0, "skipped_count": 0,
                "relation_imported": 0, "relation_failed": 0,
            },
        },
    )

    client = _client()
    assert client.post(
        "/aidp-mgmt/ontology/domains/1/export",
        headers=_bearer(),
        json={"include_properties": True, "include_relations": True},
    ).status_code == 200
    assert client.post(
        "/aidp-mgmt/ontology/domains/1/import",
        headers=_bearer(),
        json={
            "file_name": "demo.json",
            "document": {
                "Demo": {"types": [], "entities": [], "relations": []}
            },
        },
    ).status_code == 200


def test_binding_routes(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_binding_routes as routes

    _allow_manager(monkeypatch)
    monkeypatch.setattr(routes.perms, "require_permission", lambda *a, **kw: None)

    async def load_bindings(*_a, **_kw):
        return [{"kds_id": "kb", "od_id": "1"}]

    async def domain_names(*_a, **_kw):
        return {"1": "Demo"}

    monkeypatch.setattr(routes, "_load_bindings", load_bindings)
    monkeypatch.setattr(routes, "_domain_names", domain_names)
    monkeypatch.setattr(
        routes,
        "_enrich_bindings_sync",
        lambda rows, *_a, **_kw: [{**row, "kds_name": "KB"} for row in rows],
    )
    monkeypatch.setattr(
        routes, "get_ontology_domain_impl", lambda *a, **kw: {"id": 1}
    )
    monkeypatch.setattr(
        routes, "get_aidp_kb_impl", lambda *a, **kw: {"bind_lib_type": None}
    )
    monkeypatch.setattr(
        routes, "create_ontology_binding_impl", lambda *a, **kw: {}
    )
    monkeypatch.setattr(
        routes,
        "delete_ontology_binding_impl",
        lambda *a, **kw: {},
    )

    client = _client()
    assert client.get(
        "/aidp-mgmt/ontology/domains/1/bindings", headers=_bearer()
    ).status_code == 200
    assert client.post(
        "/aidp-mgmt/ontology/domains/1/bindings",
        headers=_bearer(),
        json={"kb_id": "kb"},
    ).status_code == 200
    assert client.put(
        "/aidp-mgmt/ontology/domains/1/bindings",
        headers=_bearer(),
        json={"kb_id": "kb"},
    ).status_code == 200
    assert client.delete(
        "/aidp-mgmt/ontology/domains/1/bindings/kb", headers=_bearer()
    ).status_code == 200


def _response(status: int, *, json_body=None, content: bytes | None = None):
    request = httpx.Request("GET", "http://aidp.example/x")
    if json_body is not None:
        return httpx.Response(status, json=json_body, request=request)
    return httpx.Response(status, content=content or b"", request=request)


@pytest.fixture
def client(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(
        ontology_common.http_client_manager,
        "get_sync_client",
        MagicMock(return_value=client),
    )
    monkeypatch.setattr(
        ontology_common, "_request_with_retry", lambda request_fn, context: request_fn()
    )
    return client


def test_path_and_domain_id_helpers():
    assert ontology_common._get_ontology_path("t1").endswith("/Tenants/t1/OntologyDomain")
    assert ontology_common._domain_id_value("42") == 42


def test_request_returns_json_and_empty_body(client):
    client.request.return_value = _response(200, json_body={"ok": True})
    assert ontology_common._ontology_request("http://aidp.example", "key", "GET", "/x", operation="op") == {"ok": True}

    client.request.return_value = _response(204)
    assert ontology_common._ontology_request("http://aidp.example", "key", "GET", "/x", operation="op") == {}


def test_request_rejects_non_json(client):
    client.request.return_value = _response(200, content=b"not json")
    with pytest.raises(ontology_common.AppException) as error:
        ontology_common._ontology_request("http://aidp.example", "key", "GET", "/x", operation="op")
    assert error.value.error_code == ontology_common.ErrorCode.AIDP_RESPONSE_ERROR


def test_request_maps_business_and_client_errors(client):
    client.request.return_value = _response(
        409,
        json_body={"error": {"code": 1025, "message": "exists"}},
    )
    with pytest.raises(ontology_common.AppException) as error:
        ontology_common._ontology_request("http://aidp.example", "key", "GET", "/x", operation="op")
    assert error.value.error_code == ontology_common.ErrorCode.COMMON_RESOURCE_ALREADY_EXISTS

    client.request.return_value = _response(404, json_body={"message": "missing"})
    with pytest.raises(ontology_common.AppException) as error:
        ontology_common._ontology_request("http://aidp.example", "key", "GET", "/x", operation="op")
    assert error.value.error_code == ontology_common.ErrorCode.COMMON_RESOURCE_NOT_FOUND


def test_request_maps_connection_error(client):
    client.request.side_effect = httpx.ConnectError("down")
    with pytest.raises(ontology_common.AppException) as error:
        ontology_common._ontology_request("http://aidp.example", "key", "GET", "/x", operation="op")
    assert error.value.error_code == ontology_common.ErrorCode.AIDP_CONNECTION_ERROR


@pytest.mark.parametrize(
    "page,total,expected_more",
    [(1, 0, False), (1, 2, False), (1, 3, True), (2, 3, False), (2, 4, False), (3, 4, False)],
)
def test_list_envelope_uses_requested_page_and_total(page, total, expected_more):
    page_size = 2
    values = [{"id": i} for i in range((page - 1) * page_size, min(total, page * page_size))]
    payload = {"value": values, "total_count": total, "next_link": "unused"}
    assert ontology_common._list_envelope(payload, page=page, page_size=page_size) == {
        "value": values, "total_count": total, "has_more": expected_more,
    }


def test_domain_and_entity_updates_require_a_change():
    with pytest.raises(ValidationError):
        ontology_models.OntologyDomainUpdateRequest()
    with pytest.raises(ValidationError):
        ontology_models.OntologyEntityUpdateRequest()


def test_entity_create_rejects_duplicate_property_names():
    with pytest.raises(ValidationError):
        ontology_models.OntologyEntityCreateRequest(
            api_name="Phone",
            properties=[
                {"api_name": "price"},
                {"api_name": "price"},
            ],
        )


def test_entity_create_defaults_display_name_and_property_type():
    entity = ontology_models.OntologyEntityCreateRequest(
        api_name="Phone", properties=[{"api_name": "price"}]
    )
    assert entity.display_name is None
    assert entity.properties[0].data_type == "string"


def test_binding_and_relation_validation():
    assert ontology_models.OntologyBindingRequest(kb_id=" kb ").target_kb_id == "kb"
    assert ontology_models.OntologyEntityUpdateRequest(
        removed_relation_ids=["8"]
    ).removed_relation_ids == ["8"]
    with pytest.raises(ValidationError):
        ontology_models.OntologyEntityUpdateRequest(
            relation_additions=[{"relation": "is", "source_id": "1"}]
        )
    with pytest.raises(ValidationError):
        ontology_models.OntologyRelationRequest(
            api_name="related",
            display_name="related",
            source_kind="entity",
            source_id="1",
            object_kind="type",
            object_id="2",
        )


def test_metadata_json_boundaries():
    assert ontology_validation._validate_metadata_json({"f": "v"}) == {"f": "v"}
    assert ontology_validation._validate_metadata_json({"f": None}) == {"f": None}
    with pytest.raises(ValueError):
        ontology_validation._validate_metadata_json({})
    with pytest.raises(ValueError):
        ontology_validation._validate_metadata_json({f"f{i}": "v" for i in range(21)})


def test_metadata_json_keeps_number_values_and_strings():
    adapter = TypeAdapter(ontology_validation.MetadataJson)
    values = {"year": 2025, "ratio": 3.5, "zero": 0, "code": "0025", "date": "2026-12-12", "deleted": None}
    data = adapter.validate_python(values)
    assert data == values
    assert type(data["year"]) is int
    assert type(data["ratio"]) is float
    for invalid in (True, False, float("nan"), float("inf")):
        with pytest.raises(ValidationError):
            adapter.validate_python({"year": invalid})


@pytest.mark.parametrize("field_type", ["MetadataFieldName", "MetadataKey"])
def test_metadata_field_limit_is_inclusive_utf8_bytes(field_type):
    adapter = TypeAdapter(getattr(ontology_validation, field_type))
    for name in ("a" * 64, "中" * 21 + "a"):
        assert adapter.validate_python(name) == name
        with pytest.raises(ValidationError):
            adapter.validate_python(name + "a")


def test_utf8_byte_validator():
    validate = ontology_validation._utf8_max_bytes(4)
    assert validate("abc") == "abc"
    with pytest.raises(ValueError):
        validate("中文")



def test_ontology_write_requires_manager(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_validation as validation

    monkeypatch.setattr(
        validation, "get_user_role_by_tenant", lambda *_a, **_kw: ["DEV"]
    )
    response = _client().post(
        "/aidp-mgmt/ontology/domains",
        headers=_bearer(),
        json={"name": "Demo"},
    )
    assert response.status_code == 403


def test_domain_path_and_metadata_errors(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_metadata_routes as routes

    _allow_manager(monkeypatch)
    monkeypatch.setattr(routes.perms, "require_permission", lambda *a, **kw: None)

    async def load_fields(*_a, **_kw):
        return [{"id": 2, "field_name": "f", "field_type": "string"}]

    monkeypatch.setattr(routes, "_load_metadata_fields", load_fields)
    monkeypatch.setattr(
        routes,
        "_find_metadata_field",
        lambda _fields, ref: None,
    )
    client = _client()
    assert client.get(
        "/aidp-mgmt/ontology/domains/not-a-number", headers=_bearer()
    ).status_code == 422
    assert client.post(
        "/aidp-mgmt/ontology/domains/1/metadata-fields",
        headers=_bearer(),
        json={"field_name": "f", "field_type": "string"},
    ).status_code == 400
    assert client.delete(
        "/aidp-mgmt/ontology/domains/1/metadata-fields/f", headers=_bearer()
    ).status_code == 400


def test_zero_task_id_is_an_async_acknowledgment(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_batch_routes as routes

    _allow_manager(monkeypatch)
    monkeypatch.setattr(routes, "get_ontology_domain_impl", lambda *a, **kw: {"name": "Demo"})
    monkeypatch.setattr(routes, "export_ontology_impl", lambda *a, **kw: {"task_id": 0})
    monkeypatch.setattr(routes, "import_ontology_impl", lambda *a, **kw: {"execution_mode": "async", "task_id": 0, "result": None})
    client = _client()
    url = "/aidp-mgmt/ontology/domains/1"
    document = {"Demo": {"entities": [{"api_name": "Phone"}]}}
    for route, body in [("export", {}), ("import", {"file_name": "demo.json", "document": document})]:
        response = client.post(f"{url}/{route}", headers=_bearer(), json=body)
        assert response.status_code == 200
        result = response.json()
        assert result["accepted"] is True
        assert result["task_id"] == "0"
        assert "data" not in result and "imported_count" not in result


def test_batch_async_and_invalid_import(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_batch_routes as routes

    _allow_manager(monkeypatch)
    monkeypatch.setattr(
        routes,
        "export_ontology_impl",
        lambda *a, **kw: {"task_id": 1, "status": "pending"},
    )
    monkeypatch.setattr(
        routes, "get_ontology_domain_impl", lambda *a, **kw: {"name": "Demo"}
    )
    client = _client()
    assert client.post(
        "/aidp-mgmt/ontology/domains/1/export",
        headers=_bearer(),
        json={"include_properties": True, "include_relations": True},
    ).status_code == 200
    assert client.post(
        "/aidp-mgmt/ontology/domains/1/import",
        headers=_bearer(),
        json={"file_name": "bad.json", "document": {"Demo": {"types": "bad"}}},
    ).status_code == 400


def test_domain_count_failures_degrade(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_domain_routes as routes

    _allow_manager(monkeypatch)

    async def failing_count(*_args, **_kwargs):
        raise routes.AppException(_Code(), "down")

    monkeypatch.setattr(routes, "_binding_count", failing_count)
    monkeypatch.setattr(
        routes,
        "list_ontology_domains_impl",
        lambda *a, **kw: {
            "value": [{"domain_id": 1, "name": "Demo"}],
            "total_count": 1,
        },
    )
    monkeypatch.setattr(
        routes,
        "list_ontology_bindings_impl",
        lambda *a, **kw: (_ for _ in ()).throw(routes.AppException(None, "down")),
    )
    assert _client().get(
        "/aidp-mgmt/ontology/domains", headers=_bearer()
    ).status_code == 200

    monkeypatch.setattr(routes, "_binding_count", lambda *_a, **_kw: _async(1))
    monkeypatch.setattr(
        routes,
        "get_ontology_domain_impl",
        lambda *a, **kw: {"id": 1, "name": "Demo"},
    )
    monkeypatch.setattr(
        routes,
        "list_ontology_entities_impl",
        lambda *a, **kw: (_ for _ in ()).throw(routes.AppException(None, "down")),
    )
    monkeypatch.setattr(
        routes,
        "list_ontology_metadata_fields_impl",
        lambda *a, **kw: (_ for _ in ()).throw(routes.AppException(None, "down")),
    )
    assert _client().get(
        "/aidp-mgmt/ontology/domains/1", headers=_bearer()
    ).status_code == 200


@pytest.mark.parametrize(
    "kind, created, expected_id",
    [("entity", {"entity_id": 10}, "10"), ("entity", {"entity_id": 0}, "0")],
)
def test_entity_create_writes_relations_using_kind_id(monkeypatch, kind, created, expected_id):
    from ext_components.aidp.apps import aidp_ontology_domain_routes as routes

    _allow_manager(monkeypatch)
    captured: dict = {}
    additions: list[tuple[str, str, str]] = []

    def create(*args, **_kwargs):
        captured.update(args[3])
        return created

    async def add_relation(*args, **_kwargs):
        additions.append((args[3], args[4], args[5]))

    monkeypatch.setattr(routes, "create_ontology_entity_impl", create)
    monkeypatch.setattr(routes, "_add_entity_relation", add_relation)

    response = _client().post(
        "/aidp-mgmt/ontology/domains/1/entities",
        headers=_bearer(),
        json={
            "kind": kind,
            "api_name": "Phone",
            "properties": [{"api_name": "price", "data_type": "float"}],
            "parent_entities": ["2"],
            "child_entities": ["3"],
            "synonym_entities": ["4"],
        },
    )
    assert response.status_code == 200
    assert response.json()["entity_id"] == expected_id
    assert response.json()["relation_error"] is None
    assert "synonym_entities" not in captured
    assert [item["api_name"] for item in captured["properties"]] == ["price"]
    assert additions == [
        ("is-a", expected_id, "2"),
        ("is-a", "3", expected_id),
        ("is", expected_id, "4"),
    ]


def test_entity_create_reports_partial_relation_writeback(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_domain_routes as routes

    _patch_domain_helpers(monkeypatch)
    _allow_manager(monkeypatch)
    monkeypatch.setattr(
        routes,
        "create_ontology_entity_impl",
        lambda *_a, **_kw: {"entity_id": "1"},
    )

    async def failing_relation(*_args, **_kwargs):
        raise RuntimeError("writeback failed")

    monkeypatch.setattr(routes, "_add_entity_relation", failing_relation)

    created = _client().post(
        "/aidp-mgmt/ontology/domains/1/entities",
        headers=_bearer(),
        json={"api_name": "Phone", "synonym_entities": ["4"]},
    )
    assert created.status_code == 200
    assert created.json()["relation_error"] == routes.ENTITY_RELATION_WRITEBACK_FAILED


def test_entity_update_applies_relation_delta_without_scan(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_domain_routes as routes

    _patch_domain_helpers(monkeypatch)
    _allow_manager(monkeypatch)
    captured: dict = {}
    additions: list[tuple[str, str, str]] = []
    removals: list[str] = []

    def update(*args, **_kwargs):
        captured.update(args[4])
        return {"id": 1, "name": "Phone"}

    async def add_relation(*args, **_kwargs):
        additions.append((args[3], args[4], args[5]))

    async def remove_relation(*args, **_kwargs):
        removals.append(args[3])

    def unexpected_scan(*_args, **_kwargs):
        raise AssertionError("relation update must not read current relations")

    monkeypatch.setattr(routes, "update_ontology_entity_impl", update)
    monkeypatch.setattr(routes, "_add_entity_relation", add_relation)
    monkeypatch.setattr(routes, "_remove_entity_relation", remove_relation)
    monkeypatch.setattr(routes, "list_ontology_relations_impl", unexpected_scan)

    response = _client().patch(
        "/aidp-mgmt/ontology/domains/1/entities/1",
        headers=_bearer(),
        json={
            "display_name": "Phone",
            "relation_additions": [
                {"relation": "is", "source_id": "1", "object_id": "2"},
                {"relation": "is-a", "source_id": "3", "object_id": "1"},
            ],
            "removed_relation_ids": ["8"],
        },
    )
    assert response.status_code == 200
    assert response.json()["relation_error"] is None
    assert "relation_additions" not in captured
    assert "removed_relation_ids" not in captured
    assert additions == [
        ("is", "1", "2"),
        ("is-a", "3", "1"),
    ]
    assert removals == ["8"]


def test_entity_list_owns_relations_and_detail_does_not_scan(monkeypatch):
    from ext_components.aidp.services import aidp_ontology_domain_service as service

    links = {
        "parent_entities": [{"entity_id": 2, "relation_id": 8}],
        "child_entities": [{"entity_id": 3, "relation_id": 9}],
        "synonym_entities": [{"entity_id": 4, "relation_id": 10}],
    }
    properties = [{"api_name": "color", "data_type": "str", "value": "blue"}]
    listing = {"id": 0, "kind": "entity", "api_name": "Phone", "create_time": 0, **links}
    detail = {"api_name": "Phone", "properties": properties, "update_time": 123}
    request = MagicMock(side_effect=[
        {"value": [listing], "total_count": 1, "next_link": None},
        {"entity": detail, "neighbor": []},
    ])
    monkeypatch.setattr(service, "_ontology_request", request)
    client = _client()
    url = "/aidp-mgmt/ontology/domains/7/entities"
    row, = client.get(url, headers=_bearer()).json()["value"]
    assert row["entity_id"] == "0"
    assert row["create_time"] == 0
    assert {key: row[key] for key in links} == links
    result = client.get(f"{url}/0", headers=_bearer()).json()
    assert result["entity_id"] == "0"
    assert result["properties"] == properties
    assert result["update_time"] == 123
    assert not links.keys() & result.keys()
    assert [call.kwargs["operation"] for call in request.call_args_list] == [
        "list-ontology-entities", "get-ontology-entity",
    ]


class _Code:
    value = "000001"


async def _async(value):
    return value


def test_kb_summary_and_chunk_request_validators():
    from ext_components.aidp.apps import aidp_mgmt_app as mgmt

    base = {
        "name": "kb",
        "description": "d",
        "embedding_model": "m",
        "chunk_token_num": 512,
        "chunk_overlap_num": 10,
    }
    created = mgmt.CreateKbRequest(**base, summary_enable=True, summary_model=" llm ")
    assert created.summary_model == "llm"
    assert created.summary_preview is True
    assert mgmt.CreateKbRequest(**base).summary_model is None
    with pytest.raises(ValidationError):
        mgmt.CreateKbRequest(**{**base, "chunk_overlap_num": 300})
    with pytest.raises(ValidationError):
        mgmt.CreateKbRequest(**base, caption_enable=1, vlm_model="")
    with pytest.raises(ValidationError):
        mgmt.CreateKbRequest(**base, summary_enable=True, summary_model="")

    updated = mgmt.UpdateKbRequest(summary_enable=True, summary_model="llm")
    assert updated.summary_preview is True
    with pytest.raises(ValidationError):
        mgmt.UpdateKbRequest(summary_enable=True, summary_model="")
    with pytest.raises(ValidationError):
        mgmt.UpdateKbRequest(chunk_token_num=512, chunk_overlap_num=300)


def test_kb_toggle_normalizers_and_batch_models():
    from ext_components.aidp.apps import aidp_mgmt_app as mgmt

    assert mgmt._coerce_optional_bool(True) is True
    assert mgmt._coerce_optional_bool(1) is True
    assert mgmt._coerce_optional_bool("yes") is True
    assert mgmt._coerce_optional_bool("no") is False
    assert mgmt._coerce_optional_bool("bad") is None
    assert mgmt._normalize_int_toggle(True) == 1
    assert mgmt._normalize_int_toggle(2) == 1
    assert mgmt._normalize_int_toggle("1") == 1
    assert mgmt._normalize_int_toggle("0") == 0

    model = mgmt.KnowledgeBaseBatchReadRequest(kds_ids=[" a ", "a", "b"])
    assert model.kds_ids == ["a", "b"]
    with pytest.raises(ValidationError):
        mgmt.KnowledgeBaseBatchReadRequest(kds_ids=[" ", ""])


def test_batch_read_and_bound_agents_routes(monkeypatch):
    from ext_components.aidp.apps import aidp_mgmt_app as mgmt

    monkeypatch.setattr(
        mgmt,
        "_current_accessible_rows",
        lambda *_a, **_kw: [
            {"kb_id": "kb1", "kds_name": "KB1", "description": "d"},
        ],
    )
    monkeypatch.setattr(mgmt, "_has_kb_card_metadata", lambda row: False)
    monkeypatch.setattr(
        mgmt,
        "_load_cached_kb_detail",
        lambda *_a, **_kw: {"kds_name": "KB1", "description": "d"},
    )
    response = _client().post(
        "/aidp-mgmt/knowledge-bases/batch-read",
        headers=_bearer(),
        json={"kds_ids": ["kb1", "missing"]},
    )
    assert response.status_code == 200
    assert response.json()["value"][0]["kds_id"] == "kb1"

    monkeypatch.setattr(mgmt.perms, "require_permission", lambda *a, **kw: None)
    monkeypatch.setattr(
        mgmt, "get_bound_agents", lambda *_a, **kw: {"agents": [{"id": 1}]}
    )
    bound = _client().get(
        "/aidp-mgmt/knowledge-bases/kb1/bound_agents", headers=_bearer()
    )
    assert bound.status_code == 200


def test_batch_read_degrades_only_visible_kbs_with_unavailable_details(monkeypatch):
    from ext_components.aidp.apps import aidp_mgmt_app as mgmt

    rows = [
        {"kb_id": "ready", "kds_name": "Ready", "description": "cached", "create_time": None, "caption_enable": 0},
        {"kb_id": "offline", "kds_name": "Offline", "description": "fallback"},
    ]
    monkeypatch.setattr(mgmt, "_current_accessible_rows", lambda *_: rows)
    requested = []

    def unavailable(server_url, api_key, kb_id):
        requested.append(kb_id)
        raise mgmt.AppException(mgmt.ErrorCode.AIDP_SERVICE_ERROR, "Unavailable")

    monkeypatch.setattr(mgmt, "_load_cached_kb_detail", unavailable)
    response = _client().post(
        "/aidp-mgmt/knowledge-bases/batch-read",
        headers=_bearer(),
        json={"kds_ids": ["offline", "hidden", "ready"]},
    )
    assert response.status_code == 200
    assert requested == ["offline"]
    assert [(item["kds_id"], item["description"], item["resource_status"]) for item in response.json()["value"]] == [
        ("offline", "fallback", "UNAVAILABLE"),
        ("ready", "cached", "ACTIVE"),
    ]


def test_metadata_search_and_error_branches(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_metadata_routes as routes

    _allow_manager(monkeypatch)
    monkeypatch.setattr(routes.perms, "require_permission", lambda *a, **kw: None)

    async def load_fields(*_a, **_kw):
        return [{"id": 2, "field_name": "f", "field_type": "string"}]

    monkeypatch.setattr(routes, "_load_metadata_fields", load_fields)
    monkeypatch.setattr(
        routes,
        "_find_metadata_field",
        lambda fields, ref: fields[0] if str(ref) in ("2", "f") else None,
    )
    monkeypatch.setattr(
        routes,
        "list_ontology_metadata_fields_impl",
        lambda *a, **kw: {
            "value": [{"id": 2, "field_name": "f", "field_type": "string"}],
            "total_count": 1,
        },
    )
    client = _client()
    listed = client.get(
        "/aidp-mgmt/ontology/domains/1/metadata-fields?page=1&page_size=10&search=f",
        headers=_bearer(),
    )
    assert listed.status_code == 200
    assert listed.json()["total_count"] == 1

    assert client.post(
        "/aidp-mgmt/ontology/domains/1/metadata-fields",
        headers=_bearer(),
        json={"field_name": "f", "field_type": "string"},
    ).status_code == 400
    assert client.patch(
        "/aidp-mgmt/ontology/domains/1/metadata-fields/2",
        headers=_bearer(),
        json={"new_field_name": "f"},
    ).status_code == 400
    assert client.patch(
        "/aidp-mgmt/ontology/domains/1/metadata-fields/missing",
        headers=_bearer(),
        json={"new_field_name": "g"},
    ).status_code == 400


def test_metadata_limit_and_async_acknowledgements(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_metadata_routes as routes

    _allow_manager(monkeypatch)
    monkeypatch.setattr(routes.perms, "require_permission", lambda *a, **kw: None)

    async def full_fields(*_a, **_kw):
        return [{"id": i, "field_name": f"f{i}", "field_type": "string"} for i in range(20)]

    monkeypatch.setattr(routes, "_load_metadata_fields", full_fields)
    assert _client().post(
        "/aidp-mgmt/ontology/domains/1/metadata-fields",
        headers=_bearer(),
        json={"field_name": "new", "field_type": "string"},
    ).status_code == 400

    async def one_field(*_a, **_kw):
        return [{"id": 2, "field_name": "f", "field_type": "string"}]

    monkeypatch.setattr(routes, "_load_metadata_fields", one_field)
    monkeypatch.setattr(
        routes,
        "_find_metadata_field",
        lambda fields, ref: fields[0],
    )
    monkeypatch.setattr(
        routes,
        "rename_ontology_metadata_field_impl",
        lambda *a, **kw: {"metadata_id": 2, "field_name": "g", "updated": True},
    )
    monkeypatch.setattr(
        routes,
        "delete_ontology_metadata_field_impl",
        lambda *a, **kw: {},
    )
    assert _client().patch(
        "/aidp-mgmt/ontology/domains/1/metadata-fields/2",
        headers=_bearer(),
        json={"new_field_name": "g"},
    ).status_code == 200
    assert _client().delete(
        "/aidp-mgmt/ontology/domains/1/metadata-fields/2", headers=_bearer()
    ).status_code == 200


def test_batch_service_functions_and_fallbacks(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_batch_routes as routes

    _allow_manager(monkeypatch)
    calls = []
    monkeypatch.setattr(
        routes,
        "_ontology_request",
        lambda *a, **kw: calls.append((a, kw)) or {"ok": True},
    )
    assert routes.export_ontology_impl("s", "k", "1") == {"ok": True}
    assert routes.import_ontology_impl("s", "k", "1", {"Demo": {}}) == {"ok": True}
    assert len(calls) == 2

    monkeypatch.setattr(
        routes, "export_ontology_impl", lambda *a, **kw: {}
    )
    assert _client().post(
        "/aidp-mgmt/ontology/domains/1/export",
        headers=_bearer(),
        json={"include_properties": True, "include_relations": True},
    ).status_code != 200

    monkeypatch.setattr(
        routes,
        "export_ontology_impl",
        lambda *a, **kw: {"Demo": {}},
    )

    def failing_domain(*_a, **_kw):
        raise routes.AppException(_Code(), "down")

    monkeypatch.setattr(routes, "get_ontology_domain_impl", failing_domain)
    assert _client().post(
        "/aidp-mgmt/ontology/domains/1/export",
        headers=_bearer(),
        json={"include_properties": True, "include_relations": True},
    ).status_code == 200

    assert _client().post(
        "/aidp-mgmt/ontology/domains/1/import",
        headers=_bearer(),
        json={"file_name": "x.json", "document": {"Demo": {}}},
    ).status_code == 400

    monkeypatch.setattr(
        routes, "get_ontology_domain_impl", lambda *a, **kw: {"name": "Demo"}
    )
    monkeypatch.setattr(
        routes,
        "import_ontology_impl",
        lambda *a, **kw: {"execution_mode": "async", "task_id": 1, "result": None},
    )
    assert _client().post(
        "/aidp-mgmt/ontology/domains/1/import",
        headers=_bearer(),
        json={
            "file_name": "x.json",
            "document": {"Demo": {"types": [], "entities": [], "relations": []}},
        },
    ).status_code == 200


def test_ontology_request_propagates_upstream_errors(client):
    module = ontology_common
    client.request.return_value = _response(
        400, json_body={"error": {"code": 9999, "message": "bad"}}
    )
    with pytest.raises(module.AppException) as error:
        module._ontology_request("http://aidp.example", "key", "GET", "/x", operation="op")
    assert error.value.details["upstream_code"] == 9999

    client.request.return_value = _response(500, json_body={"error": {"message": "down"}})
    with pytest.raises(module.AppException):
        module._ontology_request("http://aidp.example", "key", "GET", "/x", operation="op")


def test_duplicate_rename(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_metadata_routes as routes

    _allow_manager(monkeypatch)
    monkeypatch.setattr(routes.perms, "require_permission", lambda *a, **kw: None)

    async def fields(*_a, **_kw):
        return [
            {"id": 1, "field_name": "f", "field_type": "string"},
            {"id": 2, "field_name": "g", "field_type": "string"},
        ]

    monkeypatch.setattr(routes, "_load_metadata_fields", fields)
    monkeypatch.setattr(
        routes,
        "_find_metadata_field",
        lambda rows, ref: next(
            (row for row in rows if str(row["id"]) == str(ref) or row["field_name"] == ref),
            None,
        ),
    )
    client = _client()
    assert client.patch(
        "/aidp-mgmt/ontology/domains/1/metadata-fields/1",
        headers=_bearer(),
        json={"new_field_name": "g"},
    ).status_code == 400


def test_empty_domain_list_and_missing_metadata_id(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_domain_routes as domains
    from ext_components.aidp.apps import aidp_ontology_metadata_routes as metadata

    _allow_manager(monkeypatch)
    monkeypatch.setattr(
        domains,
        "list_ontology_domains_impl",
        lambda *a, **kw: {"value": [], "total_count": 0},
    )
    assert _client().get(
        "/aidp-mgmt/ontology/domains", headers=_bearer()
    ).json()["value"] == []

    async def no_id_fields(*_a, **_kw):
        return [{"id": None, "field_name": "f", "field_type": "string"}]

    monkeypatch.setattr(metadata, "_load_metadata_fields", no_id_fields)
    monkeypatch.setattr(
        metadata, "_find_metadata_field", lambda fields, ref: fields[0]
    )
    assert _client().patch(
        "/aidp-mgmt/ontology/domains/1/metadata-fields/1",
        headers=_bearer(),
        json={"new_field_name": "g"},
    ).status_code == 400


def test_metadata_picker_returns_all_fields_in_one_request(monkeypatch):
    from ext_components.aidp.apps import aidp_ontology_metadata_routes as routes

    _allow_manager(monkeypatch)
    rows = [{"field_name": f"field{i}", "field_type": "string"} for i in range(17)]
    rows.extend([
        {"field_name": "全文可检索状态", "field_type": "string"},
        {"field_name": "检索数量", "field_type": "number"},
        {"field_name": "检索日期", "field_type": "date"},
    ])
    list_fields = MagicMock(return_value={"value": rows})
    monkeypatch.setattr(routes, "list_ontology_metadata_fields_impl", list_fields)
    result = _client().get("/aidp-mgmt/ontology/domains/1/metadata-fields", headers=_bearer()).json()
    list_fields.assert_called_once()
    assert list_fields.call_args.kwargs["page"] == 1
    assert list_fields.call_args.kwargs["page_size"] >= len(rows)
    assert result["value"] == rows
    assert result["total_count"] == result["all_count"] == 20
    assert result["has_more"] is False
