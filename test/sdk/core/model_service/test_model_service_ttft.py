# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Service event semantics must not treat tool identities or empty text as tokens."""

from contextlib import nullcontext
from unittest.mock import Mock

import pytest
from nexent.core.model_service.http_contracts import ModelTransportError
from nexent.core.model_service.sse import SSEEvent
from nexent.monitor import model_fact
from test_model_attempt_capture import DispatchingSender
from test_model_attempt_capture import capture as capture  # noqa: PLC0414 - Shared pytest fixture.
from test_model_service import Sender, frame
from test_model_service import setup as setup  # noqa: PLC0414 - Shared pytest fixture.


@pytest.mark.asyncio
@pytest.mark.parametrize('asynchronous', [False, True])
@pytest.mark.parametrize('delta,basis', [
    ({'content': 'answer'}, 'content'),
    ({'reasoning_content': 'thought'}, 'reasoning'),
    ({'reasoning': 'thought'}, 'reasoning'),
    ({'reasoning_details': [{'type': 'reasoning.text', 'text': 'thought'}]}, 'reasoning'),
    ({'reasoning_details': [{'type': 'reasoning.summary', 'summary': 'summary'}]}, 'reasoning'),
    ({'tool_calls': [{'index': 0, 'function': {'arguments': '{}'}}]}, 'tool_delta'),
])
async def test_service_first_nonempty_delta(setup, asynchronous, delta, basis):
    profile, request, _limiter, factory = setup
    manager = Mock()
    manager.trace_llm_request = lambda *a, **kw: nullcontext('span')
    sender = Sender([[
        frame({'role': 'assistant'}), frame({'content': ''}),
        frame({'reasoning': '', 'reasoning_details': [{'type': 'reasoning.encrypted', 'data': 'opaque'}]}),
        frame({'tool_calls': [{'index': 0, 'id': 'call', 'function': {'name': 'f', 'arguments': ''}}]}),
        frame(delta), frame({'content': 'final'}), frame(finish='tool_calls'), SSEEvent('[DONE]'),
    ]])
    service = factory(sender, monitoring=manager)
    request = request.model_copy(update={'stream': True})
    if asynchronous:
        async with service.astream(request, profile) as stream:
            events = [event async for event in stream]
    else:
        with service.stream(request, profile) as stream:
            events = list(stream)
    assert events[-1].type == 'message_completed'
    assert events[-1].message.content_parts[-1]['text'].endswith('final')
    manager.create_token_tracker.return_value.record_first_token.assert_called_once_with(basis=basis)
    assert len(sender.calls) == 1 and sender.closed == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("failed", [False, True])
async def test_reasoning_timing_precedes_delayed_answer_or_error(setup, capture, monkeypatch, asynchronous, failed):
    profile, request, _, factory = setup
    manager, local, _ = capture
    manager.trace_llm_request = lambda *a, **kw: manager.tracer.start_as_current_span("logical")
    manager.add_span_event = Mock()
    manager.set_span_attributes = Mock()
    manager.set_openinference_output = Mock()
    now, facts = [10.0], []
    monkeypatch.setattr(model_fact, "monotonic", lambda: now[0])
    monkeypatch.setattr(model_fact, "get_fact_sink", lambda: facts.append)

    def responses():
        yield frame({"reasoning_details": [{"type": "reasoning.text", "text": "", "signature": "metadata"}]})
        now[0] += 0.125
        yield frame({"reasoning_details": [{"type": "reasoning.text", "text": "thought"}]})
        now[0] += 100
        yield frame({"reasoning": "more"})
        if failed:
            yield ModelTransportError("HTTP_TLS_ERROR")
        else:
            yield frame({"content": "answer"})
            yield frame(finish="stop")
            yield SSEEvent("[DONE]")

    sender = DispatchingSender([responses()])
    service = factory(sender, monitoring=manager)
    request = request.model_copy(update={"stream": True})
    if asynchronous:
        async with service.astream(request, profile) as stream:
            events = [event async for event in stream]
    else:
        with service.stream(request, profile) as stream:
            events = list(stream)
    assert [event.type for event in events] == (["error"] if failed else ["text_delta", "message_completed"])
    if not failed:
        assert events[-1].message.content_parts == [{"type": "text", "text": "answer"}]
        assert events[-1].message.reasoning_parts == []
    assert sender.closed == len(sender.calls) == 1
    attempt, = [s for s in local.get_finished_spans() if s.name == "model.attempt"]
    assert attempt.attributes["llm.ttft_basis"] == "reasoning"
    assert attempt.attributes["llm.ttft_ms"] == facts[-1]["ttft_ms"] == 125
    assert attempt.attributes["nexent.duration_ms"] == 100125
    first, = [event for event in attempt.events if event.name == "first_token_received"]
    assert first.attributes["llm.time_to_first_token"] == 0.125
    assert "thought" not in str(first.attributes)
    assert [call.args[:2] for call in manager.record_llm_metrics.call_args_list if call.args[0] == "ttft"] == [
        ("ttft", 0.125)
    ]


@pytest.mark.parametrize("first_output", [False, True])
def test_remote_retry_times_each_dispatch_without_replaying_visible_output(setup, capture, monkeypatch, first_output):
    profile, request, _, factory = setup
    manager, _, remote = capture
    manager._config.provider = "otlp"
    manager.trace_llm_request = lambda *a, **kw: manager.tracer.start_as_current_span("logical")
    manager.add_span_event = Mock()
    manager.set_span_attributes = Mock()
    manager.set_openinference_output = Mock()
    now = [0.0]
    monkeypatch.setattr("nexent.monitor.monitoring.time.perf_counter", lambda: now[0])

    def failed_attempt():
        if first_output:
            now[0] += 0.125
            yield frame({"reasoning": "provider-only"})
        now[0] += 100
        yield ModelTransportError("HTTP_NETWORK_ERROR")

    def success():
        now[0] += 0.25
        yield frame({"content": "answer"})
        yield frame(finish="stop")
        yield SSEEvent("[DONE]")

    sender = DispatchingSender([failed_attempt(), success()])
    service = factory(sender, monitoring=manager)
    with service.stream(request.model_copy(update={"stream": True}), profile) as stream:
        events = list(stream)
    assert [event.type for event in events] == ["text_delta", "message_completed"]
    assert len(sender.calls) == sender.closed == 2
    span, = remote.get_finished_spans()
    assert span.attributes["llm.ttft_ms"] == 250
    assert span.attributes["llm.ttft_basis"] == "content"
    samples = [call.args[1] for call in manager.record_llm_metrics.call_args_list if call.args[0] == "ttft"]
    assert samples == ([0.125, 0.25] if first_output else [0.25])


def test_broken_ttft_observer_does_not_interrupt_model_output(setup):
    profile, request, _, factory = setup
    manager = Mock()
    manager.trace_llm_request = lambda *a, **kw: nullcontext("span")
    manager.create_token_tracker.return_value.record_first_token.side_effect = ValueError("metrics unavailable")
    sender = Sender([[
        frame({"reasoning": "thought"}), frame({"content": "answer"}), frame(finish="stop"), SSEEvent("[DONE]"),
    ]])
    with factory(sender, monitoring=manager).stream(request.model_copy(update={"stream": True}), profile) as stream:
        events = list(stream)
    assert [event.type for event in events] == ["text_delta", "message_completed"]
    assert events[0].delta == "answer"
    assert len(sender.calls) == sender.closed == 1
    manager.create_token_tracker.return_value.record_first_token.assert_called_once_with(basis="reasoning")
