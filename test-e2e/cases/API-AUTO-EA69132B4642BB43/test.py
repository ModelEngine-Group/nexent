# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the Management route and admission service up to the storage boundary."""

from contextlib import nullcontext
from unittest.mock import AsyncMock, Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from agentos.identity import ServicePrincipal
from management.api.file import management
from management.services.knowledge_base.ingestion import admission
from nexent.storage.errors import Unavailable

pytestmark = [pytest.mark.case_id("API-AUTO-EA69132B4642BB43"), pytest.mark.stage("D2")]
ROUTE = "/api/file/process"
FILE = {"file_id": "a" * 32, "path_or_url": "files/owned.txt", "filename": "owned.txt"}
BODY = {"files": [FILE], "index_name": "owned", "destination": "minio", "chunking_strategy": "basic"}


@pytest.fixture
def api(monkeypatch):
    actor = ServicePrincipal("owner", "tenant")
    monkeypatch.setattr(management, "get_current_user_id", lambda _: (actor.user_id, actor.tenant_id))
    permission = Mock()
    monkeypatch.setattr(management, "require_knowledge_base_edit_permission", permission)
    monkeypatch.setattr(admission, "knowledge_resource_ports", lambda *a, **kw: nullcontext(None))

    def select(records, identity, index, details, *, destination, context):
        assert identity == actor and index == "owned" and destination == "minio"
        return {"file_id": details["file_id"], "original_filename": details["filename"]}

    monkeypatch.setattr(admission, "resolve_ingestion_file", select)
    accept = AsyncMock()
    monkeypatch.setattr(admission, "default_coordinator", lambda: Mock(accept=accept))
    app = FastAPI()
    app.include_router(management.file_management_config_router, prefix="/api")
    with TestClient(app) as client:
        yield client, accept, permission


def test_owned_submission(api):
    client, accept, permission = api
    accept.return_value = {"process_task_id": "cleanse-owned-123"}
    response = client.post(ROUTE, json=BODY)
    assert response.status_code == 201
    assert response.json()["process_tasks"] == {"task_id": "cleanse-owned-123"}
    permission.assert_called_once_with("owned", "owner", "tenant")
    accept.assert_awaited_once()
    assert accept.await_args.args == (FILE["file_id"], ServicePrincipal("owner", "tenant"))
    assert accept.await_args.kwargs["chunking_strategy"] == "basic"


def test_invalid_input_never_submitted(api):
    client, accept, _ = api
    for field in ("files", "index_name", "destination"):
        assert client.post(ROUTE, json={k: v for k, v in BODY.items() if k != field}).status_code == 422
    accept.assert_not_awaited()


@pytest.mark.parametrize("fault", ["empty", "unavailable"])
def test_unconfirmed_admission_never_returns_task(api, fault):
    client, accept, _ = api
    if fault == "empty":
        accept.return_value = {"process_task_id": ""}
    else:
        accept.side_effect = Unavailable()
    response = client.post(ROUTE, json=BODY)
    assert response.status_code == 500
    assert response.json() == {"detail": "Data process service failed"}
    accept.assert_awaited_once()


def test_partial_failure_does_not_replay(api):
    client, accept, _ = api
    other = {**FILE, "file_id": "b" * 32}
    accept.side_effect = [{"process_task_id": "owned"}, {"process_task_id": ""}]
    response = client.post(ROUTE, json={**BODY, "files": [FILE, other]})
    assert response.status_code == 201
    body = response.json()
    assert body["process_tasks"]["task_ids"] == ["owned"]
    [failed] = body["failed_files"]
    assert failed["file_id"] == other["file_id"]
    assert failed["error_code"] == "KNOWLEDGE_OUTCOME_UNKNOWN"
    assert [call.args[0] for call in accept.await_args_list] == [FILE["file_id"], other["file_id"]]
