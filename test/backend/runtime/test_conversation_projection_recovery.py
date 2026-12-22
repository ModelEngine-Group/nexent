# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Recovery honors journal ownership and does not duplicate an assistant reply."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentos.identity import ServicePrincipal
from agentos.protocol import AgentRunReference
from runtime.agentos.conversation import projection as api


ACTOR = ServicePrincipal("user", "tenant")
REF = AgentRunReference(conversation_id=1, run_id="a" * 32)
pytestmark = pytest.mark.asyncio


@pytest.fixture
def pending(mocker):
    mocker.patch.object(api, "_io")
    mocker.patch.object(api, "acknowledge_projection")
    mocker.patch.object(api, "inspect_run")
    mocker.patch.object(api, "stop_run")
    mocker.patch.object(api, "confirm_conversation")
    return SimpleNamespace(reference=REF, user_id="user", tenant_id="tenant", assistant_message_id=3,
                           message_index=2, message_source="agent", memory_agent_id=4,
                           staged_at=datetime.now(timezone.utc))


async def test_unconfirmed_and_completed_turns(pending):
    pending.assistant_message_id = None
    api._io.side_effect = [pending, None, {"saved": True}, None, None, ValueError("unavailable")]
    assert await api.project_conversation(REF, ACTOR) is False
    assert await api.project_conversation(REF, ACTOR) == {"saved": True}
    assert await api.project_conversation(REF, ACTOR) is True
    assert await api.project_conversation(REF, ACTOR) is False
    api.acknowledge_projection.assert_not_called()


async def test_receipt_must_match_reserved_id(pending):
    api._io.side_effect = [pending, (99,)]
    assert await api.project_conversation(REF, ACTOR) is False
    api.acknowledge_projection.assert_not_called()


@pytest.mark.parametrize("receipt", [None, (3,)])
async def test_terminal_projection_is_idempotent_even_if_ack_times_out(pending, mocker, receipt):
    output = SimpleNamespace(answer="reply", status="completed", skill_files=[], checkpoints=[],
                             projection=SimpleNamespace(units=[], search_records=[], image_urls=[], automation_proposals=[]))
    read = mocker.patch.object(api, "read_assistant_projection", return_value=output)
    api.acknowledge_projection.side_effect = TimeoutError()
    api._io.side_effect = [pending, receipt] + ([None] if receipt is None else []) + [{"tokens": 4}, None]
    result = await api.project_conversation(REF, ACTOR)
    assert result == {"assistant_message_id": 3, "turn_metrics": {"tokens": 4}}
    assert read.await_count == int(receipt is None)
    assert api._io.await_args.args[1] == api.store.close_turn
    if receipt is None:
        write = api._io.await_args_list[2].kwargs
        assert (write["assistant_message_id"], write["message_content"], write["tenant_id"]) == (3, "reply", "tenant")


async def test_missing_staged_run_has_grace_period(pending):
    api.inspect_run.side_effect = HTTPException(404)
    await api.reconcile_turn(pending)
    api.stop_run.assert_not_called()
    pending.staged_at -= timedelta(days=1)
    api.stop_run.side_effect = HTTPException(404)
    await api.reconcile_turn(pending)
    assert api.stop_run.await_args.args[0].prevent_start
    assert api._io.await_args.kwargs["failure_status"] == "failed"


@pytest.mark.parametrize("status", ["starting", "running", "stopped", "completed"])
async def test_expired_event_log_only_closes_terminal_turns(pending, mocker, status):
    api.inspect_run.return_value = SimpleNamespace(**REF.model_dump(), status=status)
    finish = mocker.patch.object(api, "finish_projection", side_effect=HTTPException(410))
    await api.reconcile_turn(pending)
    if status in ("starting", "running"):
        finish.assert_not_called()
        api._io.assert_not_called()
    else:
        assert api._io.await_args.kwargs["failure_status"] == ("stopped" if status == "stopped" else "failed")


async def test_unstarted_cancel_and_foreign_reference(pending):
    pending.assistant_message_id = None
    state = SimpleNamespace(**REF.model_dump(), status="stopped", latest_event_id=None,
                            cancellation_requested=True, resource_versions=None)
    api.inspect_run.return_value = state
    await api.reconcile_turn(pending)
    assert api._io.await_args.args[1] == api.store.close_turn
    state.conversation_id = 8
    with pytest.raises(api.RuntimeServiceUnavailableError):
        await api.reconcile_turn(pending)
    api.confirm_conversation.assert_not_called()


@pytest.mark.parametrize("status", [404, 409, 503])
async def test_recovery_confirmation_only_defers_known_conflicts(pending, status):
    pending.assistant_message_id = None
    api.inspect_run.return_value = SimpleNamespace(**REF.model_dump(), status="running")
    api.confirm_conversation.side_effect = HTTPException(status)
    if status == 503:
        with pytest.raises(HTTPException) as caught:
            await api.reconcile_turn(pending)
        assert caught.value.status_code == 503
    else:
        await api.reconcile_turn(pending)
    api._io.assert_not_called()
