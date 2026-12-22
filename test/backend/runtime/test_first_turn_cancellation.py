# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from contracts.agent import AgentRequest
from contracts.agentos import AgentRunReference, CompatibilityConversationRun
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb import agent_execution, conversation_admission_state
from infrastructure.rdb import first_conversation_submission as submissions

RUN_ID = "a" * 32
ACTOR = ServicePrincipal("user", "tenant")


@pytest.fixture
def store(monkeypatch):
    session = Mock()
    message = Mock()
    row = SimpleNamespace(
        run_id=RUN_ID, conversation_id=42, status="dispatching",
        prepared_message_index=1, prepared_assistant_id=None, prepared_automation_context={"enabled": True},
        prepared_user_turn={"first_submission": True, "source_user_message_id": 12},
    )
    session.scalar.side_effect = [row, RUN_ID]
    monkeypatch.setattr(submissions, "get_db_session", lambda: nullcontext(session))
    monkeypatch.setattr(submissions, "tenant_membership_matches", lambda *_: True)
    monkeypatch.setattr(submissions, "insert_conversation_message", message)
    return row, session, message


def test_queued_stop_and_replay_keep_the_initial_model_without_confirming_all_config(store, monkeypatch):
    row, session, message = store
    row.status = submissions.FIRST_QUEUED
    row.prepared_message_index = None
    row.request_sha256 = "digest"
    session.scalar.side_effect = [RUN_ID, row, 42, row, None, row]
    create = Mock()
    monkeypatch.setattr(submissions, "_create_staged_conversation", create)
    monkeypatch.setattr(submissions, "conversation_request_fingerprint", lambda _: "digest")
    request = AgentRequest(query="hello", agent_id=7, model_id=2, model_parameter_preferences={"2": {"top_p": 0.8}})
    payload = CompatibilityConversationRun(request=request.model_dump(mode="json"), idempotency_key="first-" + RUN_ID)
    message.return_value = 12
    receipt, _ = submissions.enqueue_first_turn(payload, request, ACTOR, 7, "Chat", 2, request.model_parameter_preferences)
    assert receipt["status"] == "queued"
    assert create.call_args.kwargs["selected_model_id"] == 2
    assert create.call_args.kwargs["model_parameter_preferences"] == {"2": {"top_p": 0.8}}
    assert create.call_args.kwargs["db_session"] is session
    assert submissions.stop_queued_turn(ACTOR, RUN_ID) == RUN_ID
    replay, question = submissions.enqueue_first_turn(payload, request, ACTOR, 7, "Chat")
    assert replay["status"] == "stopped" and "configuration_saved" not in replay
    assert question is None
    create.assert_called_once()
    assert message.call_count == 2


@pytest.mark.parametrize("status", ["first_queued", "first_preparing", "dispatching"])
@pytest.mark.parametrize("target", [RUN_ID, 42])
def test_cancel_first_submission_preserves_receipt_and_closes_turn(store, status, target):
    row, session, message = store
    row.status = status
    if status != "dispatching":
        row.prepared_user_turn = {"first_user_message_id": 12, "first_payload": {}}
        row.prepared_message_index = None

    assert submissions.stop_queued_turn(ACTOR, target) == RUN_ID

    selection = session.scalar.call_args_list[0].args[0].compile().params
    target_column = "conversation_id" if isinstance(target, int) else "run_id"
    assert any(key.startswith(target_column) and value == target for key, value in selection.items())
    assert ACTOR.user_id in selection.values() and ACTOR.tenant_id in selection.values()
    assert row.status == "stopped"
    assert row.prepared_message_index is None
    assert row.prepared_automation_context is None
    receipt = submissions._receipt(row)
    assert receipt["user_message_id"] == 12
    assert "first_payload" not in row.prepared_user_turn
    if status == "dispatching":
        assert receipt["configuration_saved"] is True
    else:
        assert "configuration_saved" not in receipt
    message.assert_called_once_with(session, {
        "conversation_id": 42, "message_idx": 1, "role": "assistant", "content": "",
    }, "user", status="stopped")
    if status == "dispatching":
        statement = session.scalar.call_args.args[0]
        assert statement.table.name == agent_execution.AgentExecution.__tablename__
        assert statement.compile().params.items() >= {
            "run_id": RUN_ID, "status": "stopped", "cancellation_requested": True,
            "conversation_id": 42, "tenant_id": "tenant", "created_by": "user",
        }.items()
    else:
        session.scalar.assert_called_once()


def test_existing_execution_falls_through_to_normal_stop(store):
    row, session, message = store
    session.scalar.side_effect = [row, None]
    assert not submissions.stop_queued_turn(ACTOR, RUN_ID)
    assert row.status == "dispatching"
    assert row.prepared_message_index == 1
    message.assert_not_called()


def test_unrelated_staged_turn_is_not_cancelled_as_first_submission(store):
    row, session, message = store
    row.prepared_user_turn = {"query": "follow up"}
    assert not submissions.stop_queued_turn(ACTOR, RUN_ID)
    assert row.status == "dispatching"
    session.scalar.assert_called_once()
    message.assert_not_called()


def test_missing_tenant_access_cannot_stop_a_first_turn(store, monkeypatch):
    _, session, message = store
    monkeypatch.setattr(submissions, "tenant_membership_matches", lambda *_: False)
    assert not submissions.stop_queued_turn(ACTOR, RUN_ID)
    session.scalar.assert_not_called()
    message.assert_not_called()


@pytest.mark.parametrize("error_code", [None, "model_capacity_not_configured"])
def test_failed_dispatch_reports_persisted_preferences_even_without_error_code(store, error_code, monkeypatch):
    row, session, message = store
    monkeypatch.setattr(conversation_admission_state, "insert_conversation_message", message)
    reference = AgentRunReference(conversation_id=42, run_id=RUN_ID)
    conversation_admission_state.close_prepared_turn(
        session, object(), reference, ACTOR.user_id, ACTOR.tenant_id, error_code=error_code,
    )
    receipt = submissions._receipt(row)
    assert receipt["status"] == "failed"
    assert receipt["configuration_saved"] is True
    assert receipt["user_message_id"] == 12
    assert receipt["error_code"] == error_code
    assert row.prepared_message_index is None
    assert message.call_args.kwargs["status"] == "failed"


def test_preparation_failure_does_not_confirm_preferences(store):
    row, _, _ = store
    row.status = "first_preparing"
    row.prepared_user_turn = {"first_lease": "lease", "first_user_message_id": 12}
    job = SimpleNamespace(
        actor=ACTOR, reference=AgentRunReference(conversation_id=42, run_id=RUN_ID),
        payload=SimpleNamespace(idempotency_key="first-" + RUN_ID), source=SimpleNamespace(message_id=12),
        lease="lease",
    )
    submissions.fail_queued_turn(job, "model_unavailable")
    receipt = submissions._receipt(row)
    assert receipt["status"] == "failed"
    assert "configuration_saved" not in receipt
