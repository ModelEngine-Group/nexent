# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Authorization boundaries for process-local thread snapshots."""

import pytest
from fastapi import HTTPException

from infrastructure.web.server.thread_capacity import operator_thread_capacity
from gateway.identity.context import identity_context


@pytest.mark.parametrize(
    ("identity", "status"),
    [
        (None, 401),
        ({"kind": "api_key", "roles": ["SU"]}, 401),
        ({"kind": "session", "roles": ["ADMIN"], "role": "SU"}, 403),
        ({"kind": "session", "roles": ["SU", "USER"]}, 403),
        ({"kind": "session", "roles": ["SU"]}, 200),
    ],
)
def test_only_verified_super_admin_sessions_read_thread_capacity(mocker, identity, status):
    manager = mocker.Mock()
    manager.snapshot.return_value = {"service_name": "runtime"}
    token = identity_context.set(identity)
    try:
        if status == 200:
            response = operator_thread_capacity(manager)
            assert response.status_code == 200
            assert response.body == b'{"service_name":"runtime"}'
            assert response.headers["Cache-Control"] == "no-store"
            manager.snapshot.assert_called_once_with()
        else:
            with pytest.raises(HTTPException) as error:
                operator_thread_capacity(manager)
            assert error.value.status_code == status
            manager.snapshot.assert_not_called()
    finally:
        identity_context.reset(token)
