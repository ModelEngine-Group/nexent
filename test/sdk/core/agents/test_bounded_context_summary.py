# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from collections import deque

import pytest

from nexent.core.agents.context.bounded_summary import summarize_with_splits
from nexent.core.agents.context.llm_summary import SummaryResult


OVERFLOW = SummaryResult(failure_category="MODEL_CONTEXT_EXCEEDED")


def run_summary(outcomes, blocks=None, *, cancelled=lambda: False):
    results = deque(outcomes)
    requests = []

    def call(payload, deadline):
        requests.append(json.loads(payload))
        return results.popleft()

    summary = summarize_with_splits(
        {"whole": True}, lambda: blocks or [{"turn": n} for n in range(4)], call, cancelled=cancelled,
    )
    assert not results
    return summary, requests


def test_complete_summary_does_not_materialize_splits():
    def blocks():
        pytest.fail("Successful summary must not compute split material")

    assert summarize_with_splits({}, blocks, lambda *_: SummaryResult(summary_text="summary")) == "summary"


def test_two_level_splits_share_eight_calls_and_merge_in_order():
    first, second, third, fourth = (SummaryResult(summary_text=str(n)) for n in range(4))
    summary, requests = run_summary([
        OVERFLOW, OVERFLOW, first, second, OVERFLOW, third, fourth, SummaryResult(summary_text="merged"),
    ])

    assert summary == "merged"
    assert len(requests) == 8
    assert requests[-1]["ordered_partial_summaries"] == ["0", "1", "2", "3"]
    assert [call["ordered_source"][0]["turn"] for call in requests[2:4]] == [0, 1]


@pytest.mark.parametrize("failed", [SummaryResult(), SummaryResult(failure_category="MODEL_RATE_LIMITED")])
def test_partial_failure_never_merges(failed):
    summary, requests = run_summary([OVERFLOW, SummaryResult(summary_text="first part"), failed])

    assert summary is None
    assert "ordered_partial_summaries" not in requests[-1]


def test_overflow_at_merge_does_not_start_another_recovery():
    summary, requests = run_summary([OVERFLOW, SummaryResult(summary_text="first"),
                                     SummaryResult(summary_text="second"), OVERFLOW])

    assert summary is None
    assert len(requests) == 4


def test_large_tool_output_is_split_without_losing_content_or_call_id():
    blocks = [{"messages": [{"role": "tool", "tool_call_id": "call-1", "content": "abc😀\nxyz"}]}]
    _, requests = run_summary([OVERFLOW, SummaryResult(summary_text="first"), SummaryResult(summary_text="second"),
                               SummaryResult(summary_text="merged")], blocks)
    fragments = [call["ordered_source"][0]["messages"][0] for call in requests[1:3]]

    assert "".join(fragment["content"] for fragment in fragments) == "abc😀\nxyz"
    assert [fragment["tool_call_id"] for fragment in fragments] == ["call-1", "call-1"]
