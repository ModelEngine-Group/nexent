# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Regression checks for A2A 1.0 SendMessage responses."""

import pytest
from nexent.core.agents.resources.a2a import A2AAgentInfo, ExternalA2AAgentProxy


@pytest.fixture
def proxy():
    return ExternalA2AAgentProxy(A2AAgentInfo(agent_id="external", name="remote", url="https://example.com"))


@pytest.mark.parametrize("jsonrpc", [True, False])
def test_extracts_agent_answer_from_send_message_task(proxy, jsonrpc):
    task = {
        "id": "task-1",
        "status": {
            "state": "TASK_STATE_COMPLETED",
            "message": {"role": "ROLE_AGENT", "parts": [{"text": "FEN 2000"}]},
        },
    }
    payload = {"task": task}
    response = {"jsonrpc": "2.0", "result": payload} if jsonrpc else payload
    assert proxy.extract_text_from_response(response) == "FEN 2000"
    task["artifacts"] = [
        {"artifactId": "a", "parts": [{"text": "FEN "}, {"text": "12"}]},
        {"artifactId": "b", "parts": [{"text": "34"}]},
    ]
    assert proxy.extract_text_from_response(response) == "FEN 1234"


def test_rejects_failed_task_instead_of_returning_its_status_text(proxy):
    status = {"state": "TASK_STATE_FAILED", "message": {"parts": [{"text": "wrong answer"}]}}
    with pytest.raises(RuntimeError, match="FAILED"):
        proxy.extract_text_from_response({"task": {"status": status}})


def test_empty_completed_task_matches_streaming_fallback(proxy):
    payload = {"task": {"status": {"state": "TASK_STATE_COMPLETED"}}}
    assert proxy.extract_text_from_response(payload) == "No response received"
