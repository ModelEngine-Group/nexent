# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import sys

import pytest

from sdk.benchmark.generic.tools import context_evidence_diff
from sdk.benchmark.generic.tools.context_evidence_diff import (
    compare_context_evidence,
    first_paired_differences,
)


def test_first_paired_differences_returns_only_first_step_per_item_and_pair():
    common = {
        "item_id": "item-1",
        "purpose": "step",
        "stable_prefix_fingerprint": "system",
        "tools_fingerprint": "tools",
        "messages_fingerprint": "same",
        "system_messages_fingerprint": "system",
        "history_messages_fingerprint": "same",
    }
    groups = {
        "A": [
            {**common, "step_number": 1},
            {**common, "step_number": 2, "history_messages_fingerprint": "a-step-2"},
        ],
        "B": [
            {**common, "step_number": 1},
            {**common, "step_number": 2, "history_messages_fingerprint": "b-step-2"},
        ],
        "C": [
            {**common, "step_number": 1},
            {**common, "step_number": 2, "history_messages_fingerprint": "b-step-2"},
        ],
    }

    assert first_paired_differences(groups) == [
        {
            "item_id": "item-1",
            "left_group": "A",
            "right_group": "B",
            "step_number": 2,
            "purpose": "step",
            "differences": ["history_message_diff"],
        },
        {
            "item_id": "item-1",
            "left_group": "A",
            "right_group": "C",
            "step_number": 2,
            "purpose": "step",
            "differences": ["history_message_diff"],
        },
    ]


def test_context_evidence_diff_cli_reads_named_groups(
    monkeypatch,
    tmp_path,
    capsys,
):
    left_path = tmp_path / "left.json"
    right_path = tmp_path / "right.json"
    left_path.write_text("[]", encoding="utf-8")
    right_path.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "context_evidence_diff.py",
            "--group",
            f"P={left_path}",
            "--group",
            f"C={right_path}",
        ],
    )

    context_evidence_diff.main()

    assert capsys.readouterr().out.strip() == "[]"


def test_parse_group_rejects_missing_name_or_path():
    with pytest.raises(Exception, match="NAME=PATH"):
        context_evidence_diff._parse_group("invalid")
