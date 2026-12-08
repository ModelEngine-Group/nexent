# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from collections import deque

import pytest

from nexent.core.agents.context.bounded_summary import summarize_with_splits, validate_native_summary_pairs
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


@pytest.mark.parametrize("format", ["plain", "parts", "multiple"])
def test_native_split_preserves_order_and_original_call_pair(format):
    outputs = {"a": "abc😀\nxyz"}
    if format == "multiple":
        outputs["b"] = "second"
    calls = [{"id": key, "type": "function", "function": {"name": "lookup", "arguments": "{}"}}
             for key in outputs]
    messages = [{"role": "assistant", "content": "calling", "tool_calls": calls}]
    messages.extend({"role": "tool", "tool_call_id": key,
                     "content": [{"type": "text", "text": output}] if format == "parts" else output}
                    for key, output in outputs.items())
    outcomes = iter([OVERFLOW, SummaryResult(summary_text="first"), SummaryResult(summary_text="second"),
                     SummaryResult(summary_text="merged")])
    requests = []

    def summarize(payload, _deadline):
        requests.append(payload)
        for block in payload.get("ordered_source", []):
            validate_native_summary_pairs(block["messages"])
        return next(outcomes)

    assert summarize_with_splits({"messages": messages}, lambda: [{"messages": messages}], summarize,
                                 native=True) == "merged"
    fragments = [request["ordered_source"][0]["messages"] for request in requests[1:3]]
    assert [fragment[0]["content"] for fragment in fragments] == ["calling", None]
    results = [message for fragment in fragments for message in fragment if message["role"] == "tool"]
    assert "".join(result["content"] for result in results) == "".join(outputs.values())
    assert requests[-1]["ordered_partial_summaries"] == ["first", "second"]


@pytest.mark.parametrize(("native", "messages"), [
    (False, []),
    (False, [{"role": "user", "content": "Preserve this message"}]),
    (True, [{"role": "user", "content": "Preserve this message"}]),
    (True, [{"role": "assistant", "tool_calls": [{"id": "a"}]},
            {"role": "tool", "tool_call_id": "a", "content": "x"}]),
])
def test_indivisible_input_is_never_truncated_for_another_summary(native, messages):
    requests = []

    def reject(payload, _deadline):
        requests.append(payload)
        return OVERFLOW

    blocks = [{"messages": messages}] if messages else []
    assert summarize_with_splits({"messages": messages}, lambda: blocks, reject, native=native) is None
    assert len(requests) == 1


def test_always_overflowing_result_stops_at_split_depth_without_merging():
    summary, requests = run_summary([OVERFLOW] * 3, blocks=[
        {"messages": [{"role": "tool", "tool_call_id": "original", "content": "abcdefgh"}]},
    ])
    assert summary is None
    assert len(requests) == 3
    assert requests[-1]["ordered_source"][0]["messages"][0]["content"] == "ab"


@pytest.mark.parametrize("ids", [[], ["other"], ["call", "call"]])
def test_incomplete_or_ambiguous_native_tool_pairs_are_rejected(ids):
    messages = [{"role": "assistant", "tool_calls": [{"id": "call"}]}]
    messages += [{"role": "tool", "tool_call_id": tool_id, "content": "result"} for tool_id in ids]
    with pytest.raises(ValueError, match="exactly one matching result"):
        validate_native_summary_pairs(messages)
