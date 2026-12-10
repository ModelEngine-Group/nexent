# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Behavioural tests for the northbound AIDP image download gate."""

from types import SimpleNamespace

import pytest
from contracts.authentication import AuthenticatedIdentity, CredentialKind
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from ext_components.aidp.consts.aidp_exceptions import (
    AidpKbNotFoundError,
    AidpKbPermissionDeniedError,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from management.api.northbound_gates import knowledge as gate
from management.services.permission.identity import dependency as dep

IDENTITY = AuthenticatedIdentity("user-1", "tenant-1", kind=CredentialKind.API_KEY, token_id=42)
IMAGE_ID = "142515840_4e779b95-bc61-4d2d-bec4-3405717e1836.png"
PATH = f"/nb/v1/knowledge-bases/kb-42/images/{IMAGE_ID}/download"
PNG_BYTES = b"\x89PNG\r\n\x1a\nimage-bytes"


@pytest.fixture()
def gate_client(monkeypatch):
    app = FastAPI()
    app.include_router(gate.nb_knowledge_router)
    app.dependency_overrides[dep.unified_identity] = lambda: IDENTITY

    calls = SimpleNamespace(permission=[], image=[])

    def require_permission(**kwargs):
        calls.permission.append(kwargs)
        return SimpleNamespace(permission="READ_ONLY")

    def get_image(server_url, api_key, kb_id, image_id):
        calls.image.append((server_url, api_key, kb_id, image_id))
        return PNG_BYTES

    monkeypatch.setattr(gate, "require_permission", require_permission)
    monkeypatch.setattr(gate, "get_aidp_image_impl", get_image)
    monkeypatch.setattr(gate, "AIDP_SERVER_URL", "https://aidp.internal")
    monkeypatch.setattr(gate, "AIDP_API_KEY", "aidp-secret")
    return TestClient(app), calls


def test_returns_png_bytes_with_read_permission(gate_client):
    client, calls = gate_client
    response = client.get(PATH, params={"source": "aidp"})

    assert response.status_code == 200
    assert response.content == PNG_BYTES
    assert response.headers["content-type"].startswith("image/png")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert calls.permission == [
        {"kb_id": "kb-42", "user_id": "user-1", "tenant_id": "tenant-1", "required": "READ"}
    ]
    assert calls.image == [("https://aidp.internal", "aidp-secret", "kb-42", IMAGE_ID)]


def test_local_source_is_reserved_and_does_not_reach_aidp(gate_client):
    client, calls = gate_client
    response = client.get(PATH, params={"source": "local"})

    assert response.status_code == 501
    assert response.json()["code"] == "NOT_IMPLEMENTED"
    assert calls.permission == []
    assert calls.image == []


def test_invalid_aidp_image_id_is_rejected_before_permission(gate_client):
    client, calls = gate_client
    response = client.get(
        "/nb/v1/knowledge-bases/kb-42/images/not-an-image/download",
        params={"source": "aidp"},
    )

    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert calls.permission == []
    assert calls.image == []


@pytest.mark.parametrize("source", [None, "unknown"])
def test_missing_or_invalid_source_is_rejected(gate_client, source):
    client, calls = gate_client
    params = {} if source is None else {"source": source}
    response = client.get(PATH, params=params)

    assert response.status_code == 422
    assert calls.permission == []
    assert calls.image == []


@pytest.mark.parametrize(
    "error,expected_status,expected_code",
    [
        (AidpKbPermissionDeniedError(kb_id="kb-42", user_id="user-1", required="READ"), 403, "FORBIDDEN"),
        (AidpKbNotFoundError(kb_id="kb-42", tenant_id="tenant-1"), 404, "NOT_FOUND"),
    ],
)
def test_permission_failures_never_reach_aidp(gate_client, monkeypatch, error, expected_status, expected_code):
    client, calls = gate_client

    def deny(**_kwargs):
        raise error

    monkeypatch.setattr(gate, "require_permission", deny)
    response = client.get(PATH, params={"source": "aidp"})

    assert response.status_code == expected_status
    assert response.json()["code"] == expected_code
    assert calls.image == []


def test_aidp_image_not_found_maps_to_404(gate_client, monkeypatch):
    client, _ = gate_client

    def missing(*_args, **_kwargs):
        raise AppException(
            ErrorCode.AIDP_SERVICE_ERROR,
            "upstream detail",
            details={"upstream_status": 404},
        )

    monkeypatch.setattr(gate, "get_aidp_image_impl", missing)
    response = client.get(PATH, params={"source": "aidp"})

    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"
    assert "upstream detail" not in response.text


def test_upstream_failure_maps_to_502_without_leaking_details(gate_client, monkeypatch):
    client, _ = gate_client

    def broken(*_args, **_kwargs):
        raise RuntimeError("aidp-secret upstream failure")

    monkeypatch.setattr(gate, "get_aidp_image_impl", broken)
    response = client.get(PATH, params={"source": "aidp"})

    assert response.status_code == 502
    assert response.json()["code"] == "AIDP_UPSTREAM_ERROR"
    assert "aidp-secret" not in response.text
    assert "upstream failure" not in response.text


def test_app_exception_non_404_maps_to_502_without_leaking_details(gate_client, monkeypatch):
    client, _ = gate_client

    def upstream(*_args, **_kwargs):
        raise AppException(
            ErrorCode.AIDP_SERVICE_ERROR,
            "upstream detail",
            details={"upstream_status": 503, "upstream_code": 50001},
        )

    monkeypatch.setattr(gate, "get_aidp_image_impl", upstream)
    response = client.get(PATH, params={"source": "aidp"})

    assert response.status_code == 502
    assert response.json()["code"] == "AIDP_UPSTREAM_ERROR"
    assert "upstream detail" not in response.text


def test_local_source_precedes_image_id_validation(gate_client):
    client, calls = gate_client
    response = client.get(
        "/nb/v1/knowledge-bases/kb-42/images/not-an-image/download",
        params={"source": "local"},
    )

    assert response.status_code == 501
    assert response.json()["code"] == "NOT_IMPLEMENTED"
    assert calls.permission == []
    assert calls.image == []


def test_error_response_falls_back_to_internal_error():
    from starlette.requests import Request

    request = Request({"type": "http", "method": "GET", "path": "/x", "headers": []})
    response = gate._error_response(RuntimeError("unexpected"), request)

    assert response.status_code == 500
    body = response.body.decode()
    assert '"code":"INTERNAL_ERROR"' in body.replace(" ", "")
    assert '"requestId"' in body.replace(" ", "")


def test_router_is_exposed_as_knowledge_image_download():
    from management.api.northbound_gates import nb_capability_routers

    assert gate.nb_knowledge_router in nb_capability_routers()
    route = next(
        route for route in gate.nb_knowledge_router.routes
        if route.path.endswith("/images/{image_id}/download")
    )
    assert route.endpoint.nb_capability.capability_id == "knowledge.image.download"
