# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / directory) for directory in ("sdk", "backend", "test-e2e/infra/automation")]
from jiuwen_bridge_runtime import stop_infrastructure
from jiuwen_context_runtime import context_database, run_context_scenario


pytestmark = [pytest.mark.case_id("JIUWEN-CONTEXT-D3-002"), pytest.mark.stage("D3")]


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    stop_infrastructure()


def test_same_core_native_context_and_legacy_rollback(monkeypatch):
    with context_database(monkeypatch) as engine:
        result = asyncio.run(run_context_scenario(monkeypatch, engine, original="jiuwen", cm=True, native_pilot=True))

    seed, followup, reloaded = result["infos"]
    assert {info.agent_config.agent_core for info in (seed, followup, reloaded)} == {"jiuwen"}
    assert [info.context_backend for info in (seed, followup, reloaded)] == ["nexent", "jiuwen_native", "nexent"]
    assert all(info.attempt_outcome == "completed" for info in (seed, followup, reloaded))
    assert result["effects"] == ["once"]
    assert not result["checkpoints"]
    assert len(result["summaries"]) == 1
    summary = result["summaries"][0]
    assert not summary.get("tools")
    assert "Completed earlier request" in str(summary["messages"])
    assert "s3://files/old.txt" not in str(summary["messages"])
    calls = {phase: body["messages"] for phase, body in result["calls"] if phase != "seed"}
    assert "Native pilot compacted completed earlier tasks." in str(calls["followup"])
    assert "Native pilot compacted completed earlier tasks." not in str(calls["reload"])
    for phase, expected in (("followup", "CURRENT_FOLLOWUP_ONLY"), ("reload", "RELOADED_CURRENT_ONLY")):
        messages = calls[phase]
        view = str(messages)
        assert view.count(expected) == 1
        assert "UNTRUSTED_CLIENT_HISTORY" not in view
        assert "s3://files/old.txt" in view and "OLD_FACT_ALPHA" in view
        assistant = next(message for message in messages if message.get("tool_calls"))
        assert assistant["tool_calls"][0]["id"] == "saved-provider-call"
        assert any(message.get("tool_call_id") == "saved-provider-call" and "TOOL_RESULT_ALPHA" in message["content"]
                   for message in messages)
