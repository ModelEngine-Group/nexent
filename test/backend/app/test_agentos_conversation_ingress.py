# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contracts.conversation.messages import NO_ASSISTANT_MESSAGE
from types import SimpleNamespace
from unittest.mock import AsyncMock, sentinel

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis.exceptions import RedisError
from starlette.responses import JSONResponse

from agentos.protocol import (
    AgentLegacyResume,
    AgentResume,
    AgentRunReference,
    CompatibilityConversationRun,
    ManagementOperation,
    PreparedAgentRun,
    PreparedConversationIngress,
    PreparedEphemeralRun,
    WorkbenchDebugSkillLookup,
)
from contracts.constants import environment
from contracts.errors.exceptions import RunModelControlsError, WorkbenchError
from agentos.errors import RuntimeServiceUnavailableError
from agentos.identity import ServicePrincipal
from permission.identity.agentos import sign_call
from management.api.agent.ingress import conversation as conversation_ingress

ACTOR = ServicePrincipal("owner", "tenant")
REFERENCE = AgentRunReference(conversation_id=42, run_id="a" * 32)
PAYLOAD = CompatibilityConversationRun(request={"query": "hello", "agent_id": 7}, idempotency_key="once")
SNAPSHOT = PreparedAgentRun.model_validate({
    **REFERENCE.model_dump(), "mode": "nexent", "input": {"query": "hello"}, "language": "en",
    "resource": {"agent_id": 7, "version_no": 2, "name": "agent", "description": "test",
                 "prompt_templates": {"system_prompt": "Answer"}},
    "models": {"llm": {"model_id": 11, "alias": "demo", "revision": "revision"}},
})


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(environment, "JWT_SECRET", "conversation-ingress-fixture")
    app = FastAPI()
    app.include_router(conversation_ingress.router)
    return TestClient(app)


def post(client, operation, payload, *, signer=ACTOR, signed_operation=None):
    body = payload.model_dump_json().encode()
    token = sign_call(signed_operation or operation, body, signer)
    return client.post(operation.value, content=body, headers={"Authorization": f"Bearer {token}"})


def test_signed_prepare_returns_snapshot_without_starting_runtime(client, monkeypatch):
    runtime_client = SimpleNamespace(find_active_run=AsyncMock(), start_prepared_run=AsyncMock())

    async def claim(payload, user_id, tenant_id, dispatch, *, owner, include_claim_headers):
        assert owner == "management"
        assert (user_id, tenant_id, include_claim_headers) == (ACTOR.user_id, ACTOR.tenant_id, True)
        return await dispatch(payload.model_copy(update={"claimed_run_id": REFERENCE.run_id}), user_id, tenant_id)

    stage = AsyncMock(return_value=SimpleNamespace(
        snapshot=SNAPSHOT, created=True, workbench=None, knowledge=None,
    ))
    monkeypatch.setattr(conversation_ingress, "_agentos_client", lambda: runtime_client)
    monkeypatch.setattr(conversation_ingress, "submit_conversation", claim)
    monkeypatch.setattr(conversation_ingress.prepared_turn, "stage_conversation_turn", stage)

    response = post(client, ManagementOperation.PREPARE_CONVERSATION, PAYLOAD)

    assert response.status_code == 200
    result = PreparedConversationIngress.model_validate_json(response.content)
    assert (result.snapshot.run_id, result.snapshot.conversation_id, result.created) == (REFERENCE.run_id, 42, True)
    assert response.headers["cache-control"] == "no-store"
    assert stage.await_args.args[0].claimed_run_id == REFERENCE.run_id
    assert stage.await_args.args[2:] == (ACTOR.user_id, ACTOR.tenant_id)
    assert stage.await_args.kwargs["find_active_run"] is runtime_client.find_active_run
    runtime_client.start_prepared_run.assert_not_awaited()


def test_prepare_preserves_duplicate_claim_response(client, monkeypatch):
    duplicate = JSONResponse({"run_id": REFERENCE.run_id, "status": "pending"}, status_code=202,
                             headers={"Retry-After": "1"})
    claim = AsyncMock(return_value=duplicate)
    monkeypatch.setattr(conversation_ingress, "submit_conversation", claim)

    response = post(client, ManagementOperation.PREPARE_CONVERSATION, PAYLOAD)

    assert response.status_code == 202
    assert response.json()["run_id"] == REFERENCE.run_id
    assert response.headers["retry-after"] == "1"


@pytest.mark.parametrize(
    "payload",
    [PAYLOAD.model_copy(update={"resume": True}), PAYLOAD.model_copy(update={"claimed_run_id": REFERENCE.run_id})],
)
def test_prepare_rejects_requests_outside_the_new_turn_boundary(client, monkeypatch, payload):
    claim = AsyncMock()
    monkeypatch.setattr(conversation_ingress, "submit_conversation", claim)

    assert post(client, ManagementOperation.PREPARE_CONVERSATION, payload).status_code == 422

    claim.assert_not_awaited()


@pytest.mark.parametrize("owns", [False, True])
def test_confirm_is_bound_to_reference_and_signed_actor(client, monkeypatch, owns):
    turn = SimpleNamespace(reference=REFERENCE)
    lookup = AsyncMock(return_value=turn) if owns else AsyncMock(side_effect=PermissionError)
    confirm = AsyncMock(return_value=turn)
    monkeypatch.setattr(conversation_ingress, "run_blocking", lookup)
    monkeypatch.setattr(conversation_ingress, "_agentos_client", lambda: None)
    monkeypatch.setattr(conversation_ingress.prepared_turn, "confirm_conversation_turn", confirm)

    response = post(client, ManagementOperation.CONFIRM_CONVERSATION, REFERENCE)

    lookup.assert_awaited_once_with(
        "agentos-prepared-turn", conversation_ingress.prepared_turn.read_owned_turn,
        REFERENCE, ACTOR.user_id, ACTOR.tenant_id, lane="control-io", owner="management",
    )
    if owns:
        assert response.status_code == 200
        assert response.json() == REFERENCE.model_dump()
        confirm.assert_awaited_once_with(turn, None)
    else:
        assert response.status_code == 404
        confirm.assert_not_awaited()


def test_confirm_rejects_a_signature_for_a_different_operation(client, monkeypatch):
    lookup = AsyncMock()
    monkeypatch.setattr(conversation_ingress, "run_blocking", lookup)

    response = post(
        client, ManagementOperation.CONFIRM_CONVERSATION, REFERENCE,
        signed_operation=ManagementOperation.PREPARE_CONVERSATION,
    )

    assert response.status_code == 401
    lookup.assert_not_awaited()


@pytest.mark.parametrize(("turn_state", "status"), [("confirmed", 200), ("settled", 200), ("staged", 409)])
def test_projection_only_processes_a_confirmed_turn(client, monkeypatch, turn_state, status):
    turn = (
        None if turn_state == "settled"
        else SimpleNamespace(reference=REFERENCE, assistant_message_id=19 if turn_state == "confirmed" else None)
    )
    lookup = AsyncMock(return_value=turn)
    project = AsyncMock()
    monkeypatch.setattr(conversation_ingress, "run_blocking", lookup)
    monkeypatch.setattr(conversation_ingress, "_agentos_client", lambda: None)
    monkeypatch.setattr(conversation_ingress.prepared_turn, "finish_conversation_projection", project)

    response = post(client, ManagementOperation.PROJECT_CONVERSATION, REFERENCE)

    assert response.status_code == status
    if turn_state == "confirmed":
        project.assert_awaited_once_with(turn, None)
    else:
        project.assert_not_awaited()


@pytest.mark.parametrize(("mode", "status", "detail"), [
    ("invalid", 422, {"code": "AGENTOS_INVALID_REQUEST"}),
    ("disabled", 404, {"code": "WORKBENCH_DISABLED"}),
    ("unsupported", 422, "Agent resources could not be prepared for AgentOS"),
    ("pending", 409, None),
])
def test_prepare_checks_request_and_pending_turn_before_claim(client, mocker, mode, status, detail):
    request = {"query": "hello", "agent_id": 7, "conversation_id": 42}
    if mode == "invalid":
        request["agent_id"] = "invalid"
    if mode == "disabled":
        request["entrypoint"] = "workbench"
    mocker.patch.object(conversation_ingress, "ENABLE_AGENT_WORKBENCH", False)
    mocker.patch.object(conversation_ingress.prepared_turn, "is_prepared_candidate",
                        return_value=mode == "disabled")
    lookup = mocker.patch.object(conversation_ingress.prepared_turn, "find_pending_turn",
                                 return_value=mode == "pending")
    claim = mocker.patch.object(conversation_ingress, "submit_conversation")

    response = post(client, ManagementOperation.PREPARE_CONVERSATION,
                    CompatibilityConversationRun(request=request))

    assert response.status_code == status
    if detail is not None:
        assert response.json()["detail"] == detail
    if mode in {"unsupported", "pending"}:
        lookup.assert_awaited_once_with(42, ACTOR.user_id, ACTOR.tenant_id)
    claim.assert_not_awaited()


def test_failed_staging_releases_the_claim_before_returning_unprocessable(client, mocker):
    async def submit(payload, user_id, tenant_id, stage, **kwargs):
        return await stage(payload, user_id, tenant_id)

    mocker.patch.object(conversation_ingress, "submit_conversation", side_effect=submit)
    mocker.patch.object(conversation_ingress, "_agentos_client", return_value=SimpleNamespace(find_active_run=None))
    mocker.patch.object(conversation_ingress.prepared_turn, "stage_conversation_turn", return_value=None)
    reject = mocker.patch.object(conversation_ingress.prepared_turn, "reject_unstaged_turn")

    response = post(client, ManagementOperation.PREPARE_CONVERSATION, PAYLOAD)

    assert response.status_code == 422
    reject.assert_awaited_once()
    assert reject.await_args.args[1:] == (ACTOR.user_id, ACTOR.tenant_id)


@pytest.mark.parametrize("exists", [False, True])
def test_confirmation_maps_missing_turn_and_runtime_failure(client, mocker, exists):
    turn = SimpleNamespace(reference=REFERENCE) if exists else None
    mocker.patch.object(conversation_ingress, "run_blocking", return_value=turn)
    mocker.patch.object(conversation_ingress, "_agentos_client", return_value=None)
    confirm = mocker.patch.object(conversation_ingress.prepared_turn, "confirm_conversation_turn",
                                  side_effect=RuntimeServiceUnavailableError("offline"))

    response = post(client, ManagementOperation.CONFIRM_CONVERSATION, REFERENCE)

    assert response.status_code == (503 if exists else 404)
    assert response.json()["detail"]["code"] == (
        "AGENTOS_ADMISSION_UNAVAILABLE" if exists else "AGENTOS_RUN_NOT_FOUND"
    )
    assert confirm.await_count == int(exists)


@pytest.mark.parametrize("kind", ["empty", "settled", "pending", "prepared", "legacy", "fallback"])
def test_resolve_cursorless_resume_keeps_distinct_legacy_and_prepared_plans(client, mocker, kind):
    cursor = AgentResume(**REFERENCE.model_dump())
    current = {
        "empty": NO_ASSISTANT_MESSAGE,
        "settled": "completed",
        "pending": SimpleNamespace(assistant_message_id=None),
        "prepared": SimpleNamespace(assistant_message_id=19, reference=REFERENCE),
    }.get(kind)
    service = sentinel.runtime
    mocker.patch.object(conversation_ingress, "_agentos_client", return_value=service)
    resolve = mocker.patch.object(conversation_ingress.prepared_turn, "resolve_cursorless_resume", return_value=current)
    find = mocker.patch.object(conversation_ingress.prepared_turn, "find_legacy_resume_cursor",
                               return_value=(cursor, 3) if kind == "legacy" else None)

    response = post(client, ManagementOperation.RESOLVE_CURSORLESS_CONVERSATION, AgentLegacyResume(conversation_id=42))

    assert response.status_code == 200
    assert response.json()["kind"] == kind
    if kind in {"prepared", "legacy"}:
        assert response.json()["cursor"]["run_id"] == REFERENCE.run_id
    if kind == "settled":
        assert response.json()["status"] == "completed"
    resolve.assert_awaited_once_with(42, ACTOR.user_id, ACTOR.tenant_id, service)
    assert find.await_count == int(kind in {"legacy", "fallback"})


@pytest.mark.parametrize("exists", [False, True])
def test_reject_closes_only_unconfirmed_turn(client, mocker, exists):
    turn = SimpleNamespace(reference=REFERENCE) if exists else None
    from management.db.conversation import prepared_turn as turn_store

    async def inline(name, fn, *args, lane, owner):
        assert (lane, owner) == ("control-io", "management")
        return fn(*args)

    mocker.patch.object(conversation_ingress, "run_blocking", side_effect=inline)
    lookup = mocker.patch.object(turn_store, "read_prepared_turn", return_value=turn)
    close = mocker.patch.object(turn_store, "close_turn")

    response = post(client, ManagementOperation.REJECT_CONVERSATION, REFERENCE)

    assert response.status_code == 200
    lookup.assert_called_once_with(REFERENCE, ACTOR.user_id, ACTOR.tenant_id)
    if exists:
        close.assert_called_once_with(turn, only_unconfirmed=True)
    else:
        close.assert_not_called()


@pytest.mark.parametrize(("failure", "status", "detail"), [
    (RunModelControlsError("model_unavailable"), 409, {"code": "model_unavailable"}),
    (WorkbenchError("WORKBENCH_DISABLED", status_code=404), 404, {"code": "WORKBENCH_DISABLED"}),
    (None, 422, "Agent resources could not be prepared for AgentOS"),
])
def test_debug_preparation_failure_never_allocates_a_grant(client, mocker, failure, status, detail):
    prepare = mocker.patch.object(conversation_ingress, "prepare_debug_snapshot",
                                  return_value=None, side_effect=failure)
    grant = mocker.patch.object(conversation_ingress, "grant_prepared_debug")
    payload = CompatibilityConversationRun(request={"query": "hello", "agent_id": 7, "is_debug": True})

    response = post(client, ManagementOperation.PREPARE_DEBUG_CONVERSATION, payload)

    assert response.status_code == status
    assert response.json()["detail"] == detail
    prepare.assert_awaited_once()
    grant.assert_not_awaited()


def test_debug_preparation_returns_snapshot_and_scoped_grant(client, mocker):
    snapshot = PreparedEphemeralRun(
        mode="nexent", run_id=REFERENCE.run_id, resource=SNAPSHOT.resource,
        models=SNAPSHOT.models, input=SNAPSHOT.input, language="en", debug=True,
    )
    scope = WorkbenchDebugSkillLookup(run_id=REFERENCE.run_id, agent_id=7, agent_version=2)
    staged = SimpleNamespace(payload=snapshot, workbench=None, knowledge=None)
    prepare = mocker.patch.object(conversation_ingress, "prepare_debug_snapshot", return_value=staged)
    grant = mocker.patch.object(conversation_ingress, "grant_prepared_debug", return_value=scope)
    payload = CompatibilityConversationRun(request={"query": "hello", "agent_id": 7, "is_debug": True},
                                           language="en", timezone="UTC")

    response = post(client, ManagementOperation.PREPARE_DEBUG_CONVERSATION, payload)

    assert response.status_code == 200
    assert response.json()["snapshot"]["run_id"] == REFERENCE.run_id
    assert response.json()["grant"] == scope.model_dump()
    assert response.json()["opening_events"] == []
    assert response.json()["preserve_image_grant"] is False
    assert prepare.await_args.kwargs == {"language": "en", "timezone": "UTC"}
    grant.assert_awaited_once_with(staged, ACTOR.user_id, ACTOR.tenant_id)


@pytest.mark.parametrize("unavailable", [False, True])
def test_release_debug_grant_uses_signed_scope_and_maps_coordination_failure(client, mocker, unavailable):
    call = mocker.patch.object(conversation_ingress, "run_blocking", side_effect=RedisError if unavailable else None)
    scope = WorkbenchDebugSkillLookup(run_id=REFERENCE.run_id, agent_id=7, agent_version=2)

    response = post(client, ManagementOperation.RELEASE_DEBUG_CONVERSATION, scope)

    assert response.status_code == (503 if unavailable else 200)
    call.assert_awaited_once_with(
        "release-workbench-debug-grant", conversation_ingress.release_workbench_debug_grant,
        scope, ACTOR, lane="control-io", owner="management",
    )
