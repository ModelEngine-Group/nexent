# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Document deletion submits through the managed coordinator."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from infrastructure.agentos_identity import ServicePrincipal
from management.services.knowledge_base.deletion import execute as deletion


@pytest.mark.parametrize("scope", ["full", "source_only"])
async def test_document_deletion_delegates_with_current_actor(mocker, scope):
    request = AsyncMock(return_value={"status": "DELETED"})
    ingestion = mocker.patch.object(deletion, "default_coordinator")
    coordinator = mocker.patch.object(
        deletion, "default_deletion_coordinator", return_value=SimpleNamespace(request=request)
    )
    project = mocker.patch.object(deletion, "project_deletion", return_value={"status": "success"})

    result = await deletion.KnowledgeBaseDocumentDeletionService.delete_document_by_scope(
        "kb", "source.txt", scope, requested_by="editor", tenant_id="tenant", file_id="a" * 32, remove_tags=True
    )

    assert result == {"status": "success"}
    coordinator.assert_called_once_with(ingestion.return_value)
    request.assert_awaited_once_with(
        "kb", "source.txt", scope, ServicePrincipal("editor", "tenant"), file_id="a" * 32, remove_tags=True
    )
    project.assert_called_once_with({"status": "DELETED"})
