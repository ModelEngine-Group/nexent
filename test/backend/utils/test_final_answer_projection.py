# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit regressions for final-answer ownership and persisted step cleanup."""

from copy import deepcopy

import pytest

from web.server.message_stream import (
    remove_answer_only_steps,
    resolve_answer_completion,
)


def unit(kind, content, step="current", invocation=None, **fields):
    return {"type": kind, "content": content, "_step_id": step,
            "invocation_id": invocation, **fields}


def test_new_answer_delta_replaces_only_previous_answer_in_same_invocation():
    old = unit("final_answer", "Discarded", "previous")
    current = unit("final_answer", "Current")
    sibling = unit("final_answer", "Child result", "previous", "child")
    thought = unit("model_output_thinking", "Reasoning", "previous")
    units = [old, current, sibling, thought]
    before = deepcopy([current, sibling, thought])

    assert resolve_answer_completion(units, {
        "answer_phase": "delta", "step_id": "current", "content": "continued",
    })
    assert units == before
    assert units[0] is current and units[1] is sibling


def test_empty_legacy_completion_promotes_fragments_once_with_scoped_ownership():
    rejected = unit("final_answer", "Rejected", "previous")
    sibling_answer = unit("final_answer", "Child result", "previous", "child")
    warning = unit("warning", "Mixed code and answer", "previous")
    first = unit("model_output_thinking", "", _content_fragments=["Hello ", "世界"])
    code = unit("model_output_code", "!")
    deep = unit("model_output_deep_thinking", "Keep reasoning")
    sibling = unit("model_output_thinking", "Child body", invocation="child")
    other_step = unit("model_output_thinking", "Earlier thought", "earlier")
    units = [rejected, sibling_answer, warning, deep, first, code, sibling, other_step]

    assert not resolve_answer_completion(units, {
        "answer_phase": "complete", "reclassify_step": True, "step_id": "current", "content": "",
    })
    assert units == [sibling_answer, warning, deep, first, sibling, other_step]
    assert first["type"] == first["unit_type"] == "final_answer"
    assert first["content"] == first["unit_content"] == ""
    assert "".join(first["_content_fragments"]) == "Hello 世界!"
    assert sibling["content"] == "Child body" and other_step["content"] == "Earlier thought"


def test_canonical_legacy_answer_removes_only_reclassified_body():
    deep = unit("model_output_deep_thinking", "Keep reasoning")
    sibling = unit("model_output_code", "Child action", invocation="child")
    earlier = unit("model_output_thinking", "Earlier thought", "earlier")
    units = [unit("model_output_thinking", "Rejected body"), deep,
             unit("model_output_code", "Rejected code"), sibling, earlier]
    assert resolve_answer_completion(units, {
        "answer_phase": "complete", "reclassify_step": True,
        "step_id": "current", "content": "Canonical result",
    })
    assert units == [deep, sibling, earlier]


def test_fragmented_thinking_preserves_only_its_own_step_marker():
    parent_marker = unit("step_count", "Parent")
    child_marker = unit("step_count", "Child", invocation="child")
    units = [parent_marker, unit("final_answer", "Parent result"), child_marker,
             unit("model_output_thinking", "", invocation="child", _content_fragments=["Real", " thought"]),
             unit("final_answer", "Child result", invocation="child")]
    remove_answer_only_steps(units)
    assert not any(item is parent_marker for item in units)
    assert any(item is child_marker for item in units)
    assert [item["content"] for item in units if item["type"] == "final_answer"] == ["Parent result", "Child result"]
