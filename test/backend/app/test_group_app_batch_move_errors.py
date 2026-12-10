# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""HTTP projection of a batch move: per-group rejections stay a 200, anything else is a traced 500."""
import importlib.machinery
import logging
import sys
import types
from http import HTTPStatus
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

# Mock external dependencies before importing
boto3_module = types.ModuleType("boto3")
boto3_module.client = MagicMock()
boto3_module.resource = MagicMock()
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
sys.modules['boto3'] = boto3_module
sys.modules['psycopg2'] = MagicMock()

storage_client_mock = MagicMock()
minio_mock = MagicMock()
minio_mock._ensure_bucket_exists = MagicMock()
minio_mock.client = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config',
      return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate', lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient', return_value=minio_mock).start()
patch('elasticsearch.Elasticsearch', return_value=MagicMock()).start()

from management.api.identity.group import router  # noqa: E402

API = "management.api.identity.group"
HEADERS = {"Authorization": "Bearer token"}
BODY = {"group_ids": [1, 2], "parent_group_id": 9}


@pytest.fixture(scope="module")
def client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_batch_move_returns_the_rejections_of_the_moved_groups(client):
    """A group the hierarchy rules reject is part of a successful answer."""
    result = {
        "moved": [{"group_id": 1, "updated_count": 1}],
        "failed": [{"group_id": 2, "reason": "Move would exceed the 5-level limit"}],
        "moved_count": 1,
        "failed_count": 1,
    }
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.batch_move_groups", return_value=result):
        response = client.put("/groups/batch/parent", json=BODY, headers=HEADERS)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["data"] == result


def test_batch_move_answers_500_with_the_traceback_for_an_infrastructure_error(client, caplog):
    """A failure that is not a rejection of one group is neither hidden in a 200 nor reduced to a message.

    The response stays a fixed message that names no internals; the traceback
    of the real cause goes to the service log.
    """
    failure = OperationalError("UPDATE nexent.tenant_group_info_t", {}, Exception("connection lost"))
    with patch(f"{API}.get_current_user_id", return_value=("admin-a", "tenant-a")), \
         patch(f"{API}.batch_move_groups", side_effect=failure), \
         caplog.at_level(logging.ERROR, logger=API):
        response = client.put("/groups/batch/parent", json=BODY, headers=HEADERS)

    assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
    assert response.json() == {"detail": "Failed to move groups"}
    assert "connection lost" not in response.text
    record = next(record for record in caplog.records if record.name == API)
    assert record.exc_info is not None
    assert record.exc_info[1] is failure
