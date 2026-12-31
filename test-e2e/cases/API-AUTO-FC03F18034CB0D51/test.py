# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from __future__ import annotations

from http import HTTPStatus
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from management.api.knowledge_base import vectordatabase as vdb_app


@pytest.mark.asyncio
@pytest.mark.case_id('API-AUTO-FC03F18034CB0D51')
@pytest.mark.stage('D2')
async def test_document_deletion_redis_cleanup_sink(monkeypatch):
    """Full deletion projects a compatibility summary without a second cleanup."""
    monkeypatch.setattr(vdb_app, "get_current_user_id", lambda authorization: ("user-1", "tenant-1"))
    permission = MagicMock(return_value=None)
    monkeypatch.setattr(vdb_app, "require_knowledge_base_edit_permission", permission)
    audit = MagicMock()
    monkeypatch.setattr(vdb_app, "record_security_event", audit)
    delete = AsyncMock()
    monkeypatch.setattr(vdb_app.ElasticSearchService, "delete_document_by_scope", delete)
    request = Request({"type": "http", "headers": []})

    async def run(scope="full", file_id="file-1"):
        return await vdb_app.delete_documents(
            http_request=request, index_name="idx", path_or_url=None,
            file_id=file_id, scope=scope, authorization="Bearer fixture",
        )

    delete.return_value = {"status": "success", "scope": "full", "message": "Deleted"}
    response = await run()
    delete.assert_awaited_once_with(
        "idx", None, "full", requested_by="user-1", tenant_id="tenant-1",
        file_id="file-1", remove_tags=True,
    )
    assert response["redis_cleanup"] == {
        "total_deleted": 0, "celery_tasks_deleted": 0, "cache_keys_deleted": 0, "errors": [],
    }
    assert response["message"] == "Deleted. Cleaned up 0 Redis records (0 tasks, 0 cache keys)."
    assert "redis_cleanup" not in delete.return_value
    assert audit.call_count == 1
    assert audit.call_args.kwargs["request"] is request
    assert audit.call_args.kwargs["details"]["scope"] == "full"

    for result in (
        {"status": "pending", "scope": "full", "deletion_pending": True},
        {"status": "success", "scope": "source_only", "source_available": False},
    ):
        delete.reset_mock()
        audit.reset_mock()
        delete.return_value = result.copy()
        assert await run(result["scope"]) == result
        delete.assert_awaited_once()
        audit.assert_called_once()

    audit.reset_mock()
    delete.reset_mock()
    with pytest.raises(HTTPException) as invalid:
        await run(file_id=None)
    assert invalid.value.status_code == HTTPStatus.BAD_REQUEST
    permission.side_effect = PermissionError("no edit permission")
    with pytest.raises(HTTPException) as denied:
        await run()
    assert denied.value.status_code == HTTPStatus.FORBIDDEN
    delete.assert_not_awaited()
    permission.side_effect = None
    delete.side_effect = ValueError("Invalid scope")
    with pytest.raises(HTTPException) as invalid_scope:
        await run("invalid")
    assert invalid_scope.value.status_code == HTTPStatus.BAD_REQUEST
    audit.assert_not_called()
