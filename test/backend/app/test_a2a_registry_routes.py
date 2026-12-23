# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Check tenant isolation and public error mapping at the external agent boundary."""

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from management.api.a2a import client


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint,method,args,missing", [
    (client.list_external_agents, "list_external_agents", (), False),
    (client.get_external_agent, "get_external_agent", (12,), True),
    (client.delete_external_agent, "delete_external_agent", (12,), True),
    (client.refresh_agent_card, "refresh_agent_card", (12,), True),
    (client.update_agent_protocol, "update_agent_protocol", (12, SimpleNamespace(protocol_type="http")), True),
])
async def test_agent_routes_forward_tenant_and_hide_failures(mocker, endpoint, method, args, missing):
    mocker.patch.object(client, "get_current_user_info", return_value=("actor", "tenant", "en"))
    operation = mocker.patch.object(client.a2a_client_service, method, return_value={"id": 12})
    response = await endpoint(*args)
    assert response.status_code == 200 and json.loads(response.body)["status"] == "success"
    assert "tenant" in (*operation.call_args.args, *operation.call_args.kwargs.values())
    if missing:
        operation.return_value = None
        with pytest.raises(HTTPException) as caught:
            await endpoint(*args)
        assert caught.value.status_code == 404
    operation.side_effect = RuntimeError("private upstream")
    with pytest.raises(HTTPException) as caught:
        await endpoint(*args)
    assert caught.value.status_code == 500 and "private" not in caught.value.detail


@pytest.mark.asyncio
@pytest.mark.parametrize("endpoint,method,args,missing", [
    (client.update_external_agent_security_credentials, "configure_security", (12, {}), True),
    (client.remove_external_agent_relation, "remove_relation", (1, 12), True),
    (client.list_external_relations, "relations", (1,), False),
    (client.get_external_sub_agents, "sub_agents", (1,), False),
    (client.create_nacos_config, "save_nacos", ({},), False),
    (client.list_nacos_configs, "list_nacos", (True,), False),
    (client.get_nacos_config, "get_nacos", ("cfg",), True),
    (client.update_nacos_config, "save_nacos", ("cfg", {}), True),
    (client.delete_nacos_config, "delete_nacos", ("cfg",), True),
])
async def test_registry_routes_bind_tenant(mocker, endpoint, method, args, missing):
    mocker.patch.object(client, "get_current_user_info", return_value=("actor", "tenant", "en"))
    registry = mocker.patch.object(client, "TenantAgentRegistry", autospec=True)
    operation = getattr(registry.return_value, method)
    operation.return_value = {"id": 1}
    response = await endpoint(*args)
    assert response.status_code == 200 and json.loads(response.body)["status"] == "success"
    registry.assert_called_once_with("tenant")
    operation.assert_called_once()
    if missing:
        operation.return_value = None
        with pytest.raises(HTTPException) as caught:
            await endpoint(*args)
        assert caught.value.status_code == 404
    operation.side_effect = RuntimeError("private upstream")
    with pytest.raises(HTTPException) as caught:
        await endpoint(*args)
    assert caught.value.status_code == 500 and "private" not in caught.value.detail
