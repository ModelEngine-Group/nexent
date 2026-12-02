# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from contracts.agentos import ManagementOperation
from contracts.constants import environment
from contracts.northbound_a2a import NorthboundA2AResult, NorthboundA2ATask
from infrastructure.agentos_identity import ServicePrincipal, sign_call
from management.api.agent import a2a_ingress

ACTOR = ServicePrincipal("actor", "tenant")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(environment, "JWT_SECRET", "a2a-handoff-test")
    app = FastAPI()
    app.include_router(a2a_ingress.router)
    return TestClient(app)


@pytest.mark.parametrize("different_field,different_value", [
    ("endpoint_id", "another-endpoint"),
    ("caller_tenant_id", "another-tenant"),
    ("caller_user_id", "another-user"),
])
def test_get_and_project_reject_tasks_outside_the_signed_scope(client, mocker, different_field, different_value):
    task = {"endpoint_id": "agent", "caller_tenant_id": "tenant", "caller_user_id": "actor"}
    task[different_field] = different_value
    mocker.patch.object(a2a_ingress.repository, "get_task", return_value=task)
    finish = mocker.patch.object(a2a_ingress.repository, "finish_task", return_value=False)
    lookup = mocker.patch.object(a2a_ingress.a2a_server_service, "get_task")
    write = mocker.patch.object(a2a_ingress.a2a_server_service, "_store_agent_response")
    cases = (
        (ManagementOperation.GET_NORTHBOUND_A2A_TASK, NorthboundA2ATask(endpoint_id="agent", task_id="one")),
        (ManagementOperation.PROJECT_NORTHBOUND_A2A, NorthboundA2AResult(endpoint_id="agent", task_id="one", text="result")),
    )

    for operation, payload in cases:
        body = payload.model_dump_json().encode()
        token = sign_call(operation, body, ACTOR)
        assert client.post(operation.value, content=body).status_code == 401
        response = client.post(operation.value, content=body, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 404
        assert response.json() == {"detail": {"code": "A2A_TASK_NOT_FOUND"}}
    lookup.assert_not_called()
    write.assert_not_called()
    finish.assert_called_once_with("one", "agent", "tenant", "actor", "result", failed=False)


def test_repeated_projection_sets_terminal_state_and_stores_only_one_message(client, mocker):
    task = mocker.Mock(task_state="TASK_STATE_WORKING")
    session = MagicMock()
    session.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = task
    session.query.return_value.filter.return_value.count.return_value = 1
    mocker.patch.object(a2a_ingress.repository, "_get_db_session").return_value.__enter__.return_value = session
    operation = ManagementOperation.PROJECT_NORTHBOUND_A2A
    body = NorthboundA2AResult(endpoint_id="agent", task_id="one", text="result").model_dump_json().encode()
    token = sign_call(operation, body, ACTOR)

    for _ in range(2):
        assert client.post(operation.value, content=body, headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert task.task_state == "TASK_STATE_COMPLETED"
    assert task.result_data == {"message": "result"}
    session.add.assert_called_once()
    assert session.add.call_args.args[0].parts == [{"text": "result", "mediaType": "text/plain"}]
