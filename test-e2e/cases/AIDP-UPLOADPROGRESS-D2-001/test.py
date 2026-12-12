# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""AIDP-UPLOADPROGRESS-D2-001: upload-task proxy HTTP contracts."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import Mock

import httpx
import pytest
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from ext_components.aidp.apps import aidp_mgmt_app
from ext_components.aidp.services import aidp_permission_service, aidp_service
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

CASE_ID = "AIDP-UPLOADPROGRESS-D2-001"
FILE_UUID = "00000000-0000-4000-8000-000000000001"
SERVER_URL = "http://aidp.fixture"
API_KEY = "fixture-api-key"

pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D2"), pytest.mark.api_it]


@pytest.fixture
def client(monkeypatch):
    async def fake_auth(_request):
        return ("user-a", "tenant-a")

    monkeypatch.setattr(aidp_mgmt_app, "_auth", fake_auth)
    monkeypatch.setattr(aidp_mgmt_app, "_credentials", lambda: (SERVER_URL, API_KEY))
    monkeypatch.setattr(
        aidp_permission_service,
        "require_permission",
        Mock(return_value=Mock(permission="READ_ONLY")),
    )
    app = FastAPI()
    app.include_router(aidp_mgmt_app.aidp_mgmt_router)
    return TestClient(app)


@pytest.fixture
def archive_server():
    state = {
        "requests": [],
        "status": 200,
        "body": {"code": 200, "data": {}},
        "raw": None,
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state["requests"].append((self.path, self.headers.get("Authorization")))
            self.send_response(state["status"])
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            payload = (
                state["raw"]
                if state["raw"] is not None
                else json.dumps(state["body"]).encode()
            )
            self.wfile.write(payload)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", state
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_history_proxy_forwards_filters_and_preserves_stages(client, monkeypatch):
    history = {
        "value": [
            {
                "file_uuid": FILE_UUID,
                "file_name": "handbook.pdf",
                "status": "UPLOADING",
                "stages": [
                    {
                        "stage_name": "ocr",
                        "stage_progress_percent": 100.0,
                        "stage_status": "COMPLETED",
                    },
                    {
                        "stage_name": "chunker",
                        "stage_progress_percent": 0.0,
                        "stage_status": "PENDING",
                    },
                ],
            },
            {"file_uuid": "legacy-row", "file_name": "old.txt", "status": 1},
        ],
        "total_record_count": 2,
        "processing_record_count": 1,
        "success_record_count": 1,
        "failed_record_count": 0,
        "waiting_record_count": 0,
    }
    list_history = Mock(return_value=history)
    monkeypatch.setattr(
        aidp_mgmt_app,
        "_resolve_doc_history_channel",
        Mock(return_value={"fs_id": "fs-1", "src_dir": "/aidp/kb-a"}),
    )
    monkeypatch.setattr(aidp_mgmt_app, "list_aidp_doc_history_impl", list_history)

    response = client.get(
        "/aidp-mgmt/knowledge-bases/kb-a/upload-tasks",
        params={
            "page": 2,
            "page_size": 7,
            "keyword": "handbook",
            "status": 4,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["value"] == history["value"]
    assert body["value"][0]["stages"][0]["stage_progress_percent"] == 100.0
    assert body["total_count"] == 9  # (page - 1) * page_size + rows
    assert body["total_reliable"] is False
    assert body["stats"] == {
        "total": 2,
        "extracting": 1,
        "failed": 0,
        "success": 1,
        "queued": 0,
    }
    assert body["retention_days"] == 30
    list_history.assert_called_once_with(
        SERVER_URL, API_KEY, "fs-1", "/aidp/kb-a", "kb-a", None, 2, 7, 4, "handbook"
    )


def test_archive_route_uses_read_permission_and_forwards_uuid(client, monkeypatch):
    normalized = {
        "file_uuid": FILE_UUID,
        "status": "COMPLETED",
        "stage_durations": {"ocr": 12.0},
        "stage_progresses": {"ocr": 100.0},
        "total_duration": 12.0,
    }
    archive = Mock(return_value=normalized)
    monkeypatch.setattr(aidp_mgmt_app, "get_aidp_doc_archive_impl", archive)

    response = client.get(
        f"/aidp-mgmt/knowledge-bases/kb-a/upload-tasks/{FILE_UUID}/archive"
    )

    assert response.status_code == 200, response.text
    assert response.json() == normalized
    archive.assert_called_once_with(SERVER_URL, API_KEY, "kb-a", FILE_UUID)
    assert (
        aidp_permission_service.require_permission.call_args.kwargs["required"]
        == "READ"
    )


def test_read_permission_is_checked_before_any_upstream_call(client, monkeypatch):
    monkeypatch.setattr(
        aidp_mgmt_app,
        "_resolve_doc_history_channel",
        Mock(side_effect=AssertionError("must not resolve a channel without READ")),
    )
    monkeypatch.setattr(
        aidp_mgmt_app,
        "get_aidp_doc_archive_impl",
        Mock(side_effect=AssertionError("must not read an archive without READ")),
    )
    denied = Mock(side_effect=HTTPException(status_code=403, detail="denied"))
    monkeypatch.setattr(aidp_permission_service, "require_permission", denied)

    history = client.get("/aidp-mgmt/knowledge-bases/kb-a/upload-tasks")
    archive = client.get(
        f"/aidp-mgmt/knowledge-bases/kb-a/upload-tasks/{FILE_UUID}/archive"
    )

    assert history.status_code == 403
    assert archive.status_code == 403


def test_retry_requires_edit_permission(client, monkeypatch):
    retry = Mock(return_value={"summary": {"total": 1, "success": 1, "failed": 0}})
    monkeypatch.setattr(aidp_mgmt_app, "retry_aidp_docs_impl", retry)

    response = client.post(
        "/aidp-mgmt/knowledge-bases/kb-a/upload-tasks/retry",
        json={"retry_file_info": [{"file_uuid": FILE_UUID, "only_retry_graph": True}]},
    )

    assert response.status_code == 200, response.text
    retry.assert_called_once_with(
        SERVER_URL, API_KEY, "kb-a", [{"file_uuid": FILE_UUID, "only_retry_graph": True}]
    )
    assert (
        aidp_permission_service.require_permission.call_args.kwargs["required"]
        == "EDIT"
    )


def test_archive_wire_contract_parses_stage_json_strings(archive_server):
    url, state = archive_server
    state["body"] = {
        "code": 200,
        "data": {
            "file_uuid": FILE_UUID,
            "file_name": "handbook.pdf",
            "status": "COMPLETED",
            "stage_durations": '{"ocr": 12, "chunker": 3.5}',
            "stage_progresses": '{"ocr": 100, "chunker": 100.0}',
            "total_duration": 15.5,
        },
    }

    result = aidp_service.get_aidp_doc_archive_impl(url, API_KEY, "kb-a", FILE_UUID)

    path, authorization = state["requests"][0]
    assert path == (
        f"/KnowledgeBase/Tenants/{aidp_service._resolve_tenant_id()}"
        f"/KnowledgeBases/kb-a/KnowledgeFiles/{FILE_UUID}/Archive"
    )
    assert authorization == f"Bearer {API_KEY}"
    assert result["stage_durations"] == {"ocr": 12.0, "chunker": 3.5}
    assert result["stage_progresses"] == {"ocr": 100.0, "chunker": 100.0}
    assert result["total_duration"] == 15.5


def test_archive_business_failure_is_readable(archive_server):
    url, state = archive_server
    state["body"] = {
        "code": 404001,
        "message": f"Get file archive for {FILE_UUID} failed",
    }

    with pytest.raises(AppException) as exc_info:
        aidp_service.get_aidp_doc_archive_impl(url, API_KEY, "kb-a", FILE_UUID)

    error = exc_info.value
    assert error.error_code == ErrorCode.AIDP_SERVICE_ERROR
    assert error.message == f"Get file archive for {FILE_UUID} failed"
    assert error.details["upstream_code"] == 404001


def test_archive_http_and_invalid_json_failures_are_readable(archive_server):
    url, state = archive_server
    state["status"] = 400
    state["body"] = {"detail": "bad request"}
    with pytest.raises(AppException) as http_error:
        aidp_service.get_aidp_doc_archive_impl(url, API_KEY, "kb-a", FILE_UUID)
    assert http_error.value.error_code in {
        ErrorCode.AIDP_SERVICE_ERROR,
        ErrorCode.AIDP_RESPONSE_ERROR,
    }

    state["status"] = 200
    state["raw"] = b"not-json"
    with pytest.raises(AppException) as json_error:
        aidp_service.get_aidp_doc_archive_impl(url, API_KEY, "kb-a", FILE_UUID)
    assert json_error.value.error_code == ErrorCode.AIDP_RESPONSE_ERROR


def test_archive_timeout_maps_to_connection_error(monkeypatch):
    client = Mock()
    client.get.side_effect = httpx.ReadTimeout("timed out")
    monkeypatch.setattr(
        aidp_service.http_client_manager,
        "get_sync_client",
        Mock(return_value=client),
    )
    monkeypatch.setattr(aidp_service, "_request_with_retry", lambda fn, context: fn())

    with pytest.raises(AppException) as exc_info:
        aidp_service.get_aidp_doc_archive_impl(SERVER_URL, API_KEY, "kb-a", FILE_UUID)

    assert exc_info.value.error_code == ErrorCode.AIDP_CONNECTION_ERROR
