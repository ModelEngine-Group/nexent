# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit coverage for the native window's refusal and protected-history boundaries."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from nexent.core.agents.context import ContextItem, ContextItemInput
from nexent.core.agents.cores.jiuwen.native_context import NativeHistoryWindow
from nexent.core.model_service.service import ModelServiceError

from test.sdk.core.agents.test_jiuwen_context import make_bridge, turn


def _history(index):
    return ContextItem.from_input(ContextItemInput(
        id=f"history:{index}", type="conversation_turn", source=("conversation_history",),
        content={"user_message": "Earlier question " * 200, "assistant_final_answer": "Earlier answer " * 200,
                 "user_message_id": 2 * index + 1, "assistant_message_id": 2 * index + 2},
        metadata={"layout_order": index},
    ))


def test_native_window_only_replaces_selected_authorized_turns():
    protected, before, recent = turn(), _history(1), _history(2)
    bridge, info = make_bridge("adaptive_compact", [protected, before, recent])
    bridge.native_history = NativeHistoryWindow(bridge)
    summary = AsyncMock(return_value="Compacted permitted history")
    bridge.native_history._summarize = summary
    result = bridge._assemble([{"role": "user", "content": info.query}], [])

    args, _ = summary.call_args
    assert [item.id for item in args[0]] == [before.id]
    text = str(result)
    assert "Compacted permitted history" in text
    assert text.count("Earlier question") == 200
    assert "s3://files/old.txt" in text and "Saved error" in text
    assert bridge.finish_run("Final") is None
    assert bridge.summary_model.model._agent_context is None
    assert bridge.last_evidence.compaction_stop_reason == "compacted"
    assert bridge.last_evidence.final_token_estimate < bridge.last_evidence.raw_token_estimate
    assert [item.id for item in bridge.run_context.items] == [protected.id, before.id, recent.id]


@pytest.mark.parametrize("limit", [10000, 32])
def test_native_summary_failure_uses_raw_view_only_within_budget(limit):
    bridge, info = make_bridge("adaptive_compact", [_history(1), _history(2)])
    bridge.context_manager.config.effective_input_limit_tokens = limit
    bridge.native_history = NativeHistoryWindow(bridge)
    bridge.native_history._summarize = AsyncMock(return_value=None)
    messages = [{"role": "user", "content": info.query}]
    if limit < 100:
        with pytest.raises(ModelServiceError) as failure:
            bridge._assemble(messages, [])
        assert failure.value.error.category == "JIUWEN_CONTEXT_LIMIT"
    else:
        result = bridge._assemble(messages, [])
        assert str(result).count("Earlier question") == 400
    bridge.native_history._summarize.assert_awaited_once()


def test_native_passthrough_respects_existing_context_policy():
    bridge, info = make_bridge(items=[_history(1), _history(2)])
    bridge.native_history = NativeHistoryWindow(bridge)
    bridge.native_history._summarize = AsyncMock(return_value=SimpleNamespace(content="never"))
    assert str(bridge._assemble([{"role": "user", "content": info.query}], [])).count("Earlier question") == 400
    bridge.native_history._summarize.assert_not_awaited()


@pytest.mark.parametrize("message", [
    {"user_message": "1. Quote:\n> Preserve this evidence"},
    {"assistant_final_answer": "Referenced [[b3]] here"},
    {"assistant_final_answer": "Read https://example.test/evidence"},
])
def test_inline_evidence_stays_in_historical_order(message):
    protected = _history(1)
    protected.content.update(message)
    earlier, recent = _history(0), _history(2)
    bridge, info = make_bridge("adaptive_compact", [earlier, protected, recent])
    bridge.native_history = NativeHistoryWindow(bridge)
    summarize = AsyncMock(return_value="Earlier completed turn summary")
    bridge.native_history._summarize = summarize

    view = str(bridge._assemble([{"role": "user", "content": info.query}], []))

    assert [item.id for item in summarize.await_args.args[0]] == [earlier.id]
    assert view.index("Earlier completed turn summary") < view.index(next(iter(message.values())).splitlines()[0])
    assert view.index(next(iter(message.values())).splitlines()[0]) < view.index("CURRENT_TASK")


def test_native_context_does_not_schedule_legacy_completion_or_persistence():
    bridge, _ = make_bridge("adaptive_compact", [_history(1), _history(2)])
    bridge.native_history = NativeHistoryWindow(bridge)
    bridge._accepted_context_response = SimpleNamespace(_agent_input="accepted physical input")
    bridge._pending_usage = 3000

    bridge._schedule_maintenance()

    bridge.manager.submit.assert_not_called()
    assert bridge._accepted_context_response._agent_input is None
    assert bridge.finish_run("terminal") is None
