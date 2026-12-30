# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Offline regressions for knowledge test cleanup and ingestion observations."""

from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "automation"))
from d5.scenarios import scenario_reliability_deployment_special as recovery
from shared import postgres
from shared.factories.knowledge import confirm_file_deletion, process_owned_document


FILE_ID = "1" * 32


def receipt(http_status, **fields):
    return httpx.Response(http_status, json=fields, request=httpx.Request("DELETE", "http://fixture/documents"))


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [403, 404, 409])
async def test_first_delete_must_not_hide_rejection_or_unknown_file(status):
    with pytest.raises(AssertionError, match=f"got {status}"):
        await confirm_file_deletion(receipt(status), "test-index", FILE_ID)


@pytest.mark.asyncio
async def test_hidden_file_is_not_evidence_of_completed_deletion(monkeypatch):
    pending = receipt(200, status="pending", scope="full", deletion_pending=True,
                      lifecycle_status="DELETE_REQUESTED")
    query = Mock(return_value="DELETE_REQUESTED/DELETE_RUNTIME_PENDING")
    monkeypatch.setattr(postgres, "postgres_scalar", query)
    with pytest.raises(AssertionError, match="DELETE_RUNTIME_PENDING"):
        await confirm_file_deletion(pending, "test-index", FILE_ID, timeout=0)
    sql, = query.call_args.args
    assert FILE_ID in sql and "test-index" in sql
    query.return_value = "DELETED/DELETE_DONE"
    await confirm_file_deletion(pending, "test-index", FILE_ID, timeout=0)
    assert query.call_count == 2


@pytest.mark.asyncio
async def test_upload_waits_for_its_own_task(monkeypatch):
    previous = dict(task_id=None, attempt=0, status="UPLOADED", stage="UPLOAD",
                    worker=None, cleanse=None, runtime=None, error=None)
    completed = dict(previous, task_id="new", attempt=1, status="COMPLETED", stage="COMPLETE",
                     worker="completed", cleanse="completed", runtime="completed", error=None)
    states = Mock(side_effect=[previous, dict(completed, task_id='unrelated'), completed])
    monkeypatch.setattr(recovery, "_owned_file_state", states)
    monkeypatch.setattr(recovery, "asyncio", SimpleNamespace(
        to_thread=AsyncMock(side_effect=states), sleep=AsyncMock(),
    ))
    submitted = httpx.Response(201, json={"process_tasks": {"task_id": "new"}})
    api = SimpleNamespace(post=AsyncMock(return_value=submitted))
    uploaded = {"object_name": "fixture.txt", "record": {"file_id": FILE_ID},
                "payload": {"uploaded_filenames": ["fixture.txt"]}}
    assert await recovery._process_owned_file(api, "test-index", uploaded) == completed
    api.post.assert_awaited_once()
    assert states.call_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("durable_id", ["submitted", "unrelated"])
async def test_file_listing_is_bound_to_the_submitted_task(monkeypatch, durable_id):
    monkeypatch.setattr(postgres, "postgres_scalar", lambda sql: durable_id)
    uploaded = {"object_name": "fixture.txt", "record": {"file_id": FILE_ID},
                "payload": {"uploaded_filenames": ["fixture.txt"]}}
    item = {"file_id": FILE_ID, "status": "COMPLETED", "latest_task_id": "forwarded",
            "path_or_url": "fixture.txt"}
    api = SimpleNamespace(
        post=AsyncMock(return_value=receipt(201, process_tasks={"task_id": "submitted"})),
        get=AsyncMock(return_value=receipt(200, status="success", files=[item])),
    )
    if durable_id == "submitted":
        assert await process_owned_document(api, "test-index", uploaded) == durable_id
        api.get.assert_awaited_once_with("/indices/test-index/files")
    else:
        with pytest.raises(AssertionError):
            await process_owned_document(api, "test-index", uploaded)
        api.get.assert_not_awaited()
