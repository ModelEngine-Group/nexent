# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""AIDP-UPLOADPROGRESS-D3-001: Nexent proxies against the repository AIDP mock."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from contracts.errors.codes import ErrorCode
from contracts.errors.exceptions import AppException
from ext_components.aidp.apps import aidp_mgmt_app
from ext_components.aidp.services import aidp_permission_service, aidp_service
from fastapi import FastAPI
from fastapi.testclient import TestClient

CASE_ID = "AIDP-UPLOADPROGRESS-D3-001"
API_KEY = "mock-aidp-key"
KB = "aidp-kb-faq"
RUNNING_UUID = "00000000-0000-4000-8000-000000000006"
COMPLETED_UUID = "00000000-0000-4000-8000-000000000001"
FAILED_UUID = "00000000-0000-4000-8000-000000000003"
QUEUED_UUID = "00000000-0000-4000-8000-000000000004"
REPO_ROOT = Path(__file__).resolve().parents[3]
MOCK_SERVER = (
    REPO_ROOT
    / "test"
    / "ext_components"
    / "aidp"
    / "mock_servers"
    / "aidp_mgmt_mock_server.py"
)

pytestmark = [
    pytest.mark.case_id(CASE_ID),
    pytest.mark.stage("D3"),
]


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


@pytest.fixture
def proxy(mock_aidp, monkeypatch):
    async def fake_auth(_request):
        return ("user-a", "tenant-a")

    monkeypatch.setattr(aidp_mgmt_app, "_auth", fake_auth)
    monkeypatch.setattr(aidp_mgmt_app, "_credentials", lambda: (mock_aidp, API_KEY))
    monkeypatch.setattr(
        aidp_permission_service,
        "require_permission",
        Mock(return_value=Mock(permission="READ_ONLY")),
    )
    app = FastAPI()
    app.include_router(aidp_mgmt_app.aidp_mgmt_router)
    return TestClient(app)


def _set_status(base: str, file_ino_no: int, status: str) -> None:
    response = httpx.post(
        f"{base}/_mock/doc-status",
        json={"kds_id": KB, "file_ino_no": str(file_ino_no), "status": status},
        timeout=10,
    )
    assert response.status_code == 200, response.text


def _row(base: str, file_uuid: str) -> dict:
    channels = aidp_service.list_aidp_channels_impl(base, API_KEY, KB)["value"]
    channel = aidp_service.select_aidp_channel(channels, KB)
    history = aidp_service.list_aidp_doc_history_impl(
        base,
        API_KEY,
        channel["fs_id"],
        channel["src_dir"],
        KB,
        None,
        1,
        50,
        0,
        None,
    )
    match = [row for row in history["value"] if row["file_uuid"] == file_uuid]
    assert len(match) == 1, file_uuid
    return match[0]


def test_history_stages_follow_upstream_transitions(proxy, mock_aidp):
    _set_status(mock_aidp, 1006, "UPLOADING")
    uploading = proxy.get(f"/aidp-mgmt/knowledge-bases/{KB}/upload-tasks").json()
    row = next(item for item in uploading["value"] if item["file_uuid"] == RUNNING_UUID)
    assert row["status"] == "4"
    assert [stage["stage_progress_percent"] for stage in row["stages"]] == [
        25.0,
        0.0,
        0.0,
        0.0,
        0.0,
    ]

    _set_status(mock_aidp, 1006, "EXTRACTING")
    extracting = proxy.get(f"/aidp-mgmt/knowledge-bases/{KB}/upload-tasks").json()
    row = next(
        item for item in extracting["value"] if item["file_uuid"] == RUNNING_UUID
    )
    assert row["status"] == "2"
    assert [stage["stage_progress_percent"] for stage in row["stages"]] == [
        100.0,
        60.0,
        0.0,
        0.0,
        0.0,
    ]
    # The chunker documents its progress as 0/0 plus an explicit percentage.
    chunker = row["stages"][1]
    assert chunker["progress_current"] == 0
    assert chunker["progress_total"] == 0
    assert chunker["stage_progress_percent"] == 60.0

    _set_status(mock_aidp, 1006, "COMPLETED")
    completed = proxy.get(f"/aidp-mgmt/knowledge-bases/{KB}/upload-tasks").json()
    row = next(item for item in completed["value"] if item["file_uuid"] == RUNNING_UUID)
    assert row["status"] == "1"
    assert all(stage["stage_progress_percent"] == 100.0 for stage in row["stages"])


def test_terminal_archive_is_normalized_and_running_archive_is_unavailable(
    proxy, mock_aidp
):
    completed = aidp_service.get_aidp_doc_archive_impl(
        mock_aidp, API_KEY, KB, COMPLETED_UUID
    )
    assert completed["file_uuid"] == COMPLETED_UUID
    assert completed["stage_progresses"]["ocr"] == 100.0
    assert completed["stage_durations"]["ocr"] == 120.0
    assert completed["total_duration"] == 270.0

    failed = aidp_service.get_aidp_doc_archive_impl(mock_aidp, API_KEY, KB, FAILED_UUID)
    assert failed["stage_progresses"]["embedding"] == 40.0
    assert "向量服务" in failed["extraction_failure_reason"]

    with pytest.raises(AppException) as exc_info:
        aidp_service.get_aidp_doc_archive_impl(mock_aidp, API_KEY, KB, QUEUED_UUID)
    assert exc_info.value.error_code == ErrorCode.AIDP_SERVICE_ERROR
    assert "failed" in exc_info.value.message

    response = proxy.get(
        f"/aidp-mgmt/knowledge-bases/{KB}/upload-tasks/{COMPLETED_UUID}/archive"
    )
    assert response.status_code == 200, response.text
    assert response.json()["stage_durations"]["ocr"] == 120.0


def test_legacy_history_and_invalid_archive_degrade_without_failing(proxy, mock_aidp):
    assert (
        httpx.post(
            f"{mock_aidp}/_mock/history-stages?mode=absent", timeout=10
        ).status_code
        == 200
    )
    _set_status(mock_aidp, 1006, "EXTRACTING")
    legacy = proxy.get(f"/aidp-mgmt/knowledge-bases/{KB}/upload-tasks")
    assert legacy.status_code == 200
    row = next(
        item for item in legacy.json()["value"] if item["file_uuid"] == RUNNING_UUID
    )
    assert "stages" not in row
    assert row["status"] == "2"

    assert (
        httpx.post(
            f"{mock_aidp}/_mock/history-stages?mode=present", timeout=10
        ).status_code
        == 200
    )
    assert (
        httpx.post(
            f"{mock_aidp}/_mock/archive-stages?mode=invalid", timeout=10
        ).status_code
        == 200
    )
    invalid = aidp_service.get_aidp_doc_archive_impl(
        mock_aidp, API_KEY, KB, COMPLETED_UUID
    )
    assert invalid["stage_durations"] == {}
    assert invalid["stage_progresses"] == {}
    assert invalid["total_duration"] == 270.0

    assert (
        httpx.post(
            f"{mock_aidp}/_mock/archive-stages?mode=missing", timeout=10
        ).status_code
        == 200
    )
    missing = aidp_service.get_aidp_doc_archive_impl(
        mock_aidp, API_KEY, KB, COMPLETED_UUID
    )
    assert missing["stage_durations"] == {}
    assert missing["stage_progresses"] == {}

    assert (
        httpx.post(
            f"{mock_aidp}/_mock/archive-stages?mode=valid", timeout=10
        ).status_code
        == 200
    )
    recovered = aidp_service.get_aidp_doc_archive_impl(
        mock_aidp, API_KEY, KB, COMPLETED_UUID
    )
    assert recovered["stage_durations"]["ocr"] == 120.0
