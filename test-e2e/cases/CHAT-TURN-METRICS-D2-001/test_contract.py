# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from jiuwen_output_runtime import context_database, persist_output
from management.services.conversation.service import get_conversation_history_service


pytestmark = [pytest.mark.case_id("CHAT-TURN-METRICS-D2-001"), pytest.mark.stage("D2")]


def test_turn_metrics_public_history_and_replay(monkeypatch):
    run_id = uuid4().hex
    metrics = {
        "schema_version": 1, "run_id": run_id,
        "usage": {"total_tokens": 1200, "coverage": {"total": "complete"}},
        "context": {}, "compaction": {"applied_count": 0},
    }
    info = SimpleNamespace(agent_config=SimpleNamespace(agent_core="smolagents"), attempt_outcome="completed")
    with context_database(monkeypatch):
        assistant, _, wire = asyncio.run(persist_output(monkeypatch, info, [
            {"type": "final_answer", "content": "Saved answer"},
            {"type": "turn_metrics_pending", "content": metrics},
        ], metrics_run_id=run_id))
        events = [json.loads(line[6:]) for frame in wire for line in frame.splitlines() if line.startswith("data: ")]
        assert all(event["type"] != "turn_metrics_pending" for event in events)
        published = [event["content"] for event in events if event["type"] == "turn_metrics"]
        assert len(published) == 1
        assert published[0]["assistant_message_id"] == assistant["message_id"]
        history = get_conversation_history_service(info.conversation_id, "owner")[0]["message"]
        saved = next(message for message in history if message["role"] == "assistant")
        assert saved["turn_metrics"] == published[0]["turn_metrics"]
        assert saved["turn_metrics"]["usage"]["total_tokens"] == 1200
        assert saved["turn_metrics"]["server_e2e_ms"] >= 2400
        assert all(unit["type"] != "turn_metrics_pending" for unit in saved["message"])
