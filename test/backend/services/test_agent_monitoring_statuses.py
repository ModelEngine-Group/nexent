# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify the Management projection used by Agent monitoring."""

import pytest
from fastapi import HTTPException

from management.api.agent import configuration as agent_api
from management.services.agent import versions


def test_monitoring_status_uses_published_snapshot_and_includes_disabled(mocker):
    candidates = mocker.patch.object(versions, "query_agent_list_candidates_by_tenant_id", return_value=[
        {"agent_id": 1, "enabled": True, "current_version_no": 2, "model_ids": []},
        {"agent_id": 2, "enabled": True, "current_version_no": 4, "model_ids": [8]},
        {"agent_id": 3, "enabled": False, "current_version_no": 2},
        {"agent_id": 4, "enabled": True, "current_version_no": None},
        {"agent_id": 5, "enabled": True, "current_version_no": 3},
    ])
    snapshots = mocker.patch.object(versions, "query_agent_snapshots", return_value={
        1: ({"model_ids": [7, 8]}, [], []),
        2: ({"model_ids": [7]}, [], []),
    })

    valid_models = mocker.patch.object(versions, "get_valid_model_ids", return_value=[8])

    assert versions.list_agent_monitoring_statuses("tenant") == [
        {"agent_id": 1, "enabled": True, "is_available": True},
        {"agent_id": 2, "enabled": True, "is_available": False},
        {"agent_id": 3, "enabled": False, "is_available": None},
        {"agent_id": 4, "enabled": True, "is_available": None},
        {"agent_id": 5, "enabled": True, "is_available": None},
    ]
    candidates.assert_called_once_with("tenant", include_disabled=True)
    snapshots.assert_called_once_with({1: 2, 2: 4, 5: 3}, "tenant", include_shared=False)
    valid_models.assert_called_once_with([7, 8], "tenant")


@pytest.mark.asyncio
@pytest.mark.parametrize(("roles", "target", "allowed"), [
    (("OPS",), "viewer-tenant", True),
    (("OPS",), "foreign-tenant", False),
    (("USER",), "viewer-tenant", False),
    (("SU",), "foreign-tenant", True),
])
async def test_agent_monitoring_status_inventory_scope(mocker, roles, target, allowed):
    async def run_read(_task, handler, *args):
        return handler(*args)

    mocker.patch.object(agent_api, "run_management_read", side_effect=run_read)
    mocker.patch.object(agent_api, "get_current_user_context", return_value=("viewer", "viewer-tenant", roles))
    mocker.patch("permission.resources.access.has_permission", return_value=roles != ("USER",))
    rows = [{"agent_id": 1, "enabled": False, "is_available": None}]
    list_statuses = mocker.patch.object(agent_api, "list_agent_monitoring_statuses", return_value=rows)
    if allowed:
        assert await agent_api.list_all_agent_info_api(
            tenant_id=target, authorization="session", monitoring_status_only=True,
        ) == {"data": rows}
        list_statuses.assert_called_once_with(target)
    else:
        with pytest.raises(HTTPException) as error:
            await agent_api.list_all_agent_info_api(
                tenant_id=target, authorization="session", monitoring_status_only=True,
            )
        assert error.value.status_code == 403
        list_statuses.assert_not_called()
