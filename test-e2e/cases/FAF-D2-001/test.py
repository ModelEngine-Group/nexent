# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""FAF-D2-001 public AgentOS stream and history projection with SDK events."""

import json
from pathlib import Path

import pytest

from nexent.core.utils.observer import MessageObserver, ProcessType
from management.services.conversation import service as conversation_service
from shared.attempt_journal import capture_attempt_journal


pytestmark = [pytest.mark.case_id("FAF-D2-001"), pytest.mark.stage("D2")]


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["", "Thought. ", "<think>Deep.</think>"])
@pytest.mark.parametrize("invocation", [None, "child"])
async def test_faf_d2_001(monkeypatch, prefix, invocation):
    observer = MessageObserver()
    if invocation:
        observer.add_subagent_start(2, "Child", invocation_id=invocation)
    observer.add_message("agent", ProcessType.STEP_COUNT, 1)
    observer.begin_model_attempt("a", 1)
    for fragment in [prefix + "<final_ans", "wer>Final ", "report</final_answer>"]:
        observer.add_model_new_token(fragment)
    observer.flush_remaining_tokens()
    observer.commit_model_attempt("a", 1)
    observer.complete_final_answer("agent", "Final report")
    events = [json.loads(raw) for raw in observer.get_cached_message()]
    payloads, batch = await capture_attempt_journal(monkeypatch, events)

    units = batch["message_units"]
    assert [unit["content"] for unit in units if unit["type"] == "final_answer"] == ["Final report"]
    assert len([unit for unit in units if unit["type"] == "step_count"]) == bool(prefix)
    answers = [item for item in payloads if item.get("type") == "final_answer"]
    assert "".join(item["content"] for item in answers) == "Final report"
    assert all(item.get("invocation_id") == invocation for item in answers)
    assert not any("Final report" in item["content"] for item in units if item["type"].startswith("model_output"))


@pytest.mark.asyncio
async def test_faf_d2_001_legacy_body_is_moved_without_retransmission(monkeypatch):
    observer = MessageObserver()
    observer.add_message("agent", ProcessType.STEP_COUNT, 1)
    observer.add_model_new_token("Legacy answer")
    observer.flush_remaining_tokens()
    observer.mark_direct_final_answer()
    observer.complete_final_answer("agent", "Legacy answer")
    payloads, batch = await capture_attempt_journal(
        monkeypatch, [json.loads(raw) for raw in observer.get_cached_message()],
    )

    assert sum(event.get("content") == "Legacy answer" for event in payloads) == 1
    assert [(item["type"], item["content"]) for item in batch["message_units"]] == [
        ("final_answer", "Legacy answer"),
    ]
    assert batch["message_content"] == "Legacy answer"


@pytest.mark.asyncio
@pytest.mark.parametrize("direct_answer", [True, False], ids=["direct", "envelope"])
async def test_faf_d2_001_retry_history_matches_frontend_fixture(monkeypatch, direct_answer):
    fixture_path = (
        Path(__file__).resolve().parents[3]
        / "frontend/tests/workbench/fixtures/retry-answer-history.json"
    )
    expected_history = json.loads(fixture_path.read_text(encoding="utf-8"))
    warning, step, reasoning, answer = expected_history
    events = [
        {"type": "final_answer", "content": "Rejected candidate", "step_id": "failed", "answer_phase": "delta"},
        warning,
        {**step, "step_id": "retry"},
        {**reasoning, "step_id": "retry"},
        {
            **answer,
            "type": "model_output_thinking" if direct_answer else "final_answer",
            "step_id": "retry",
            **({} if direct_answer else {"answer_phase": "delta"}),
        },
        {**answer, "content": "", "step_id": "retry", "answer_phase": "complete", "reclassify_step": direct_answer},
    ]
    _, batch = await capture_attempt_journal(monkeypatch, events)
    assert batch["message_content"] == "Accepted"
    monkeypatch.setattr(conversation_service, "get_conversation_history", lambda *_: {
        "conversation_id": 999,
        "create_time": None,
        "search_records": [],
        "image_records": [],
        "message_records": [{
            "message_id": 42,
            "role": "assistant",
            "opinion_flag": None,
            "status": "completed",
            "message_content": batch["message_content"],
            "units": batch["message_units"],
        }],
    })

    detail, = conversation_service.get_conversation_history_service(999, "test-user")
    message, = detail["message"]
    assert message["status"] == "completed"
    assert [
        {"type": unit["type"], "content": unit["content"]} for unit in message["message"]
    ] == expected_history
