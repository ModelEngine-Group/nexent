# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""A batch move reports rejected groups and lets any other failure reach the API layer."""
import importlib.machinery
import sys
import types
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.exc import OperationalError

# Mock external dependencies before importing
sys.modules['psycopg2'] = MagicMock()
boto3_module = types.ModuleType("boto3")
boto3_module.client = MagicMock()
boto3_module.resource = MagicMock()
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
sys.modules['boto3'] = boto3_module

# Patch storage factory and MinIO config validation to avoid errors during initialization
storage_client_mock = MagicMock()
minio_client_mock = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config',
      return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate',
      lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient',
      return_value=minio_client_mock).start()

from contracts.errors.exceptions import NotFoundException, ValidationError  # noqa: E402
from management.services.permission.identity.groups import batch_move_groups  # noqa: E402

SERVICE = "management.services.permission.identity.groups"
TENANT = "tenant-a"
ADMIN = {"user_id": "admin-a", "tenant_id": TENANT, "user_role": "ADMIN"}


def _lookup(group_id):
    """Answer query_groups for one ID (the new parent, a dict) and for a list of IDs (the moved groups)."""
    def row(group_id):
        return {"group_id": group_id, "tenant_id": TENANT, "group_path": f"/{group_id}/"}

    return row(group_id) if isinstance(group_id, int) else [row(item) for item in group_id]


@pytest.fixture
def move():
    """Identify the caller as an ADMIN of the tenant and capture the move of each group."""
    with patch(f"{SERVICE}.get_user_tenant_by_user_id", return_value=ADMIN), \
         patch(f"{SERVICE}.query_groups", side_effect=_lookup), \
         patch(f"{SERVICE}.move_group_subtree", return_value=1) as mock_move:
        yield mock_move


@pytest.mark.parametrize("rejection", [
    pytest.param(NotFoundException("Group 2 not found"), id="not-found"),
    pytest.param(ValidationError("Move would exceed the 5-level limit"), id="rejected"),
])
def test_batch_move_reports_a_rejected_group_and_moves_the_rest(move, rejection):
    """A group the hierarchy rules reject is listed as failed; the others still move."""
    move.side_effect = [1, rejection, 1]

    result = batch_move_groups([1, 2, 3], 9, "admin-a")

    assert result == {
        "moved": [{"group_id": 1, "updated_count": 1}, {"group_id": 3, "updated_count": 1}],
        "failed": [{"group_id": 2, "reason": str(rejection)}],
        "moved_count": 2,
        "failed_count": 1,
    }
    assert [call.kwargs["group_id"] for call in move.call_args_list] == [1, 2, 3]


def test_batch_move_lets_a_database_failure_reach_the_api_layer(move):
    """A failed database call is not a verdict on one group and is not swallowed.

    Reporting it as a rejected group would answer 200 with a "failed" entry
    while the groups still to be moved were never attempted, and the real
    cause would exist only as a log line.
    """
    move.side_effect = OperationalError("UPDATE tenant_group_info_t", {}, Exception("connection lost"))

    with pytest.raises(OperationalError):
        batch_move_groups([1, 2, 3], 9, "admin-a")

    # The batch stops at the failure instead of moving on with a broken connection.
    assert move.call_count == 1
