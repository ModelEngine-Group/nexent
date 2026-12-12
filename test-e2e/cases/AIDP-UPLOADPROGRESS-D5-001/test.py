# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""AIDP-UPLOADPROGRESS-D5-001: permission boundary, cross-KB isolation and reliability."""

import logging
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from contracts.errors.exceptions import AppException
from ext_components.aidp.apps import aidp_mgmt_app
from ext_components.aidp.consts.aidp_exceptions import (
    AidpKbNotFoundError,
    AidpKbPermissionDeniedError,
)
from ext_components.aidp.services import aidp_permission_service
from ext_components.aidp.services.aidp_permission_service import (
    EDIT,
    READ_ONLY,
    require_permission,
)
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

CASE_ID = "AIDP-UPLOADPROGRESS-D5-001"
API_KEY = "mock-aidp-key"
FAQ_UUID = "00000000-0000-4000-8000-000000000001"
REPO_ROOT = Path(__file__).resolve().parents[3]
MOCK_SERVER = (
    REPO_ROOT
    / "test"
    / "ext_components"
    / "aidp"
    / "mock_servers"
    / "aidp_mgmt_mock_server.py"
)

pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D5"), pytest.mark.sec]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
def mock_aidp(tmp_path):
    port = _free_port()
    env = {
        **os.environ,
        "AIDP_MOCK_STATE_FILE": str(tmp_path / "aidp-state.json"),
    }
    process = subprocess.Popen(
        [
            sys.executable,
            str(MOCK_SERVER),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--upload-seconds",
            "0",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            if httpx.get(f"{base}/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:
        process.kill()
        process.wait(timeout=5)
        raise RuntimeError("AIDP mock did not become healthy")
    try:
        yield base
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _client(monkeypatch, server_url: str = "http://aidp.fixture") -> TestClient:
    async def fake_auth(_request):
        return ("user-a", "tenant-a")

    monkeypatch.setattr(aidp_mgmt_app, "_auth", fake_auth)
    monkeypatch.setattr(aidp_mgmt_app, "_credentials", lambda: (server_url, API_KEY))
    app = FastAPI()

    async def not_found(_request, exc):
        return JSONResponse(status_code=404, content={"message": str(exc)})

    async def denied(_request, exc):
        return JSONResponse(status_code=403, content={"message": str(exc)})

    async def upstream(_request, exc):
        return JSONResponse(status_code=502, content={"message": exc.message})

    app.add_exception_handler(AidpKbNotFoundError, not_found)
    app.add_exception_handler(AidpKbPermissionDeniedError, denied)
    app.add_exception_handler(AppException, upstream)
    app.include_router(aidp_mgmt_app.aidp_mgmt_router)
    return TestClient(app)


def test_permission_matrix_allows_read_only_and_rejects_edit(monkeypatch):
    record = {
        "kb_id": "kb-a",
        "owner_user_id": "owner",
        "ingroup_permission": READ_ONLY,
        "group_ids": [7],
    }
    monkeypatch.setattr(
        aidp_permission_service,
        "_get_permission_record",
        lambda *, kb_id, tenant_id: record,
    )
    monkeypatch.setattr(
        aidp_permission_service, "_get_user_role", lambda user, tenant: "DEV"
    )
    monkeypatch.setattr(
        aidp_permission_service, "_get_user_groups", lambda user, tenant: [7]
    )

    decision = require_permission("kb-a", "user-a", "tenant-a", required="READ")
    assert decision.permission == READ_ONLY

    with pytest.raises(AidpKbPermissionDeniedError):
        require_permission("kb-a", "user-a", "tenant-a", required="EDIT")

    owner = require_permission("kb-a", "owner", "tenant-a", required="EDIT")
    assert owner.permission == EDIT


def test_denied_and_missing_knowledge_bases_never_reach_upstream(monkeypatch):
    client = _client(monkeypatch)
    monkeypatch.setattr(
        aidp_mgmt_app,
        "_resolve_doc_history_channel",
        Mock(side_effect=AssertionError("must not resolve a channel")),
    )
    monkeypatch.setattr(
        aidp_mgmt_app,
        "get_aidp_doc_archive_impl",
        Mock(side_effect=AssertionError("must not read an archive")),
    )
    monkeypatch.setattr(
        aidp_permission_service,
        "_get_permission_record",
        lambda *, kb_id, tenant_id: {
            "kb_id": kb_id,
            "owner_user_id": "owner",
            "ingroup_permission": READ_ONLY,
            "group_ids": [7],
        },
    )
    monkeypatch.setattr(
        aidp_permission_service, "_get_user_role", lambda user, tenant: "USER"
    )

    monkeypatch.setattr(
        aidp_permission_service, "_get_user_groups", lambda user, tenant: [8]
    )
    history = client.get("/aidp-mgmt/knowledge-bases/kb-a/upload-tasks")
    archive = client.get(
        f"/aidp-mgmt/knowledge-bases/kb-a/upload-tasks/{FAQ_UUID}/archive"
    )
    assert history.status_code == 403
    assert archive.status_code == 403

    monkeypatch.setattr(
        aidp_permission_service,
        "_get_permission_record",
        lambda *, kb_id, tenant_id: None,
    )
    missing = client.get("/aidp-mgmt/knowledge-bases/kb-b/upload-tasks")
    assert missing.status_code == 404


def test_cross_knowledge_base_uuid_does_not_leak_other_library_data(
    mock_aidp, monkeypatch
):
    client = _client(monkeypatch, mock_aidp)
    monkeypatch.setattr(
        aidp_permission_service,
        "require_permission",
        Mock(return_value=Mock(permission="READ_ONLY")),
    )

    response = client.get(
        f"/aidp-mgmt/knowledge-bases/aidp-kb-product/upload-tasks/{FAQ_UUID}/archive"
    )

    assert response.status_code == 502
    body = response.text
    assert "Get file archive" in body
    assert "常见问题汇总" not in body
    assert "troubleshooting.md" not in body
    assert API_KEY not in body
    assert mock_aidp not in body


def test_archive_outage_keeps_task_list_and_never_leaks_credentials(
    mock_aidp, monkeypatch, caplog
):
    client = _client(monkeypatch, mock_aidp)
    monkeypatch.setattr(
        aidp_permission_service,
        "require_permission",
        Mock(return_value=Mock(permission="READ_ONLY")),
    )

    assert (
        httpx.post(
            f"{mock_aidp}/_mock/fail-next?n=3&status=500", timeout=10
        ).status_code
        == 200
    )
    caplog.set_level(logging.WARNING, logger="aidp_service")
    archive = client.get(
        f"/aidp-mgmt/knowledge-bases/aidp-kb-faq/upload-tasks/{FAQ_UUID}/archive"
    )
    assert archive.status_code == 502
    assert API_KEY not in archive.text
    assert "aidp_service" in caplog.text
    assert "500" in caplog.text

    history = client.get("/aidp-mgmt/knowledge-bases/aidp-kb-faq/upload-tasks")
    assert history.status_code == 200
    rows = history.json()["value"]
    assert rows, "history must stay readable while the archive is unavailable"
    failed = next(row for row in rows if row["file_uuid"].endswith("003"))
    assert failed["extraction_failure_reason"]

    recovered = client.get(
        f"/aidp-mgmt/knowledge-bases/aidp-kb-faq/upload-tasks/{FAQ_UUID}/archive"
    )
    assert recovered.status_code == 200
    assert recovered.json()["stage_durations"]["ocr"] == 120.0
