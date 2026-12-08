# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from contracts.agent import AgentRequest
from contracts.agentos import CompatibilityConversationRun
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.agent_admission import AdmissionRequestConflict
from runtime.agentos import first_conversation

ACTOR = ServicePrincipal("owner", "tenant")
KEY = "first-" + "4" * 32
RUN_ID = "a" * 32


@pytest.fixture
def store(monkeypatch):
    receipt = {"conversation_id": 7, "run_id": RUN_ID, "status": "queued", "user_message_id": 42}
    enqueue = Mock(return_value=(receipt, "hello"))
    prepare = AsyncMock()
    monkeypatch.setattr(first_conversation, "_first_agent_id", Mock(return_value=9))
    monkeypatch.setattr(first_conversation, "enqueue_first_turn", enqueue)
    monkeypatch.setattr(first_conversation, "_stage_claimed", prepare)
    monkeypatch.setattr(first_conversation, "generate_first_title", AsyncMock())

    async def io(_task, fn, *args):
        return fn(*args)

    monkeypatch.setattr(first_conversation, "_io", io)
    return enqueue, prepare, receipt


@pytest.mark.asyncio
async def test_first_message_acknowledges_durable_conversation_and_names_it_after_disconnect(store):
    enqueue, prepare, _ = store
    allow_completion = asyncio.Event()
    title_completed = asyncio.Event()

    async def generate(*args):
        await allow_completion.wait()
        title_completed.set()

    generate_title = first_conversation.generate_first_title
    generate_title.side_effect = generate
    request = AgentRequest(query="hello", agent_id=9)
    payload = CompatibilityConversationRun(request=request.model_dump(mode="json"), idempotency_key=KEY)

    response = await first_conversation.open_first_conversation(payload, request, ACTOR)

    assert response.headers["conversation_id"] == "7"
    assert response.headers["X-User-Message-Id"] == "42"
    assert response.headers["run_id"] == RUN_ID
    assert response.headers["X-Conversation-Title-Managed"] == "true"
    first_event = await anext(response.body_iterator)
    assert json.loads(first_event.removeprefix("data: ")) == {
        "type": "conversation_created", "content": {"conversation_id": 7, "title_managed": True},
    }
    enqueue.assert_called_once()
    prepare.assert_not_awaited()
    assert not title_completed.is_set()
    await response.body_iterator.aclose()
    allow_completion.set()
    await asyncio.wait_for(title_completed.wait(), timeout=1)
    generate_title.assert_awaited_once_with(7, "hello", payload.language, ACTOR)


@pytest.mark.asyncio
@pytest.mark.parametrize("question", [None, "", "  "])
async def test_replay_or_blank_message_does_not_schedule_a_title(store, question):
    enqueue, _, receipt = store
    enqueue.return_value = (receipt, question)
    request = AgentRequest(query="hello", agent_id=9)
    payload = CompatibilityConversationRun(request=request.model_dump(mode="json"), idempotency_key=KEY)

    response = await first_conversation.open_first_conversation(payload, request, ACTOR)

    assert response.headers["conversation_id"] == "7"
    first_conversation.generate_first_title.assert_not_called()
    await response.body_iterator.aclose()


@pytest.mark.asyncio
async def test_first_message_rejects_key_reuse_with_different_body(store):
    enqueue, prepare, _ = store
    enqueue.side_effect = AdmissionRequestConflict
    request = AgentRequest(query="different", agent_id=9)
    payload = CompatibilityConversationRun(request=request.model_dump(mode="json"), idempotency_key=KEY)

    with pytest.raises(HTTPException) as failure:
        await first_conversation.open_first_conversation(payload, request, ACTOR)

    assert failure.value.status_code == 409
    assert failure.value.detail["code"] == "AGENTOS_IDEMPOTENCY_CONFLICT"
    prepare.assert_not_awaited()
    first_conversation.generate_first_title.assert_not_called()


@pytest.mark.asyncio
async def test_first_stream_keeps_the_receipt_when_preparation_fails(store, monkeypatch):
    receipt = {"conversation_id": 7, "run_id": RUN_ID, "status": "failed"}
    resumed = AsyncMock()
    monkeypatch.setattr(first_conversation, "resume_run", resumed)

    frames = [frame async for frame in first_conversation._first_events(receipt, ACTOR, KEY)]

    assert "conversation_created" in frames[0]
    assert json.loads(frames[1].removeprefix("data: "))["type"] == "error"
    resumed.assert_not_awaited()
