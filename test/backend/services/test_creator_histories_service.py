# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Service-level pagination contract for owned creator histories."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

# Object storage is outside this proof boundary; mirror the sibling service suites.
with (
    patch(
        "nexent.storage.storage_client_factory.create_storage_client_from_config",
        return_value=MagicMock(),
    ),
    patch("nexent.storage.minio_config.MinIOStorageConfig.validate", lambda self: None),
):
    from management.services.conversation import creator_histories as service


@pytest.mark.parametrize("offset,limit", [(0, 20), (1, 1), (2, 3)])
def test_pagination_parameters_reach_the_page_query(offset, limit):
    """Retention caps the set; the caller's window must still slide within it."""
    page = {"items": [], "metadata": {"total": 0}}
    with (
        patch.object(service, "query_agent_records_for_nl2agent",
                     return_value=[{"version_no": 0, "delete_flag": "N"}]),
        patch.object(service, "system_agent_provider") as provider,
        patch.object(service, "retain_creator_histories") as retain,
        patch.object(service, "get_conversation_list_page", return_value=page) as query,
    ):
        provider.get_creator_ref.return_value = SimpleNamespace(agent_id=9)
        result = service.list_creator_histories(
            kind="agent", target_id=201, user_id="user-a", tenant_id="tenant-a",
            offset=offset, limit=limit)
        assert result == {"items": [], "total": 0}
        retain.assert_called_once_with("user-a", 9, {"type": "agent", "id": 201})
        kwargs = query.call_args.kwargs
        assert kwargs["offset"] == offset, "caller offset was discarded"
        assert kwargs["limit"] == limit, "caller limit was discarded"
        assert kwargs["creator_agent_id"] == 9
        assert kwargs["creator_target"] == {"type": "agent", "id": 201}


def test_invalid_pagination_is_rejected_before_any_query():
    with (
        patch.object(service, "query_agent_records_for_nl2agent") as access,
        patch.object(service, "get_conversation_list_page") as query,
    ):
        with pytest.raises(ValueError):
            service.list_creator_histories(kind="agent", target_id=201,
                                           user_id="user-a", tenant_id="tenant-a",
                                           offset=-1, limit=1)
        with pytest.raises(ValueError):
            service.list_creator_histories(kind="agent", target_id=201,
                                           user_id="user-a", tenant_id="tenant-a",
                                           offset=0, limit=101)
        access.assert_not_called()
        query.assert_not_called()