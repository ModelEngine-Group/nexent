# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Coverage for the shared AIDP HTTP client helpers."""

from __future__ import annotations

import importlib
from unittest.mock import MagicMock

import httpx
import pytest


def _response(status=200, *, json_body=None, content=None, headers=None):
    request = httpx.Request("GET", "http://aidp.example/x")
    if json_body is not None:
        return httpx.Response(status, json=json_body, request=request, headers=headers)
    return httpx.Response(status, content=content or b"", request=request, headers=headers)


@pytest.fixture
def client(monkeypatch):
    module = importlib.import_module("ext_components.aidp.services.aidp_client")
    http = MagicMock()
    module._real_request_with_retry = module._request_with_retry
    monkeypatch.setattr(module.http_client_manager, "get_sync_client", MagicMock(return_value=http))
    monkeypatch.setattr(module, "_request_with_retry", lambda fn, context: fn())
    return module, http


def test_language_header_prefers_request_context(client):
    module, _ = client
    module.set_aidp_accept_language("en-US")
    assert module._aidp_headers("key")["Accept-Language"] == "en-US"
    assert module._aidp_headers("key")["Content-Type"] == "application/json"
    assert "Content-Type" not in module._aidp_headers("key", content_type=False)


def test_upstream_error_and_code_extraction(client):
    module, _ = client
    response = _response(
        400,
        json_body={"error": {"code": 1056, "message": " missing "}},
    )
    assert module._response_error(response).reason == "missing"
    assert module._response_error(response).code == 1056
    assert module._response_error(_response(500, content=b"plain", headers={"content-type": "text/plain"})).reason == "plain"
    assert module._response_error(_response(500, content=b"not json")).code is None


@pytest.mark.parametrize("payload", [
    {"code": 1774, "message": "Task 42 is running"},
    {"error": {"code": 1774, "message": "Task 42 is running"}},
    {"error": {"code": 1774, "message": "Task 42 is running", "details": []}},
])
def test_business_error_preserves_code_and_message(client, payload):
    module, _ = client
    fields = module._response_error(_response(409, json_body=payload))
    assert fields.code == 1774
    assert fields.reason == "Task 42 is running"


def test_business_error_preserves_parameter_names(client):
    module, _ = client
    message = "Invalid max_token: expected an integer"
    response = _response(400, json_body={"code": 1002, "message": message})
    assert module._response_error(response).reason == message


def test_validation_errors_keep_only_nonempty_messages_and_paths(client):
    module, _ = client
    detail = [
        None,
        {"msg": {"info": "not a message"}},
        {"msg": "  ", "input": "ignored"},
        {"loc": ["body", "properties", 0, "value"], "msg": " Too long ", "input": "private"},
        {"msg": "Missing name", "ctx": {"extra": "private"}},
    ]
    error = module._response_error(_response(422, json_body={"detail": detail}))
    assert error.reason == "body.properties.0.value: Too long; Missing name"


def test_request_json_success_and_empty(client):
    module, http = client
    http.request.return_value = _response(200, json_body={"ok": True})
    assert module._request_aidp_json("http://aidp.example", "key", "GET", "/x", context="op") == {"ok": True}
    factory = module.http_client_manager.get_sync_client
    assert factory.call_args.kwargs["timeout"] == 30.0
    http.request.return_value = _response(204)
    assert module._request_aidp_json("http://aidp.example", "key", "GET", "/x", context="op", timeout=75.0) == {}
    assert factory.call_args.kwargs["timeout"] == 75.0


def test_request_json_error_paths(client):
    module, http = client
    http.request.return_value = _response(200, json_body=["bad"])
    with pytest.raises(module.AppException):
        module._request_aidp_json("http://aidp.example", "key", "GET", "/x", context="op")

    http.request.return_value = _response(200, content=b"not json")
    with pytest.raises(module.AppException):
        module._request_aidp_json("http://aidp.example", "key", "GET", "/x", context="op")

    http.request.side_effect = httpx.ConnectError("down")
    with pytest.raises(module.AppException):
        module._request_aidp_json("http://aidp.example", "key", "GET", "/x", context="op")


def test_validate_params_and_retry_wait(client):
    module, _ = client
    assert module._validate_params("http://aidp.example/", "key") == "http://aidp.example"
    with pytest.raises(module.AppException):
        module._validate_params("", "key")
    assert module._compute_retry_wait(_response(429, headers={"Retry-After": "2"}), 0) == 2.0
    assert module._compute_retry_wait(_response(429), 1) > 0


def test_resolve_folder_id(client):
    module, _ = client
    assert module._resolve_aidp_folder_id("s", "k", "kb", "/") == 0
    module_module = module
    original = module_module._get_aidp_folder_level
    module_module._get_aidp_folder_level = lambda *a, **kw: {"folders": []}
    try:
        with pytest.raises(module_module.AppException):
            module_module._resolve_aidp_folder_id("s", "k", "kb", "/missing")
    finally:
        module_module._get_aidp_folder_level = original


def test_path_builders_and_folder_level_params(client, monkeypatch):
    module, _ = client
    calls = []
    monkeypatch.setattr(
        module,
        "_request_aidp_json",
        lambda *a, **kw: calls.append((a, kw)) or {"folders": []},
    )
    assert module._get_folders_path("kb").endswith("/KnowledgeBases/kb/Folders")
    assert module._get_folder_tree_path("kb", 3).endswith("/Folders/3")
    assert module._join_folder_path("/", "a") == "/a"
    assert module._build_list_query(1, 20, " a ") == "?page=1&page_size=20&keyword=a"
    module._get_aidp_folder_level(
        "s",
        "k",
        "kb",
        0,
        "/",
        include_files=True,
        keyword=" k ",
        file_type=" pdf ",
        file_status=" 1 ",
    )
    params = calls[0][1]["params"]
    assert params["keyword"] == "k"
    assert params["file_type"] == "pdf"
    assert params["file_status"] == "1"


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_http_error_mapping(client, status):
    module, _ = client
    response = _response(status, json_body={"error": {"code": 1002, "message": "Invalid task"}})
    error = httpx.HTTPStatusError("bad", request=response.request, response=response)
    with pytest.raises(module.AppException) as caught:
        module._raise_aidp_http_error(error, "op")
    assert caught.value.message == "Invalid task"
    assert caught.value.details["upstream_code"] == 1002


def test_http_error_without_body_omits_request_url(client):
    module, _ = client
    response = _response(500, content=b"")
    with pytest.raises(module.AppException) as caught:
        module._raise_aidp_http_error(
            httpx.HTTPStatusError(str(response.request.url), request=response.request, response=response), "op"
        )
    assert caught.value.message == "AIDP API HTTP error 500"


def test_remaining_path_and_extraction_branches(client):
    module, _ = client
    assert module._response_error(_response(200, json_body=["bad"])).code is None
    assert module._get_folders_path("kb", "t1").endswith("/Tenants/t1/KnowledgeBases/kb/Folders")
    assert module._get_view_image_path("kb", "f", "t1").endswith("/ViewImage/f")
    assert module._join_folder_path("/a/", "b") == "/a/b"
    assert module._build_list_query(1, 20) == "?page=1&page_size=20"


def test_resolve_folder_id_matches_segments(client, monkeypatch):
    module, _ = client
    levels = iter(
        [
            {"folders": [{"folder_name": "a", "folder_id": 2}]},
            {"folders": [{"folder_name": "b", "folder_id": 3}]},
        ]
    )
    monkeypatch.setattr(module, "_get_aidp_folder_level", lambda *a, **kw: next(levels))
    assert module._resolve_aidp_folder_id("s", "k", "kb", "/a/b/") == 3


def test_retry_helper_retries_and_raises(client, monkeypatch):
    module, _ = client
    monkeypatch.setattr(module.time, "sleep", lambda *_: None)
    responses = [_response(500, json_body={}), _response(200, json_body={})]
    retry = module._real_request_with_retry
    assert retry(lambda: responses.pop(0), "op", max_attempts=2).status_code == 200

    attempts = {"n": 0}

    def flaky():
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise httpx.ConnectError("down")
        return _response(200, json_body={})

    assert retry(flaky, "op", max_attempts=2).status_code == 200

    def always_fail():
        raise httpx.ConnectError("down")

    with pytest.raises(httpx.ConnectError):
        retry(always_fail, "op", max_attempts=1)
