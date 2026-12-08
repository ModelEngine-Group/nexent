# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""A bounded text continuation must preserve the accepted prefix and action boundaries."""

import json
from contextlib import asynccontextmanager

import pytest
from test_jiuwen_model_service import saved_profile as saved_profile
from test_run_local_completion import setup_core

from nexent.core.agents.context.continuation import merge_continuation
from nexent.core.model_service.contracts import AssistantMessage
from nexent.core.model_service.http_contracts import ModelTransportError, RawHttpResponse
from nexent.core.model_service.service import ModelServiceError
from nexent.core.model_service.sse import SSEEvent


PREFIX = "Accepted first paragraph. "
TAIL = "New paragraph after the interruption."


def raw_response(content, finish, explicit=False):
    choice = {"index": 0, "finish_reason": finish,
              "message": {"role": "assistant", "content": content}}
    if explicit:
        choice["finish_details"] = {"code": "context_length_exceeded"}
    return RawHttpResponse(200, {}, json.dumps({"choices": [choice]}).encode())


def stream_response(content, finish, explicit=False):
    choice = {"index": 0, "delta": {"content": content}, "finish_reason": finish}
    if explicit:
        choice["finish_details"] = {"code": "context_length_exceeded"}
    return [SSEEvent(json.dumps({"choices": [choice]})), SSEEvent("[DONE]")]


@pytest.mark.asyncio
@pytest.mark.parametrize("core", ["jiuwen", "smolagents"])
@pytest.mark.parametrize("scenario", ["recovered", "spent", "rejected", "length", "duplicate"])
async def test_continuation_preserves_accepted_text_and_never_replays_tools(saved_profile, core, scenario, monkeypatch):
    sender, runtime, model, state = setup_core(core, saved_profile, (1, 1))
    original = sender.invoke
    attempts = []

    def invoke(request, **kwargs):
        body = json.loads(request.body_bytes)
        if "Conversation content to summarize:" in json.dumps(body):
            return original(request, **kwargs)
        attempts.append(body)
        if len(attempts) == 1 and scenario in {"recovered", "spent"}:
            raise ModelTransportError("HTTP_STATUS_ERROR", response=RawHttpResponse(
                400, {}, b'{"error":{"code":"context_length_exceeded"}}',
            ))
        if "Continue from the exact point" not in json.dumps(body):
            respond = stream_response if body.get("stream") else raw_response
            return respond(PREFIX, "length", scenario == "spent")
        if scenario == "rejected":
            raise ModelTransportError("HTTP_STATUS_ERROR", response=RawHttpResponse(
                403, {}, b'{"error":{"code":"permission_denied"}}',
            ))
        return raw_response(PREFIX if scenario == "duplicate" else TAIL, "length" if scenario == "length" else "stop")

    monkeypatch.setattr(sender, "invoke", invoke)
    if core == "jiuwen":
        model.context_recovery = runtime
        messages = [{"role": "user", "content": state.query}]
        if scenario == "recovered":
            assert (await model.invoke(messages)).content == PREFIX + TAIL
        else:
            with pytest.raises(ModelServiceError, match="MODEL_RESPONSE_INCOMPLETE"):
                await model.invoke(messages)
    else:
        prepared = runtime.prepare_step(model=model, memory=state, current_run_start_idx=0)
        expected = PREFIX + TAIL if scenario == "recovered" else PREFIX
        assert model(prepared.messages).content == expected

    assert sender.summary_count == int(scenario in {"recovered", "spent"})
    continuations = [body for body in attempts if "Continue from the exact point" in json.dumps(body)]
    assert len(continuations) == int(scenario != "spent")
    if continuations:
        assert "tools" not in continuations[0]


@pytest.mark.asyncio
async def test_jiuwen_continuation_emits_suffix_before_stream_completion(saved_profile, monkeypatch):
    sender, runtime, model, state = setup_core("jiuwen", saved_profile, (1, 1))
    model.context_recovery = runtime
    events = []
    model.on_event = events.append

    @asynccontextmanager
    async def astream(_request, **_kwargs):
        async def frames():
            for frame in stream_response(PREFIX, "length"):
                yield frame
        yield frames()

    monkeypatch.setattr(sender, "astream", astream, raising=False)
    monkeypatch.setattr(sender, "invoke", lambda *_args, **_kwargs: raw_response(TAIL, "stop"))
    chunks = [chunk async for chunk in model.stream([{"role": "user", "content": state.query}])]
    assert "".join(chunk.content for chunk in chunks) == PREFIX + TAIL
    assert [event.delta for event in events if event.type == "text_delta"] == [PREFIX, TAIL]
    assert events[-1].type == "message_completed"
    assert runtime._active_recovery is None


@pytest.mark.parametrize(("prefix", "continuation"), [
    (PREFIX, AssistantMessage(finish_reason="stop", refusal="Cannot continue")),
    (PREFIX, AssistantMessage(finish_reason="stop", content_parts=[{"type": "audio"}])),
    (PREFIX, AssistantMessage(finish_reason="stop", content_parts=[{"type": "text", "text": 42}])),
    (PREFIX, AssistantMessage(finish_reason="stop", content_parts=[{"type": "text", "text": "<code>run</code>"}])),
])
def test_plain_continuation_rejects_nonprose(prefix, continuation):
    original = AssistantMessage(finish_reason="length", content_parts=[{"type": "text", "text": prefix}])
    assert merge_continuation(original, prefix, continuation) is None
