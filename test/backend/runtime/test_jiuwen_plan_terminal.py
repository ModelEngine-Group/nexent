# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Pending plan previews must not confirm a native terminal answer."""
import pytest

from infrastructure.agent_output.nexent_output import NexentOutputAdapter
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
from nexent.core.agents.cores.jiuwen.events import JiuwenEventAdapter
from runtime.agentos.planning import PlanningRun


class Observer:
    lang = "en"

    def __init__(self):
        self.messages = []

    def add_message(self, agent, kind, content, **metadata):
        envelope = metadata.pop("runtime_envelope", {})
        self.messages.append({"type": kind.value, "content": content, **envelope, **metadata})


STEPS = [{"id": "a", "title": "Analyze", "description": "Analyze supplied input"},
         {"id": "b", "title": "Report", "description": "Report the actual result"}]


@pytest.mark.parametrize("revision", [False, True])
def test_pending_plan_preview_has_no_confirmed_native_answer(revision):
    observer = Observer()
    events = JiuwenEventAdapter(observer, "test", turn_id="pending-plan")
    context = PlanningRun()
    context.begin("owner", events.output)
    try:
        if revision:
            context.invoke("create_plan", title="Initial", steps=STEPS, require_confirmation=False)
            context.invoke("update_plan", step_id="a", status="completed")
            context.invoke("update_plan", title="Revised", steps=STEPS + [
                {"id": "c", "title": "Validate", "description": "Validate the new requirement"}])
        else:
            context.invoke("create_plan", title="Proposed", steps=STEPS)
        adapter = object.__new__(JiuwenAdapter)
        adapter.local_tool_context, adapter.events = context, events
        preview = adapter._finish_local_tool_turn()
        assert preview and events.final_answer == preview
        result = events.finish()
        assert result.status == "completed" and result.end_reason == "awaiting_input"
        assert result.final_content == "" and result.final_block_ids == []
        projection = NexentOutputAdapter()
        public = [item for event in observer.messages for item in projection.push(event)]
        public.extend(projection.close())
        assert projection.status == "completed"
        assert not any(item["type"] == "error" for item in public)
        assert any(item["type"] == "human_interaction" for item in public)
        assert any(item["type"] == "final_answer" and item["content"] == preview for item in public)
    finally:
        context.close()


def test_completed_native_answer_still_confirms_its_content():
    observer = Observer()
    events = JiuwenEventAdapter(observer, "test")
    events.final_answer = "Completed actual work"
    result = events.finish()
    assert result.status == "completed" and result.end_reason == "runner_answer"
    assert result.final_content == "Completed actual work" and len(result.final_block_ids) == 1


@pytest.mark.parametrize("status", ["failed", "stopped"])
def test_unsuccessful_native_turn_never_confirms_preview(status):
    events = JiuwenEventAdapter(Observer(), "test")
    events.final_answer = "Unconfirmed preview"
    result = events.finish(status)
    assert result.status == status
    assert result.final_content == "" and result.final_block_ids == []
