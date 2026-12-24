# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Classify relationship business rejections without masking internal failures."""

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts.errors.exceptions import AgentNotFoundError, AgentRelationConflict, AgentRelationValidationError
from management.api.agent import configuration as api


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(api.agent_config_router)
    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.parametrize("error, status, message", [
    (AgentRelationValidationError("Agent cannot be related to itself"), 400, "Agent cannot be related to itself"),
    (AgentNotFoundError("private target"), 404, "Agent not found."),
    (RuntimeError("database unavailable"), 500, "Agent update error."),
    (ValueError("internal configuration failure"), 500, "Agent update error."),
])
def test_update_maps_only_business_errors_to_4xx(mocker, client, error, status, message):
    mocker.patch("management.api.agent.configuration.get_current_user_id", return_value=("user", "tenant"))
    update = mocker.patch("management.api.agent.configuration.update_agent_info_impl", new_callable=AsyncMock, side_effect=error)
    response = client.post("/agent/update", json={"agent_id": 1, "related_agent_ids": [1, 999]})
    assert response.status_code == status
    assert response.json() == {"detail": message}
    update.assert_awaited_once()


@pytest.mark.parametrize("method, path, payload, handler, code, references", [
    ("POST", "/agent/update", {"agent_id": 1, "related_agents": [], "expected_related_agents": []},
     "update_agent_info_impl", "collaborator_binding_changed", []),
    ("DELETE", "/agent", {"agent_id": 1}, "delete_agent_impl", "agent_version_in_use",
     [{"agent_id": 2, "version_no": 3, "display_name": "Parent"}]),
    ("DELETE", "/agent/1/versions/3", None, "delete_version_impl", "agent_version_in_use",
     [{"agent_id": 2, "version_no": 3, "display_name": "Parent"}]),
])
def test_relationship_conflicts_return_structured_409(mocker, client, method, path, payload, handler, code, references):
    mocker.patch.object(api, "get_current_user_id", return_value=("user", "tenant"))
    mocker.patch.object(api, "get_current_user_info", return_value=("user", "tenant", None))
    # The delete endpoint gates on agent:delete before reaching the handler.
    mocker.patch.object(api, "get_current_user_context", return_value=("user", "tenant", ("ADMIN",)))
    mocker.patch.object(api, "has_permission", return_value=True)
    operation = mocker.patch.object(api, handler, side_effect=AgentRelationConflict(code, references))

    response = client.request(method, path, json=payload)

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": code, "details": {"references": references}}}
    operation.assert_called_once()
