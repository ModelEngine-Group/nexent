# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Response and dispatch boundaries for NL2Agent card actions."""

import json
from unittest.mock import AsyncMock, Mock, call

import pytest
from fastapi import HTTPException

from contracts.agent.requests import NL2AgentRunRequest
from agentos.protocol import PreparedAgentCreatorRun
from infrastructure.agentos_identity import ServicePrincipal
from management.api.agent.creator import routes as creator
from management.services.agent.creator import run as creator_run
from infrastructure.redis.nl2agent_state import ResourceStateError


@pytest.fixture
def confirmation(monkeypatch):
    request = NL2AgentRunRequest(
        query=json.dumps({
            "type": "nl2agent_card_action", "subtype": "prompt_generation",
            "agent_id": 7, "action": "apply",
            "result": {"card_id": "prompt-card", "prompt_revision": "revision-1"},
        }),
        agent_id=7, conversation_id=11, persist_history=False,
    )
    payload = PreparedAgentCreatorRun.model_validate({
        "mode": "nl2agent", "run_id": "a" * 32, "agent_id": 7,
        "input": {"query": "Continue the approved generation."},
        "model": {"model_id": 1, "alias": "fixture", "revision": "v1"},
        "input_budget": 8192, "context_window_tokens": 8192, "bound_resources": "[]",
    })
    monkeypatch.setattr(creator, "get_current_user_info", Mock(return_value=("owner", "tenant", "en")))
    monkeypatch.setattr(creator, "prepare_nl2agent_snapshot", AsyncMock(return_value=payload))
    return request, payload


@pytest.mark.asyncio
@pytest.mark.parametrize("code,retryable", [
    ("prompt_application_in_progress", True),
    ("prompt_revision_conflict", False),
])
async def test_prompt_conflict_before_sse_headers(monkeypatch, confirmation, code, retryable):
    request, payload = confirmation
    action = AsyncMock(side_effect=ResourceStateError(code, retryable=retryable))
    stream = Mock()
    monkeypatch.setattr(creator, "_apply_card_action", action)
    monkeypatch.setattr(creator, "create_nl2agent_stream", stream)

    with pytest.raises(HTTPException) as error:
        await creator.nl2agent_run_api(request, Mock())

    assert error.value.status_code == 409
    assert error.value.detail == {"code": code, "retryable": retryable}
    action.assert_awaited_once_with(payload, ServicePrincipal("owner", "tenant"), request)
    stream.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("continues_generation", [False, True])
async def test_prompt_confirmation_saves_once_and_dispatches_only_for_continuation(
    monkeypatch, confirmation, continues_generation,
):
    request, payload = confirmation
    events = [
        {"type": "nl2a_state", "content": "saved"},
        {"type": "nl2a", "content": "applied"},
    ]
    action = AsyncMock(return_value=(payload if continues_generation else None, events))
    monkeypatch.setattr(creator, "_apply_card_action", action)
    monkeypatch.setattr(creator_run, "_apply_card_action", action)
    forward = AsyncMock()
    monkeypatch.setattr(creator_run, "forward_creator_run", forward)
    monkeypatch.setattr(creator_run, "run_blocking", AsyncMock())

    response = await creator.nl2agent_run_api(request, Mock())

    action.assert_awaited_once_with(payload, ServicePrincipal("owner", "tenant"), request)
    assert response.status_code == 200
    forward.assert_not_awaited()
    stream = response.body_iterator
    try:
        assert [json.loads((await anext(stream))[6:]) for _ in events] == events
        forward.assert_not_awaited()
        if continues_generation:
            async def runtime_frames(*_):
                yield b"event: agentos_execution_complete\ndata: {}"

            forward.return_value = Mock(status_code=200)
            monkeypatch.setattr(creator_run, "_creator_frames", runtime_frames)
        with pytest.raises(StopAsyncIteration):
            await anext(stream)
    finally:
        await stream.aclose()

    assert action.await_count == 1
    if continues_generation:
        forward.assert_awaited_once_with(payload, "owner", "tenant")
    else:
        forward.assert_not_awaited()


@pytest.mark.asyncio
async def test_resource_card_validates_before_sse_and_applies_inside_stream(monkeypatch, confirmation):
    request, payload = confirmation
    request = request.model_copy(update={"query": json.dumps({
        "type": "nl2agent_card_action",
        "subtype": "requirement_resources",
        "agent_id": 7,
        "action": "apply",
        "result": {"card_id": "resource-card", "state_version": 1},
    })})
    actor = ServicePrincipal("owner", "tenant")
    event = {"type": "nl2a", "content": "updated resource card"}
    action = AsyncMock(side_effect=[(payload, []), (None, [event])])
    monkeypatch.setattr(creator, "_apply_card_action", action)
    monkeypatch.setattr(creator_run, "_apply_card_action", action)
    forward = AsyncMock()
    grant = AsyncMock()
    monkeypatch.setattr(creator_run, "forward_creator_run", forward)
    monkeypatch.setattr(creator_run, "run_blocking", grant)

    response = await creator.nl2agent_run_api(request, Mock())

    assert response.status_code == 200
    action.assert_awaited_once_with(payload, actor, request, validate_only=True)
    assert [json.loads(frame[6:]) async for frame in response.body_iterator] == [event]
    assert action.await_args_list == [
        call(payload, actor, request, validate_only=True),
        call(payload, actor, request),
    ]
    grant.assert_not_awaited()
    forward.assert_not_awaited()
