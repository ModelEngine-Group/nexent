# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Server registrations must remain tenant-scoped on read and write."""

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from management.api.a2a import server


SETTINGS = SimpleNamespace(card_overrides={}, is_enabled=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint,method,args", [
    (server.enable_a2a_server, "enable_a2a", (42, SETTINGS)),
    (server.disable_a2a_server, "disable_a2a", (42,)),
    (server.get_a2a_settings, "get_registration", (42,)),
    (server.update_a2a_settings, "update_settings", (42, SETTINGS)),
    (server.list_a2a_agents, "list_registrations", ()),
])
async def test_registration_routes(mocker, endpoint, method, args):
    mocker.patch.object(server, "get_current_user_info", return_value=("actor", "tenant", "en"))
    operation = mocker.patch.object(server.a2a_server_service, method, return_value={"agent_id": 42})
    response = await endpoint(*args)
    assert response.status_code == 200 and json.loads(response.body)["status"] == "success"
    assert "tenant" in (*operation.call_args.args, *operation.call_args.kwargs.values())
    if args:
        if method == "get_registration":
            operation.return_value = None
        else:
            operation.side_effect = server.EndpointNotFoundError("missing")
        with pytest.raises(HTTPException) as missing:
            await endpoint(*args)
        assert missing.value.status_code == 404
    operation.side_effect = RuntimeError("private")
    with pytest.raises(HTTPException) as caught:
        await endpoint(*args)
    assert caught.value.status_code == 500 and "private" not in caught.value.detail
