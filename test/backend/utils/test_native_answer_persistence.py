# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Persist native answer fragments without promoting their envelope to answer text."""

import json

import pytest

from infrastructure.agent_output.stream import AssistantMessageProjection, canonicalize_assistant_units


def native(sequence, content, **extra):
    return {"type": "final_answer", "content": content, "schema_version": 1,
            "runtime_mode": "native_agent", "agent_core": "jiuwen", "turn_id": "turn",
            "sequence": sequence, "step_id": "answer", **extra}


@pytest.mark.parametrize("fragments", [["Final answer"], ["Final ", "answer"], ["", "中文答案"]])
def test_native_answer_text_and_saved_envelope_remain_distinct(fragments):
    projection = AssistantMessageProjection(persist_units=True)
    for sequence, text in enumerate(fragments, 1):
        projection.project(json.dumps(native(sequence, text)))
    answer, _ = canonicalize_assistant_units(projection.units)
    assert answer == "".join(fragments)
    assert len(projection.units) == 1
    saved = json.loads(projection.units[0]["unit_content"])
    assert saved["content"] == answer
    assert saved["turn_id"] == "turn"
    assert saved["sequence"] == next(index for index, text in enumerate(fragments, 1) if text)
    assert saved["schema_version"] == 1 and saved["runtime_mode"] == "native_agent"


def test_native_block_boundaries_do_not_merge_but_canonical_answer_is_plain_text():
    projection = AssistantMessageProjection(persist_units=True)
    for sequence, block in enumerate(["first", "second"], 1):
        projection.project(json.dumps(native(sequence, block, block_id=block)))
    assert len(projection.units) == 2
    answer, _ = canonicalize_assistant_units(projection.units)
    assert answer == "firstsecond"
    assert json.loads(projection.units[-1]["unit_content"])["content"] == answer


@pytest.mark.parametrize("as_native", [False, True])
def test_json_answer_body_is_never_decoded_as_an_event(as_native):
    text = json.dumps(native(99, "User-requested JSON"))
    projection = AssistantMessageProjection(persist_units=True)
    event = native(1, text) if as_native else {"type": "final_answer", "content": text}
    projection.project(json.dumps(event))
    answer, _ = canonicalize_assistant_units(projection.units)
    assert answer == text
    saved = projection.units[0]["unit_content"]
    assert (json.loads(saved)["content"] if as_native else saved) == text


def test_child_native_answer_does_not_replace_root_or_merge_with_it():
    projection = AssistantMessageProjection(persist_units=True)
    for item in [native(1, "Root "), native(1, "Child", turn_id="child", invocation_id="child"),
                 native(2, "answer")]:
        projection.project(json.dumps(item))
    answer, _ = canonicalize_assistant_units(projection.units)
    assert answer == "Root answer"
    children = [unit for unit in projection.units if unit.get("invocation_id") == "child"]
    assert len(children) == 1 and json.loads(children[0]["unit_content"])["content"] == "Child"


def test_plain_legacy_fragments_and_text_without_persistence_keep_their_contract():
    projection = AssistantMessageProjection(persist_units=True)
    for text in ["Legacy ", "answer"]:
        projection.project(json.dumps({"type": "final_answer", "content": text}))
    assert canonicalize_assistant_units(projection.units)[0] == "Legacy answer"
    assert projection.units[0]["unit_content"] == "Legacy answer"
    ephemeral = AssistantMessageProjection(persist_units=False)
    wire, payload = ephemeral.project(json.dumps(native(1, "Answer")))
    assert json.loads(wire)["content"] == payload["content"] == "Answer"
    assert ephemeral.units == []
