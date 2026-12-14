# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Remote sub-agent previews are scoped and completed only after a successful stream."""

import json

import httpx
import pytest

from nexent.core.agents.resources.a2a import A2AAgentInfo, ExternalA2AAgentWrapper
from nexent.core.agents.resources.subagents import SubAgentToolWrapper
from nexent.core.utils.observer import MessageObserver


def observer_events(observer, kind):
    return [event for event in map(json.loads, observer.message_query) if event["type"] == kind]


def artifact(text, *, append=False):
    return {"artifactUpdate": {
        "taskId": "task", "contextId": "ctx", "append": append,
        "artifact": {"artifactId": "answer", "parts": [{"text": text}]},
    }}


@pytest.mark.parametrize("protocol", ["HTTP+JSON", "JSONRPC"])
@pytest.mark.parametrize("terminal", ["COMPLETED", "FAILED", None])
def test_smolagents_publishes_a2a_chunks_before_tool_completion(mocker, protocol, terminal):
    observer = MessageObserver()
    metadata = {"query_trace": True}
    endpoint = "/agent/v1" if protocol == "JSONRPC" else "/agent/message:send"
    info = A2AAgentInfo("remote", "weather", f"https://mock.example{endpoint}", protocol_type=protocol,
                        raw_card={"capabilities": {"streaming": True}})

    class RemoteStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            def sse(event):
                if protocol == "JSONRPC":
                    event = {"jsonrpc": "2.0", "id": 1, "result": event}
                return f"data: {json.dumps(event)}\n\n".encode()

            yield sse(artifact("Draft "))
            yield sse(artifact("Weather <completed_", append=False))
            yield sse(artifact("action>private</completed_action>report", append=True))
            events = observer_events(observer, "final_answer")
            assert [event["content"] for event in events] == ["Draft ", "Weather ", "report"]
            assert all(event["answer_phase"] == "delta" and event["answer_preview"] for event in events)
            assert events[0]["step_id"] != events[1]["step_id"] == events[2]["step_id"]
            assert len({event["invocation_id"] for event in events}) == 1
            if terminal:
                yield sse({"statusUpdate": {"taskId": "task", "status": {"state": f"TASK_STATE_{terminal}"}}})

    def respond(request):
        body = json.loads(request.content)
        if protocol == "JSONRPC":
            assert request.url.path == "/agent/v1"
            assert body["method"] == "SendStreamingMessage"
            body = body["params"]
        else:
            assert request.url.path == "/agent/message:stream"
        assert body["message"]["metadata"] == metadata
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=RemoteStream())

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    mocker.patch("nexent.core.agents.resources.a2a.httpx.AsyncClient", return_value=client)
    external = ExternalA2AAgentWrapper(info, observer=observer)
    external.set_runtime_metadata(metadata)
    result = SubAgentToolWrapper(external, observer, agent_id=info.agent_id)(task="Weather report")

    events = observer_events(observer, "final_answer")
    invocation = observer_events(observer, "subagent_start")[0]["invocation_id"]
    assert all(event["invocation_id"] == invocation for event in events)
    assert observer_events(observer, "subagent_end")[0]["invocation_id"] == invocation
    assert client.is_closed
    if terminal == "COMPLETED":
        assert result == "Weather report"
        assert [event["answer_phase"] for event in events] == ["delta", "delta", "delta", "complete"]
        assert events[-1]["content"] == "" and events[-1]["accepted_answer"] == result
    else:
        assert result.startswith("Error: Remote agent")
        assert [event["answer_phase"] for event in events] == ["delta", "delta", "delta"]
        assert observer_events(observer, "error")[0]["invocation_id"] == invocation


@pytest.mark.parametrize("transport,card,expected", [
    ("http-streaming", {"capabilities": {"streaming": True}}, True),
    ("http-streaming", {"capabilities": {"streaming": False}}, False),
    ("http-polling", {"capabilities": {"streaming": True}}, False),
    ("http-streaming", {"supportedInterfaces": [
        {"protocolBinding": "HTTP+JSON", "capabilities": {"streaming": True}},
    ]}, True),
    ("http-streaming", {"supportedInterfaces": [
        {"protocolBinding": "JSONRPC", "capabilities": {"streaming": True}},
    ]}, False),
])
def test_streaming_capability_respects_bound_transport(transport, card, expected):
    info = A2AAgentInfo("remote", "weather", "https://mock.example/agent", transport_type=transport,
                        protocol_type="HTTP+JSON", raw_card=card)
    assert info.supports_streaming() is expected
