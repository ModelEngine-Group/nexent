# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Versioned memory reads cannot be cached, and tenant edits require authorization."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response

from management.api.memory import long_term as api


@pytest.fixture
def service(mocker):
    mocker.patch.object(api, "get_current_user_id", return_value=("user", "tenant"))
    return mocker.patch.object(api, "get_memory_long_term_service").return_value


def test_user_history_is_scoped_and_never_cached(service):
    active, history, version = Response(), Response(), Response()
    service.get_active.return_value = None
    assert api.get_active("user", active) == {"empty": True, "version": None}
    service.get_active.assert_called_once_with("tenant", "user", "user")
    service.list_versions.return_value = [{"id": 5}]
    assert api.list_versions("user", history, limit=1) == {"items": [{"id": 5}], "count": 1}
    service.list_versions.assert_called_once_with("tenant", "user", "user", 1)
    service.get_version.return_value = {"id": 5}
    assert api.get_version("user", 5, version) == {"id": 5}
    for response in (active, history, version):
        assert "no-store" in response.headers["cache-control"]
    service.get_version.return_value = None
    with pytest.raises(HTTPException) as caught:
        api.get_version("user", 6, Response())
    assert caught.value.status_code == 404


@pytest.mark.parametrize("method", ["create_manual", "activate"])
def test_tenant_edits_check_permissions_and_expected_version(service, mocker, method):
    allowed = mocker.patch.object(api, "holds_tenant_memory_point", return_value=False)
    payload = SimpleNamespace(content="updated", expected_active_version_id=4)
    operation = getattr(service, method)

    def edit():
        if method == "activate":
            return api.activate_version("tenant", 5, payload)
        return api.create_version("tenant", payload)

    with pytest.raises(HTTPException) as caught:
        edit()
    assert caught.value.status_code == 403
    operation.assert_not_called()
    allowed.return_value = True
    operation.return_value = {"id": 5}
    assert edit() == {"id": 5}
    operation.assert_called_once_with("tenant", "user", "tenant", 5 if method == "activate" else "updated", 4)
    operation.side_effect = api.LongTermMemoryConflict("stale")
    with pytest.raises(HTTPException) as stale:
        edit()
    assert stale.value.status_code == 409
    operation.side_effect = None if method == "activate" else api.LongTermMemoryError("invalid")
    operation.return_value = None
    with pytest.raises(HTTPException) as rejected:
        edit()
    assert rejected.value.status_code == (404 if method == "activate" else 422)
