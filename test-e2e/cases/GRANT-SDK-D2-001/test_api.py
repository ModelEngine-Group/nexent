# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest

from shared.http import assert_status, client

pytestmark = [pytest.mark.case_id("GRANT-SDK-D2-001"), pytest.mark.stage("D2")]


@pytest.mark.asyncio
@pytest.mark.parametrize("resource_type", ["kb", "aidp_kb", "agent", "mcp", "skill", "model"])
async def test_config_options(tenant_a_user, resource_type):
    async with client("config", token=tenant_a_user.access_token) as api:
        response = await api.get("/grant/config", params={"resource_type": resource_type})

    assert_status(response, 200)
    body = response.json()
    assert body["message"] == "ok"
    config = body["data"]
    assert config["resource_type"] == resource_type
    if resource_type == "model":
        assert [item["code"] for item in config["scopes"]] == ["all", "groups"]
        assert [item["code"] for item in config["actions"]] == ["use"]
        assert (config["default_scope"], config["default_action"]) == ("all", "use")
    else:
        assert [item["code"] for item in config["scopes"]] == (["groups"] if resource_type == "aidp_kb" else ["groups", "all"])
        assert [item["code"] for item in config["actions"]] == ["view", "edit"]
        assert (config["default_scope"], config["default_action"]) == ("groups", "view")
    for scope in config["scopes"]:
        assert scope["name_zh"] and scope["name_en"]
    for action in config["actions"]:
        assert action["name_zh"] and action["name_en"] and action["description_zh"]


@pytest.mark.asyncio
async def test_config_requires_session():
    async with client("config") as api:
        response = await api.get("/grant/config", params={"resource_type": "kb"})

    assert_status(response, 401)


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [{}, {"resource_type": "unknown"}])
async def test_config_rejects_invalid_resource_type(tenant_a_user, params):
    async with client("config", token=tenant_a_user.access_token) as api:
        response = await api.get("/grant/config", params=params)

    assert_status(response, 422)
    assert any(error["loc"] == ["query", "resource_type"] for error in response.json()["detail"])
