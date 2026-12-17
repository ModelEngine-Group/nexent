# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for the v7.1 AIDP management endpoints.

These tests exercise the FastAPI router in ``backend/ext_components/aidp/apps/aidp_mgmt_app.py``
after the permission rewrite. Every handler now:
* parses the Authorization header via ``_auth``,
* enforces the permission matrix via ``require_permission``,
* delegates KB CRUD to the AIDP client while writing permission state to
  ``aidp_kb_permission_t``.

The tests stub the auth helper, the AIDP service layer, and the local DB
CRUD so we can validate request/response semantics without a real Postgres.
"""
from __future__ import annotations

import io
import json
import logging
import os
import sys
import types
from http import HTTPStatus
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../"))
BACKEND_DIR = os.path.join(PROJECT_ROOT, "backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from test.common.module_stubs import capture_module_stubs

_modules_before_stubs = sys.modules.copy()

# --- Module stubs --------------------------------------------------------

def _mod(name):
    m = types.ModuleType(name)
    m.__path__ = []
    return m


nexent_pkg = _mod("nexent")
# Keep unmocked SDK packages importable without relying on prior collection.
nexent_pkg.__path__ = [os.path.join(PROJECT_ROOT, "sdk", "nexent")]
nexent_utils = _mod("nexent.utils")
nexent_http_mgr = _mod("nexent.utils.http_client_manager")
nexent_http_mgr.http_client_manager = MagicMock()
nexent_storage = _mod("nexent.storage")
nexent_storage_factory = _mod("nexent.storage.storage_client_factory")
nexent_storage_factory.create_storage_client_from_config = MagicMock()

services_pkg = _mod("services")
services_pkg.__path__ = [os.path.join(BACKEND_DIR, "services")]
tag_management_service = _mod("management.services.tag.library")
tag_management_service.TagManagementService = MagicMock()


class _MinIOStorageConfig:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


nexent_storage_factory.MinIOStorageConfig = _MinIOStorageConfig

for mod in (nexent_pkg, nexent_utils, nexent_http_mgr, nexent_storage,
            nexent_storage_factory, services_pkg, tag_management_service):
    sys.modules[mod.__name__] = mod

# Register non-prefixed ``database`` / ``infrastructure.rdb.client`` stubs so that
# production modules (which import as ``from infrastructure.rdb.client import ...``)
# resolve to these mocks rather than loading real Minio/Postgres clients.
# Previous ``backend.*``-prefixed keys caused Python to create parallel
# module objects that broke mock patching.
_db_pkg = sys.modules.get("database") or _mod("database")
_db_pkg.__path__ = [os.path.join(BACKEND_DIR, "database")]
_db_client = _mod("infrastructure.rdb.client")
_db_client.MinioClient = MagicMock()
_db_client.PostgresClient = MagicMock()
_db_client.as_dict = lambda obj: dict(obj) if isinstance(obj, dict) else {}
_db_client.get_db_session = MagicMock()
_db_client.filter_property = MagicMock()
_db_client.db_client = MagicMock()
for mod in (_db_pkg, _db_client):
    sys.modules[mod.__name__] = mod

# Production modules under test
from ext_components.aidp.apps import (
    aidp_chunk_routes,
    aidp_mgmt_app,
    aidp_mgmt_common,
    aidp_sensitive_word_routes,
    aidp_summary_routes,
)
from ext_components.aidp.apps.aidp_mgmt_app import (  # noqa: E402
    CreateKbRequest,
    SetPermissionRequest,
    UpdateKbRequest,
    aidp_mgmt_router,
)
from ext_components.aidp.consts.aidp_exceptions import AidpSensitiveWordError  # noqa: E402
from backend.http.server.app_factory import register_exception_handlers

SERVER_URL = "http://aidp.example.com:30081"
API_KEY = "test-aidp-api-key"
USER_ID = "user-test"
TENANT_ID = "tenant-test"


def test_knowledge_base_api_models_expose_the_sensitive_intercept_toggle():
    for model in (CreateKbRequest, UpdateKbRequest, SetPermissionRequest):
        assert "sensitive_intercept_enalbe" not in model.model_fields
    assert CreateKbRequest.model_fields["sensitive_intercept_enable"].default == 0
    assert "sensitive_intercept_enable" in UpdateKbRequest.model_fields


@pytest.mark.parametrize("settings", [
    {"description": "   "},
    {"embedding_model": ""},
    {"embedding_model": "   "},
    {"chunk_token_num": True},
    {"chunk_token_num": 255},
    {"chunk_token_num": 4097},
    {"chunk_overlap_num": 1.5},
    {"chunk_token_num": 512, "chunk_overlap_num": 257},
    {"topk": 1.5},
    {"caption_enable": 1, "vlm_model": ""},
])
def test_creation_rejects_invalid_settings_in_request_model(settings):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        CreateKbRequest(**{"name": "kb", "description": "test", "embedding_model": "bge-m3", **settings})


def test_creation_requires_embedding_and_trims_description():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        CreateKbRequest(name="kb", description="test")
    body = CreateKbRequest(name="kb", description="  test  ", embedding_model="/models/bge-m3")
    assert body.description == "test"
    assert body.chunk_token_num == 512
    assert body.chunk_overlap_num == 51
    assert body.similarity == 0.0
    assert body.vlm_model == ""




@pytest.mark.parametrize("metadata,remote_fails", [
    ({}, False),
    ({"name": "Renamed"}, False),
    ({"description": ""}, False),
    ({"description": "New description"}, True),
])
def test_unified_save_commits_permissions_before_optional_aidp(monkeypatch, metadata, remote_fails):
    from contracts.errors.codes import ErrorCode
    from contracts.errors.exceptions import AppException
    from ext_components.aidp.apps import aidp_mgmt_app
    from ext_components.aidp.services import aidp_kb_update_service as service

    events = []
    monkeypatch.setattr(aidp_mgmt_app.perms, "require_permission", lambda *a, **kw: None)

    def save_local(**kwargs):
        events.append(("local", kwargs))
        return True

    def save_remote(server_url, api_key, kb_id, payload):
        assert events[0][0] == "local"
        assert events[0][1]["ingroup_permission"] == "PRIVATE"
        events.append(("remote", payload))
        if remote_fails:
            raise AppException(ErrorCode.AIDP_CONNECTION_ERROR, "Unavailable")
        return {"kds_name": payload.get("name", "Original"), **payload}

    monkeypatch.setattr(service.perms, "update_permission", save_local)
    monkeypatch.setattr(service, "update_aidp_kb_impl", save_remote)
    response = _client().patch(
        "/aidp-mgmt/aidp-permissions/kb-1", headers=_bearer(),
        json={"ingroup_permission": "PRIVATE", "group_ids": [], **metadata},
    )
    assert response.status_code == 200
    result = response.json()
    assert result["permissions_saved"] is True
    assert result["metadata_status"] == ("failed" if remote_fails else "updated" if metadata else "unchanged")
    assert [payload for kind, payload in events if kind == "remote"] == ([metadata] if metadata else [])


def test_unified_save_local_failure_prevents_aidp(monkeypatch):
    from ext_components.aidp.apps import aidp_mgmt_app
    from ext_components.aidp.services import aidp_kb_update_service as service

    monkeypatch.setattr(aidp_mgmt_app.perms, "require_permission", lambda *a, **kw: None)
    monkeypatch.setattr(service.perms, "update_permission", lambda **kw: False)
    remote_calls = []
    monkeypatch.setattr(service, "update_aidp_kb_impl", lambda *a: remote_calls.append(a))
    response = _client().patch(
        "/aidp-mgmt/aidp-permissions/kb-1", headers=_bearer(),
        json={"ingroup_permission": "PRIVATE", "description": "Changed"},
    )
    assert response.status_code == 404
    assert remote_calls == []


# --- Fixtures -------------------------------------------------------------


@pytest.fixture(autouse=True)
def configure_aidp_constants(monkeypatch, _isolated_imports):
    """Pin AIDP credentials and auth helper behaviour for every test."""
    from ext_components.aidp.apps import aidp_mgmt_app
    from ext_components.aidp.services import aidp_access_service

    aidp_access_service.invalidate_aidp_catalog_cache()
    aidp_access_service.invalidate_aidp_kb_detail_cache()
    aidp_access_service.invalidate_aidp_doc_count_cache()

    monkeypatch.setattr(aidp_mgmt_app, "AIDP_SERVER_URL", SERVER_URL)
    monkeypatch.setattr(aidp_mgmt_app, "AIDP_API_KEY", API_KEY)
    monkeypatch.setattr(aidp_mgmt_common, "AIDP_SERVER_URL", SERVER_URL)
    monkeypatch.setattr(aidp_mgmt_common, "AIDP_API_KEY", API_KEY)

    # Default: auth succeeds with the standard test user/tenant.
    monkeypatch.setattr(
        aidp_mgmt_common.auth_utils_module, "get_current_user_id",
        lambda *_a, **_kw: (USER_ID, TENANT_ID),
    )
    # Existing management tests exercise the shared-KB path. Individual
    # USER-policy tests override this role explicitly below.
    monkeypatch.setattr(
        aidp_mgmt_app, "get_user_role_by_tenant", lambda *_a, **_kw: "DEV"
    )
    yield
    aidp_access_service.invalidate_aidp_catalog_cache()
    aidp_access_service.invalidate_aidp_kb_detail_cache()
    aidp_access_service.invalidate_aidp_doc_count_cache()


def _build_app() -> FastAPI:
    from ext_components.aidp.apps.aidp_ontology_app import aidp_ontology_router

    app = FastAPI()
    app.include_router(aidp_mgmt_router)
    app.include_router(aidp_ontology_router)
    register_exception_handlers(app)
    return app


def _client():
    return TestClient(_build_app())


def _bearer() -> dict:
    return {"Authorization": "Bearer fake-token"}


def test_detail_creator_comes_from_nexent_owner_in_current_tenant(monkeypatch):
    from ext_components.aidp.apps import aidp_mgmt_app as module
    monkeypatch.setattr(module.perms, "require_permission", lambda *a, **kw: MagicMock(permission="EDIT"))
    monkeypatch.setattr(module, "get_aidp_kb_impl", lambda *a: {"kds_name": "资料库", "user_name": "remote-user"})
    monkeypatch.setattr(module, "count_aidp_docs_impl", lambda *a: 7)
    monkeypatch.setattr(module.aidp_permission_db, "get_permission_by_kb_id",
                        lambda *a: {"owner_user_id": "local-owner", "group_ids": [],
                                    "creator_name": "admin@example.test"})
    result = _client().get("/aidp-mgmt/knowledge-bases/kb-1", headers=_bearer()).json()
    assert result["creator_name"] == "admin@example.test"
    assert result["created_by"] == "local-owner"
    assert result["document_count"] == 7
    assert "document_count_reliable" not in result


def test_empty_service_query_requests_all_categories(monkeypatch):
    from ext_components.aidp.apps import aidp_mgmt_app as module
    lookup = MagicMock(return_value={"models": [], "service": ""})
    monkeypatch.setattr(module, "list_aidp_models_impl", lookup)
    response = _client().get("/aidp-mgmt/models?app=KnowledgeBase&service=", headers=_bearer())
    assert response.status_code == 200
    assert lookup.call_args.args[2:] == ("", "KnowledgeBase")


def test_graph_template_route_is_authenticated_and_not_a_knowledge_base_id(monkeypatch):
    from ext_components.aidp.apps import aidp_mgmt_app as module
    lookup = MagicMock(return_value={"value": [{"param_key": "domain"}]})
    monkeypatch.setattr(module, "get_aidp_graph_template_impl", lookup)
    result = _client().get("/aidp-mgmt/knowledge-bases/graph-template?language=english", headers=_bearer())
    assert result.status_code == 200 and result.json()["value"][0]["param_key"] == "domain"
    lookup.assert_called_once_with(SERVER_URL, API_KEY, "english")
    assert _client().get("/aidp-mgmt/knowledge-bases/graph-template").status_code == 401


# --- Auth (401) -----------------------------------------------------------


_install_module_stubs = capture_module_stubs(_modules_before_stubs)


@pytest.fixture(autouse=True)
def _isolated_imports(monkeypatch):
    _install_module_stubs(monkeypatch)


class TestAidpGraphRoutes:
    """Graph routes proxy to the graph service with KB READ / EDIT checks."""

    @pytest.mark.parametrize("body", [{}, {"edge_statistics_topk": 100}])
    def test_statistics_only_forwards_explicit_limits(self, monkeypatch, body):
        lookup = MagicMock(return_value={"total_node_count": 0, "total_edge_count": 0})
        monkeypatch.setattr(aidp_mgmt_app, "get_graph_statistics_impl", lookup)
        monkeypatch.setattr(aidp_mgmt_app.perms, "require_permission", MagicMock())
        response = _client().post(
            "/aidp-mgmt/knowledge-bases/kb-1/graph/statistics", headers=_bearer(), json=body
        )
        assert response.status_code == HTTPStatus.OK
        lookup.assert_called_once_with(SERVER_URL, API_KEY, "kb-1", None, body.get("edge_statistics_topk"))

    def test_statistics_rejects_invalid_explicit_limit(self, monkeypatch):
        lookup = MagicMock()
        monkeypatch.setattr(aidp_mgmt_app, "get_graph_statistics_impl", lookup)
        response = _client().post(
            "/aidp-mgmt/knowledge-bases/kb-1/graph/statistics", headers=_bearer(), json={"edge_statistics_topk": 0}
        )
        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        lookup.assert_not_called()

    @pytest.mark.parametrize("limit_key", ["edge_limit", "edge_limit_count"])
    def test_subgraph_route_requires_read_and_delegates(self, monkeypatch, limit_key):
        from ext_components.aidp.apps import aidp_mgmt_app as module

        lookup = MagicMock(return_value={"nodes": [], "edges": []})
        required = []
        monkeypatch.setattr(module, "get_graph_subgraph_impl", lookup)
        monkeypatch.setattr(
            module.perms,
            "require_permission",
            lambda *args, **kwargs: required.append(kwargs.get("required")),
        )

        response = _client().post(
            "/aidp-mgmt/knowledge-bases/kb-1/graph/subgraph",
            headers=_bearer(),
            json={
                "seed_node_ids": ["entity:a"],
                "hop": 2,
                "edge_limit_begin": 0,
                limit_key: 120,
            },
        )

        assert response.status_code == HTTPStatus.OK
        assert response.json() == {"nodes": [], "edges": []}
        lookup.assert_called_once_with(
            SERVER_URL, API_KEY, "kb-1", ["entity:a"], 2, 0, 120, None
        )
        assert required == ["READ"]

    def test_nodes_route_requires_read_and_forwards_fixed_fields(self, monkeypatch):
        from ext_components.aidp.apps import aidp_mgmt_app as module

        lookup = MagicMock(return_value={"nodes": [], "total_count": 0})
        required = []
        monkeypatch.setattr(module, "get_graph_nodes_impl", lookup)
        monkeypatch.setattr(
            module.perms,
            "require_permission",
            lambda *args, **kwargs: required.append(kwargs.get("required")),
        )

        response = _client().post(
            "/aidp-mgmt/knowledge-bases/kb-1/graph/nodes",
            headers=_bearer(),
            json={
                "node_ids": ["entity:a"],
                "node_type": "entity",
                "limit_begin": 0,
                "limit_count": 20,
            },
        )

        assert response.status_code == HTTPStatus.OK
        assert response.json()["total_count"] == 0
        lookup.assert_called_once_with(
            SERVER_URL, API_KEY, "kb-1",
            ["entity:a"], None, "entity", 0, 20,
        )
        assert required == ["READ"]

    def test_graph_validation_preserves_detail(self, monkeypatch):
        from ext_components.aidp.apps import aidp_mgmt_app as module

        detail = [{"type": "value_error", "loc": ["body"], "msg": "invalid selector", "input": {}}]
        lookup = MagicMock(side_effect=module.GraphValidationError(detail))
        monkeypatch.setattr(module, "get_graph_nodes_impl", lookup)
        monkeypatch.setattr(module.perms, "require_permission", MagicMock())
        client = _client()
        url = "/aidp-mgmt/knowledge-bases/9/graph/nodes"
        for payload in ({}, {"node_ids": []}, {"node_ids": [" "]}):
            assert client.post(url, headers=_bearer(), json=payload).status_code == 422
        lookup.assert_not_called()
        response = client.post(url, headers=_bearer(), json={"name": "Host", "node_ids": ["entity:a"]})
        lookup.assert_called_once_with(SERVER_URL, API_KEY, "9", ["entity:a"], "Host", None, 0, 20)
        assert response.status_code == 422
        assert response.json() == {"detail": detail}

    def test_edges_route_requires_read_and_forwards_paging(self, monkeypatch):
        from ext_components.aidp.apps import aidp_mgmt_app as module

        lookup = MagicMock(return_value={"nodes": [], "edges": []})
        required = []
        monkeypatch.setattr(module, "query_graph_edges_impl", lookup)
        monkeypatch.setattr(
            module.perms,
            "require_permission",
            lambda *args, **kwargs: required.append(kwargs.get("required")),
        )

        response = _client().post(
            "/aidp-mgmt/knowledge-bases/kb-1/graph/edges",
            headers=_bearer(),
            json={
                "head_node_id": "entity:a",
                "relation_filter": ["rel"],
                "edge_limit_begin": 20,
                "edge_limit_count": 30,
                "contains_count": True,
            },
        )

        assert response.status_code == HTTPStatus.OK
        lookup.assert_called_once_with(
            SERVER_URL, API_KEY, "kb-1", 30, "entity:a", None,
            20, {"relation": ["rel"]}, True,
        )
        assert required == ["READ"]

    def test_graph_filter_types_and_limits(self, monkeypatch):
        from ext_components.aidp.apps import aidp_mgmt_app as module

        lookup = MagicMock(return_value={"nodes": [], "edges": []})
        monkeypatch.setattr(module, "query_graph_edges_impl", lookup)
        monkeypatch.setattr(module.perms, "require_permission", MagicMock())
        url = "/aidp-mgmt/knowledge-bases/9/graph/edges"
        filters = {"is_terminology": False, "relation": ["uses"], "weight": 1.5, "group_id": None}
        client = _client()
        assert client.post(url, headers=_bearer(), json={"relation_filter": filters}).status_code == 200
        assert lookup.call_args.args[-2] == filters
        for invalid in ({"invalid.key": 1}, {"a": {"b": 2}}, {f"k{i}": 1 for i in range(21)}):
            assert client.post(url, headers=_bearer(), json={"relation_filter": invalid}).status_code == 422
        assert lookup.call_count == 1

    def test_add_triples_route_requires_edit_and_delegates(self, monkeypatch):
        from ext_components.aidp.apps import aidp_mgmt_app as module

        lookup = MagicMock(return_value={"status": "success", "added_count": 1})
        required = []
        monkeypatch.setattr(module, "add_graph_triples_impl", lookup)
        monkeypatch.setattr(
            module.perms,
            "require_permission",
            lambda *args, **kwargs: required.append(kwargs.get("required")),
        )
        items = [
            {
                "source": {"term": "企业开办"},
                "relation": "办理部门",
                "target": {"term": "市场监督管理局"},
            }
        ]

        response = _client().post(
            "/aidp-mgmt/knowledge-bases/kb-1/graph/triples",
            headers=_bearer(),
            json={"type": "terminology", "items": items},
        )

        assert response.status_code == HTTPStatus.OK
        assert response.json()["added_count"] == 1
        lookup.assert_called_once_with(
            SERVER_URL, API_KEY, "kb-1", "terminology", items
        )
        assert required == ["EDIT"]

    def test_triple_query_route_requires_read_and_forwards_paging(
        self, monkeypatch
    ):
        from ext_components.aidp.apps import aidp_mgmt_app as module

        lookup = MagicMock(
            return_value={
                "terminology": [],
                "ordinary": [],
                "mappings": [],
                "counts": {"terminology": 0, "ordinary": 0, "mappings": 0},
            }
        )
        required = []
        monkeypatch.setattr(module, "query_graph_triples_impl", lookup)
        monkeypatch.setattr(
            module.perms,
            "require_permission",
            lambda *args, **kwargs: required.append(kwargs.get("required")),
        )

        response = _client().post(
            "/aidp-mgmt/knowledge-bases/kb-1/graph/triples/query",
            headers=_bearer(),
            json={"page": 2, "page_size": 50},
        )

        assert response.status_code == HTTPStatus.OK
        assert response.json()["counts"]["terminology"] == 0
        lookup.assert_called_once_with(
            SERVER_URL, API_KEY, "kb-1", 2, 50, None, None
        )
        assert required == ["READ"]

    def test_triple_page_preserves_provider_validation(self, monkeypatch):
        from ext_components.aidp.apps import aidp_mgmt_app as module

        detail = [{"loc": ["body", "relation_filter"], "msg": "Invalid edge property"}]
        lookup = MagicMock(side_effect=module.GraphValidationError(detail))
        monkeypatch.setattr(module, "query_graph_triples_impl", lookup)
        monkeypatch.setattr(module.perms, "require_permission", MagicMock())
        response = _client().post(
            "/aidp-mgmt/knowledge-bases/9/graph/triples/query",
            headers=_bearer(), json={"group": "ordinary", "relation": ["uses", "runs"]},
        )
        lookup.assert_called_once_with(SERVER_URL, API_KEY, "9", 1, 20, "ordinary", ["uses", "runs"])
        assert response.status_code == 422 and response.json() == {"detail": detail}

    def test_graph_subgraph_rejects_out_of_range_hop(self):
        response = _client().post(
            "/aidp-mgmt/knowledge-bases/kb-1/graph/subgraph",
            headers=_bearer(),
            json={"seed_node_ids": [], "hop": 4, "edge_limit_count": 100},
        )
        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY

    def test_delete_triples_route_rejects_empty_items(self):
        response = _client().post(
            "/aidp-mgmt/knowledge-bases/kb-1/graph/triples/delete",
            headers=_bearer(),
            json={"items": []},
        )
        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY

    def test_query_alias_route_requires_read(self, monkeypatch):
        from ext_components.aidp.apps import aidp_mgmt_app as module

        query = MagicMock(return_value={"mappings": []})
        permission = MagicMock()
        monkeypatch.setattr(module, "query_graph_alias_mappings_impl", query)
        monkeypatch.setattr(module.perms, "require_permission", permission)
        url = "/aidp-mgmt/knowledge-bases/kb-1/graph/alias-mappings/query"
        body = {"entity": "AI", "confirmed": False, "limit_offset": 1, "limit_count": 0}
        response = _client().post(url, headers=_bearer(), json=body)
        assert response.json() == {"mappings": []}
        assert permission.call_args.kwargs["required"] == "READ"
        query.assert_called_once_with(SERVER_URL, API_KEY, "kb-1", "AI", None, False, 1, 0)
        assert _client().post(url, headers=_bearer(), json={"term": "  "}).status_code == 422
        assert query.call_count == 1

    def test_alias_route_requires_edit(self, monkeypatch):
        from ext_components.aidp.apps import aidp_mgmt_app as module

        lookup = MagicMock(return_value={"status": "success", "action": "reject"})
        required = []
        monkeypatch.setattr(module, "update_graph_alias_mapping_impl", lookup)
        monkeypatch.setattr(
            module.perms,
            "require_permission",
            lambda *args, **kwargs: required.append(kwargs.get("required")),
        )

        response = _client().post(
            "/aidp-mgmt/knowledge-bases/kb-1/graph/alias-mappings",
            headers=_bearer(),
            json={"action": "reject", "entity": "市民中心", "standard": "市政务服务中心"},
        )

        assert response.status_code == HTTPStatus.OK
        lookup.assert_called_once_with(
            SERVER_URL, API_KEY, "kb-1",
            "reject", items=[{"entity": "市民中心", "standard": "市政务服务中心", "new_standard": None}],
        )
        assert required == ["EDIT"]

class TestUploadTaskArchiveEndpoint:
    """GET /knowledge-bases/{kds_id}/upload-tasks/{file_uuid}/archive."""

    def test_archive_requires_read_and_forwards_uuid(self):
        client = _client()
        from ext_components.aidp.apps import aidp_mgmt_app
        from ext_components.aidp.services import aidp_permission_service

        file_uuid = "00000000-0000-4000-8000-000000000001"
        archive = MagicMock(return_value={
            "file_uuid": file_uuid,
            "status": "COMPLETED",
            "stage_durations": {"ocr": 12.0},
            "stage_progresses": {"ocr": 100.0},
            "total_duration": 12.0,
        })
        with patch.object(aidp_permission_service, "require_permission",
                          return_value=MagicMock(permission="READ_ONLY")) as require,              patch.object(aidp_mgmt_app, "get_aidp_doc_archive_impl", archive):
            response = client.get(
                f"/aidp-mgmt/knowledge-bases/kb-1/upload-tasks/{file_uuid}/archive",
                headers=_bearer(),
            )

        assert response.status_code == HTTPStatus.OK
        assert response.json()["stage_durations"] == {"ocr": 12.0}
        archive.assert_called_once_with(SERVER_URL, API_KEY, "kb-1", file_uuid)
        assert require.call_args.kwargs["required"] == "READ"

    def test_archive_rejects_a_non_uuid_file_identifier(self):
        response = _client().get(
            "/aidp-mgmt/knowledge-bases/kb-1/upload-tasks/not-a-uuid/archive",
            headers=_bearer(),
        )

        assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
