# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace
from unittest.mock import MagicMock, sentinel

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentos.protocol import ManagementOperation
from contracts.constants import environment
from agentos.northbound.a2a import NorthboundA2APrepare, NorthboundA2AResult, NorthboundA2ATask
from agentos.identity import ServicePrincipal
from permission.identity.agentos import sign_call
from management.api.agent.ingress import a2a as a2a_ingress
from management.services.a2a import service as a2a_service

ACTOR = ServicePrincipal("actor", "tenant")


def post(client, operation, payload):
    body = payload.model_dump_json().encode()
    return client.post(operation.value, content=body,
                       headers={"Authorization": f"Bearer {sign_call(operation, body, ACTOR)}"})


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
    mocker.patch.object(a2a_service.a2a_agent_db, "get_task", return_value=task)
    finish = mocker.patch.object(a2a_service.a2a_agent_db, "finish_task", return_value=False)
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
    mocker.patch.object(a2a_service.a2a_agent_db, "_get_db_session").return_value.__enter__.return_value = session
    operation = ManagementOperation.PROJECT_NORTHBOUND_A2A
    body = NorthboundA2AResult(endpoint_id="agent", task_id="one", text="result").model_dump_json().encode()
    token = sign_call(operation, body, ACTOR)

    for _ in range(2):
        assert client.post(operation.value, content=body, headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert task.task_state == "TASK_STATE_COMPLETED"
    assert task.result_data == {"message": "result"}
    session.add.assert_called_once()
    assert session.add.call_args.args[0].parts == [{"text": "result", "mediaType": "text/plain"}]


@pytest.mark.parametrize(("error", "status", "code"), [
    (a2a_ingress.EndpointNotFoundError, 404, "A2A_ENDPOINT_NOT_FOUND"),
    (a2a_ingress.AgentNotEnabledError, 503, "A2A_ENDPOINT_DISABLED"),
    (a2a_ingress.TaskNotFoundError, 404, "A2A_TASK_NOT_FOUND"),
    (a2a_ingress.UnsupportedOperationError, 409, "A2A_UNSUPPORTED_OPERATION"),
])
def test_preparation_maps_domain_errors_before_compilation(client, mocker, error, status, code):
    message = {"message": {"parts": [{"text": "hello"}]}}
    prepare = mocker.patch.object(a2a_ingress.a2a_server_service, "prepare_message", side_effect=error("unavailable"))
    snapshot = mocker.patch.object(a2a_ingress, "prepare_a2a_snapshot")

    result = post(client, ManagementOperation.PREPARE_NORTHBOUND_A2A,
                  NorthboundA2APrepare(endpoint_id="agent", message=message, token_id=4))

    assert result.status_code == status
    assert result.json()["detail"]["code"] == code
    prepare.assert_called_once_with("agent", message, 4, ACTOR.user_id, ACTOR.tenant_id)
    snapshot.assert_not_awaited()


@pytest.mark.parametrize("compiler_failure", [False, True])
def test_owned_continuation_keeps_task_receipt_when_snapshot_is_unavailable(client, mocker, compiler_failure):
    message = {"message": {"taskId": "one", "parts": [{"text": "continue"}]}}
    service = a2a_ingress.a2a_server_service
    mocker.patch.object(service.adapter, "parse_a2a_message", return_value=message)
    read = mocker.patch.object(a2a_service.a2a_agent_db, "get_task", return_value={
        "endpoint_id": "agent", "caller_tenant_id": ACTOR.tenant_id, "caller_user_id": ACTOR.user_id,
    })
    prepared = SimpleNamespace(task_id="one", context_id="context", is_complex=True)
    mocker.patch.object(service, "prepare_message", return_value=prepared)
    build = mocker.patch.object(service, "build_run_request", return_value=sentinel.run)
    convert = mocker.patch.object(service, "make_agent_request", return_value=sentinel.request)
    compile_run = mocker.patch.object(a2a_ingress, "prepare_a2a_snapshot", return_value=None,
                                      side_effect=ValueError("missing model") if compiler_failure else None)

    result = post(client, ManagementOperation.PREPARE_NORTHBOUND_A2A,
                  NorthboundA2APrepare(endpoint_id="agent", message=message))

    assert result.status_code == 200
    assert result.json() == {"snapshot": None, "error": "Agent resources could not be prepared for AgentOS",
                             "task_id": "one", "context_id": "context", "is_complex": True}
    read.assert_called_once_with("one")
    build.assert_called_once_with(prepared)
    convert.assert_called_once_with(prepared, sentinel.run)
    compile_run.assert_awaited_once_with(sentinel.request, ACTOR.user_id, ACTOR.tenant_id)


@pytest.mark.parametrize("deleted", [False, True])
def test_get_task_handles_disappearance_after_ownership_check(client, mocker, deleted):
    mocker.patch.object(a2a_service.a2a_agent_db, "get_task", return_value={
        "endpoint_id": "agent", "caller_tenant_id": ACTOR.tenant_id, "caller_user_id": ACTOR.user_id,
    })
    lookup = mocker.patch.object(a2a_ingress.a2a_server_service, "get_task", return_value={"id": "one"},
                                 side_effect=a2a_ingress.TaskNotFoundError if deleted else None)

    result = post(client, ManagementOperation.GET_NORTHBOUND_A2A_TASK,
                  NorthboundA2ATask(endpoint_id="agent", task_id="one"))

    assert result.status_code == (404 if deleted else 200)
    assert result.json() == ({"detail": {"code": "A2A_TASK_NOT_FOUND"}} if deleted else {"id": "one"})
    lookup.assert_called_once_with("one", ACTOR.user_id, ACTOR.tenant_id)


@pytest.mark.parametrize("failed", [False, True])
def test_projection_without_task_records_endpoint_result(client, mocker, failed):
    service = a2a_ingress.a2a_server_service
    record_success = mocker.patch.object(service, "_store_agent_response")
    record_failure = mocker.patch.object(service, "_store_error_response")
    finish = mocker.patch.object(a2a_service.a2a_agent_db, "finish_task")

    result = post(client, ManagementOperation.PROJECT_NORTHBOUND_A2A,
                  NorthboundA2AResult(endpoint_id="agent", task_id=None, text="result", failed=failed))

    assert result.status_code == 200
    chosen, other = (record_failure, record_success) if failed else (record_success, record_failure)
    chosen.assert_called_once_with(None, "result", "agent")
    other.assert_not_called()
    finish.assert_not_called()
