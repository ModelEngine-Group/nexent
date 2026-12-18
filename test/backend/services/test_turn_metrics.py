# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import StreamingResponse

from agentos.protocol import AgentRunReference
from contracts.conversation.messages import MessageSource
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.conversation_turn_metrics import confirm_turn_metrics
from management.services.agent.prepared import turn as prepared_turn
from runtime.agentos.conversation import projection as conversation_projection

REFERENCE = AgentRunReference(conversation_id=42, run_id="a" * 32)
ACTOR = ServicePrincipal("owner", "tenant")
METRICS = {"run_id": REFERENCE.run_id}
PUBLISHED = {"assistant_message_id": 61, "turn_metrics": METRICS}


@pytest.fixture
def admitted_turn():
    return SimpleNamespace(
        reference=REFERENCE, user_id=ACTOR.user_id, tenant_id=ACTOR.tenant_id,
        assistant_message_id=61, message_index=2, message_source=MessageSource.CHAT,
    )


@pytest.fixture
def inline_storage(mocker):
    async def run(_task, function, *args, **kwargs):
        return function(*args, **kwargs)

    mocker.patch.object(prepared_turn, "_io", side_effect=run)
    mocker.patch.object(conversation_projection, "_io", side_effect=run)


@pytest.fixture
def payload():
    return {
        "schema_version": 1, "run_id": "run", "usage": {"coverage": {}},
        "context": {"used_tokens": 1000, "window_tokens": 4096, "count_source": "estimated",
                    "checkpoint_used_tokens": 200, "checkpoint_before_tokens": 1000},
        "compaction": {"applied_count": 0},
    }


@pytest.mark.parametrize("saved,used,count", [(True, 200, 1), (False, 1000, 0)])
def test_finalization_uses_only_committed_checkpoint(payload, saved, used, count):
    result = confirm_turn_metrics(payload, "run", 1_000_000, 4_001_000_000, checkpoint_applied=saved)
    assert result["server_e2e_ms"] == 4000
    assert result["context"]["used_tokens"] == used
    assert "checkpoint_used_tokens" not in result["context"]
    assert result["compaction"]["applied_count"] == count
    assert (result["compaction"]["latest"] is not None) is saved


def test_unknown_or_invalid_start_and_cross_run_payload(payload):
    assert confirm_turn_metrics(payload, "run", None, 1, checkpoint_applied=False)["server_e2e_ms"] is None
    with pytest.raises(ValueError, match="do not match"):
        confirm_turn_metrics(payload, "different", 1, 2, checkpoint_applied=False)


def test_checkpoint_updates_context_even_when_a_reduction_cannot_be_calculated(payload):
    payload["context"]["checkpoint_before_tokens"] = None
    result = confirm_turn_metrics(payload, "run", 1, 2, checkpoint_applied=True)
    assert result["context"]["used_tokens"] == 200
    assert result["compaction"] == {"applied_count": 1, "latest": None}


@pytest.mark.parametrize("scenario", ["saved", "pending", "recovery-error", "concurrent-save", "no-metrics",
                                      "foreign", "not-admitted"])
async def test_management_resume_reuses_or_recovers_terminal_metrics(scenario, admitted_turn, inline_storage, mocker):
    if scenario == "foreign":
        admitted_turn.reference = REFERENCE.model_copy(update={"run_id": "b" * 32})
    if scenario == "not-admitted":
        admitted_turn.assistant_message_id = None
    stored = [PUBLISHED] if scenario == "saved" else [None, PUBLISHED if scenario == "concurrent-save" else None]
    read = mocker.patch.object(prepared_turn, "read_turn_metrics", side_effect=stored)
    find = mocker.patch.object(prepared_turn, "find_pending_turn", return_value=admitted_turn)
    finish = mocker.patch.object(prepared_turn, "finish_conversation_projection",
                                return_value=METRICS if scenario == "pending" else None)
    if scenario == "recovery-error":
        finish.side_effect = SQLAlchemyError("write unavailable")
    client = object()

    result = await prepared_turn.terminal_metrics_for_resume(REFERENCE, ACTOR.user_id, ACTOR.tenant_id, client)

    if scenario in {"saved", "pending", "concurrent-save"}:
        assert result == PUBLISHED
    else:
        assert result is (scenario != "recovery-error")
    if scenario == "saved":
        find.assert_not_awaited()
    else:
        find.assert_awaited_once_with(42, ACTOR.user_id, ACTOR.tenant_id)
    if scenario in {"pending", "recovery-error", "concurrent-save", "no-metrics"}:
        finish.assert_awaited_once_with(admitted_turn, client)
    else:
        finish.assert_not_awaited()
    assert read.call_count == (2 if scenario in {"concurrent-save", "no-metrics", "foreign", "not-admitted"} else 1)


@pytest.mark.parametrize("scenario", ["publish", "saved", "old-run", "not-admitted", "write-error", "no-metrics"])
async def test_runtime_projection_preserves_terminal_result_and_scope(scenario, admitted_turn, inline_storage, mocker):
    if scenario in {"saved", "old-run"}:
        admitted_turn = None
    if scenario == "not-admitted":
        admitted_turn.assistant_message_id = None
    lookup = mocker.patch.object(conversation_projection.store, "read_prepared_turn", return_value=admitted_turn)
    read = mocker.patch.object(conversation_projection, "read_turn_metrics",
                              return_value=PUBLISHED if scenario == "saved" else None)
    finish = mocker.patch.object(conversation_projection, "finish_projection",
                                return_value=METRICS if scenario == "publish" else None)
    if scenario == "write-error":
        finish.side_effect = SQLAlchemyError("write unavailable")

    result = await conversation_projection.project_conversation(REFERENCE, ACTOR)

    lookup.assert_called_once_with(REFERENCE, ACTOR.user_id, ACTOR.tenant_id)
    expected = PUBLISHED if scenario in {"publish", "saved"} else scenario in {"old-run", "no-metrics"}
    assert result == expected
    if admitted_turn is None:
        read.assert_called_once_with(REFERENCE, ACTOR.user_id, ACTOR.tenant_id)
    else:
        read.assert_not_called()
    if scenario in {"publish", "no-metrics", "write-error"}:
        finish.assert_awaited_once_with(admitted_turn, ACTOR)
    else:
        finish.assert_not_awaited()


async def test_management_stream_only_publishes_confirmed_metrics(admitted_turn, mocker):
    async def frames():
        pending = json.dumps({"type": "turn_metrics_pending", "content": METRICS})
        yield f"id: {REFERENCE.run_id}:1\nevent: agentos_observer\ndata: {pending}\n\n".encode()
        yield f'id: {REFERENCE.run_id}:2\nevent: agentos_terminal\ndata: {{"status":"completed"}}\n\n'.encode()

    client = SimpleNamespace(resume=AsyncMock(return_value=StreamingResponse(frames())))
    finish = mocker.patch.object(prepared_turn, "finish_conversation_projection", return_value=METRICS)
    response = await prepared_turn._stream_turn(admitted_turn, client)
    wire = b"".join([chunk async for chunk in response.body_iterator])
    assert b"turn_metrics_pending" not in wire
    events = [json.loads(line[6:]) for line in wire.splitlines() if line.startswith(b"data: ")]
    assert [event["content"] for event in events if event.get("type") == "turn_metrics"] == [PUBLISHED]
    finish.assert_awaited_once_with(admitted_turn, client)


async def test_management_keeps_turn_recoverable_when_metrics_write_fails(admitted_turn, inline_storage, mocker):
    mocker.patch.object(prepared_turn, "get_prepared_projection_receipt", return_value=(61, "completed"))
    acknowledge = mocker.patch.object(prepared_turn, "acknowledge_projection")
    finalize = mocker.patch.object(prepared_turn, "finalize_turn_metrics", side_effect=SQLAlchemyError("write unavailable"))
    close = mocker.patch.object(prepared_turn.store, "close_turn")
    client = object()

    assert await prepared_turn.finish_conversation_projection(admitted_turn, client) is None
    acknowledge.assert_awaited_once_with(client, REFERENCE, ACTOR.user_id, ACTOR.tenant_id)
    finalize.assert_called_once_with(admitted_turn)
    close.assert_not_called()
