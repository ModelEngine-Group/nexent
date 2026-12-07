# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from management.api.agent.agent import agent_config_router


@pytest.fixture
def discovery_client():
    app = FastAPI()
    app.include_router(agent_config_router)
    with TestClient(app) as client:
        yield client


def test_chat_discovery_page_binds_identity_and_filters(mocker, discovery_client):
    mocker.patch(
        "management.api.agent.agent.get_current_user_info",
        return_value=("reader", "tenant", "en"),
    )
    list_page = mocker.patch(
        "management.api.agent.agent.list_published_discovery_page",
        new_callable=AsyncMock,
        return_value={"items": [{"agent_id": 7}], "total": 31},
    )
    response = discovery_client.get(
        "/agent/published_list/page",
        params=[("tab", "recent"), ("search", "finance"), ("page", "2"),
                ("page_size", "12"), ("agent_id", "7"), ("agent_id", "4")],
    )
    assert response.status_code == 200
    assert response.json() == {"items": [{"agent_id": 7}], "total": 31}
    list_page.assert_awaited_once_with(
        ["tenant", ASSET_OWNER_TENANT_ID], "reader", "recent", "finance", 2, 12, [7, 4],
    )


@pytest.mark.parametrize("params", [{"page": 0}, {"page_size": 51}, {"tab": "other"}])
def test_chat_discovery_page_rejects_invalid_filters(mocker, discovery_client, params):
    list_page = mocker.patch("management.api.agent.agent.list_published_discovery_page", new_callable=AsyncMock)
    response = discovery_client.get("/agent/published_list/page", params=params)
    assert response.status_code == 422
    list_page.assert_not_awaited()


def test_chat_published_lookup_does_not_disclose_an_invisible_agent(mocker, discovery_client):
    mocker.patch(
        "management.api.agent.agent.get_current_user_info",
        return_value=("reader", "tenant", "en"),
    )
    lookup = mocker.patch(
        "management.api.agent.agent.get_published_agent_for_chat", new_callable=AsyncMock, return_value=None,
    )
    response = discovery_client.get("/agent/7/published")
    assert response.status_code == 404
    lookup.assert_awaited_once_with(["tenant", ASSET_OWNER_TENANT_ID], "reader", 7)


def test_chat_published_lookup_returns_the_agent_in_asset_owner_scope(mocker, discovery_client):
    mocker.patch(
        "management.api.agent.agent.get_current_user_info",
        return_value=("reader", ASSET_OWNER_TENANT_ID, "en"),
    )
    agent = {"agent_id": 7, "name": "Research", "current_version_no": 2}
    lookup = mocker.patch(
        "management.api.agent.agent.get_published_agent_for_chat", new_callable=AsyncMock, return_value=agent,
    )
    response = discovery_client.get("/agent/7/published")

    assert response.status_code == 200
    assert response.json() == agent
    lookup.assert_awaited_once_with([ASSET_OWNER_TENANT_ID], "reader", 7)
