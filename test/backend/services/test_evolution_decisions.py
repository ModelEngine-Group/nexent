# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Evidence bound decisions, non-linear history and narrowly typed edits."""

import pytest

from management.services.evolution.decisions import (
    apply_edit,
    change_origins,
    decide_full,
    screen,
    validate_value,
)


def report(*scores):
    return {
        "status": "VALID",
        "cases": [
            dict(case_id=i, quality_score=score, required_passed=True, status="VALID")
            for i, score in enumerate(scores, 1)
        ],
    }


def test_regression_margins_and_fresh_target_proof():
    parent = report(0.2, 0.9)
    assert not screen(parent, report(0.25), [1], "c1")["qualified"]
    proof = screen(parent, report(0.250000002), [1], "c1")
    assert proof["qualified"]
    assert decide_full(parent, parent, report(0.4, 0.85), proof, "c1")["accepted"]
    failed = decide_full(parent, parent, report(0.4, 0.84), proof, "c1")
    assert not failed["accepted"] and failed["failed_case_ids"] == [2]
    assert not decide_full(parent, parent, report(0.2, 0.95), proof, "c1")["accepted"]
    with pytest.raises(ValueError, match="proof"):
        decide_full(parent, parent, report(0.4, 0.85), proof, "another")
    with pytest.raises(ValueError, match="coverage"):
        decide_full(parent, parent, report(0.4), proof, "c1")


def test_initial_coverage_and_non_negotiable_checks():
    original, parent = report(0.1, 0.95), report(0.2, 0.9)
    proof = screen(parent, report(0.4), [1], "c2")
    assert decide_full(original, parent, report(0.4, 0.85), proof, "c2")["reason"] == "initial_regression"
    result = report(0.4, 0.91)
    result["cases"][1]["required_passed"] = False
    assert decide_full(original, parent, result, proof, "c2")["reason"] == "required_check_failed"
    with pytest.raises(ValueError):
        screen(parent, report(float("nan")), [1], "c2")


def test_field_type_and_exact_parent():
    target = dict(
        component="tool_config",
        field_path="params.top_k",
        binding_id=23,
        tool_id=5,
        type="integer",
        value=3,
        min=1,
        max=10,
    )
    for value in (True, "4", 12, 1.1):
        with pytest.raises(ValueError):
            validate_value(target, value)
    d1, first = apply_edit([], target, 8)
    d2, second = apply_edit(first, target, 5)
    assert d1["before"] == 3 and d2["before"] == 8
    assert second[0]["before"] == 3 and second[0]["after"] == 5
    assert first[0]["after"] == 8
    assert not apply_edit(second, target, 3)[1]


def test_failed_sibling_does_not_become_parent():
    prompt = dict(component="prompt", field_path="agent_info.prompt", before="sum", after="group")
    tool = dict(component="tool_description", binding_id=52, field_path="description", before="a", after="b")
    skill = dict(component="skill_content", binding_id=81, field_path="content", before="x", after="y")
    data = [
        (1, None, prompt),
        (2, 1, tool),
        (3, 1, dict(tool, after="c")),
        (4, 3, skill),
        (5, 4, dict(tool, before="c", after="d")),
    ]
    lineage = {i: (parent, delta) for i, parent, delta in data}
    result = change_origins(5, lineage, [prompt, tool, skill])
    assert set(result.values()) == {1, 4, 5}
    assert set(change_origins(3, lineage, [prompt, tool]).values()) == {1, 3}
    assert set(change_origins(5, lineage, [prompt, skill]).values()) == {1, 4}


def test_script_edit_preserves_whitespace_and_rejects_invalid_files():
    from management.services.evolution.decisions import apply_edit

    target = dict(component="skill_script", binding_id=10, skill_id=1, field_path="scripts/fee.py", value="print(30)\n")
    delta, changes = apply_edit([], target, "print(50)\n")
    assert delta["after"].endswith("\n")
    assert apply_edit(changes, target, target["value"])[1] == []
    for code in ["import sys", "print(", "import subprocess"]:
        with pytest.raises(ValueError):
            apply_edit([], target, code)
