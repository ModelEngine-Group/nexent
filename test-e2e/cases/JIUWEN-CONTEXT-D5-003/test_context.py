# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / directory) for directory in ("sdk", "backend", "test-e2e/infra/automation")]
from jiuwen_bridge_runtime import stop_infrastructure
from jiuwen_context_runtime import context_database, run_context_scenario


pytestmark = [pytest.mark.case_id("JIUWEN-CONTEXT-D5-003"), pytest.mark.stage("D5")]


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    stop_infrastructure()


def test_short_followup_recovers_after_persisted_native_budget_rejection(monkeypatch):
    with context_database(monkeypatch) as engine:
        result = asyncio.run(run_context_scenario(
            monkeypatch, engine, original="jiuwen", cm=True, fault="budget_rejected", native_pilot=True,
        ))

    _, failure, recovered = result["infos"]
    assert failure.context_backend == recovered.context_backend == "jiuwen_native"
    assert (failure.attempt_outcome, recovered.attempt_outcome) == ("failed", "completed")
    terminals = [event for event in result["outputs"][1] if event.get("type") == "run_terminal"]
    assert len(terminals) == 1 and terminals[0]["error"]["category"] == "JIUWEN_CONTEXT_LIMIT"
    assert result["effects"] == ["once"]
    assert not result["summaries"]
    followups = [(phase, request["messages"]) for phase, request in result["calls"] if phase != "seed"]
    assert [phase for phase, _ in followups] == ["reload"]
    messages = followups[0][1]
    prompt = str(messages)
    assert "BUDGET_REJECTED_REQUEST" not in prompt
    assert prompt.count("RELOADED_CURRENT_ONLY") == 1
    assert "s3://files/old.txt" in prompt and "OLD_FACT_ALPHA" in prompt
    assert any(message.get("tool_call_id") == "saved-provider-call" and "TOOL_RESULT_ALPHA" in message["content"]
               for message in messages)
    saved = {record["message_index"]: record for record in result["after"]["message_records"]}
    assert "BUDGET_REJECTED_REQUEST" in saved[19]["message_content"]
    assert saved[20]["status"] == "failed"
    assert any(unit["unit_type"] == "run_terminal" for unit in saved[20]["units"])
