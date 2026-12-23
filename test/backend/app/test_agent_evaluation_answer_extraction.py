# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Answer extraction regressions for the final_answer delta/complete protocol.

Covers ``collect_observer_output`` and its pure extractor ``_collect_final_answer``
against the three event shapes the observer emits today:

* ``answer_phase="delta"`` fragments plus an empty ``complete`` trailer whose
  authoritative answer lives only in ``accepted_answer`` metadata,
* ``complete`` trailers carrying a full (rewritten) answer in ``content``,
* ``reclassify_step`` trailers whose answer is the step's body events,
* plus legacy events without ``answer_phase`` and multi-invocation streams.
"""

import json
from unittest.mock import Mock

import pytest

from runtime.agentos.evaluation.router import _collect_final_answer, collect_observer_output


def _evt(etype: str, content, **extra) -> dict:
    return {"type": etype, "content": content, **extra}


def _delta(text: str, invocation_id=None, step_id="s1") -> dict:
    event = _evt("final_answer", text, answer_phase="delta", step_id=step_id)
    if invocation_id is not None:
        event["invocation_id"] = invocation_id
    return event


def _complete(content="", *, accepted=None, reclassify=False, invocation_id=None, step_id="s1") -> dict:
    event = _evt("final_answer", content, answer_phase="complete", step_id=step_id)
    event["reclassify_step"] = reclassify
    if accepted is not None:
        event["accepted_answer"] = accepted
    if invocation_id is not None:
        event["invocation_id"] = invocation_id
    return event


def _body(text: str, invocation_id=None, step_id="s1") -> dict:
    event = _evt("model_output_thinking", text, step_id=step_id)
    if invocation_id is not None:
        event["invocation_id"] = invocation_id
    return event


def test_multiple_invocations_are_joined_with_newline():
    events = [
        _delta("left answer", invocation_id="left"),
        _complete(content="", accepted="left answer", invocation_id="left"),
        _body("right body", invocation_id="right"),
        _complete(content="", reclassify=True, invocation_id="right"),
    ]
    assert _collect_final_answer(events) == "left answer\nright body"


@pytest.mark.asyncio
async def test_collect_observer_output_extracts_straggler_complete_trailer():
    # Straggler messages flushed after the runner generator ends must flow
    # through the same extraction path (the v2.8.4 run-10 shape: answer events
    # arrived only in the final drain).
    observer = Mock()
    observer.get_cached_message.return_value = [
        json.dumps(_delta("Straggler ")),
        json.dumps(_complete(content="", accepted="Straggler answer")),
    ]

    async def runner(run_info, *, thread_manager):
        yield json.dumps(_evt("thought", "step"))

    info = Mock(observer=observer)
    result = await collect_observer_output(info, runner, thread_manager=None)
    assert result.answer == "Straggler answer"
    assert [event["type"] for event in result.events] == ["thought", "final_answer", "final_answer"]


@pytest.mark.asyncio
async def test_collect_observer_output_skips_unparseable_chunks():
    observer = Mock()
    observer.get_cached_message.return_value = ["not json"]

    async def runner(run_info, *, thread_manager):
        yield "bad chunk"
        yield json.dumps(_evt("final_answer", "legacy answer"))

    info = Mock(observer=observer)
    result = await collect_observer_output(info, runner, thread_manager=None)
    assert result.answer == "legacy answer"


def test_evolution_filters_subagents_before_rebuilding_the_answer():
    from runtime.agentos.evaluation.router import collect_root_answer

    events = [
        _complete(accepted="right", invocation_id="child"),
        _body("wrong"), _complete(reclassify=True),
    ]
    assert _collect_final_answer(events) == "right\nwrong"
    assert collect_root_answer(events) == "wrong"
    assert not collect_root_answer(events[:1])
