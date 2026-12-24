# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Business steps are extracted before display transforms without retaining bodies."""

from copy import deepcopy

import pytest
from ops.services.trajectory.nodes import build_nodes
from ops.services.trajectory.step_index import (
    StepCollector,
    StepIndexWorker,
    search_target,
)

RUN = {"trajectory_id": "t", "root_agent_id": "42", "root_agent_version_no": 7}


def _span(name, kind, **extra):
    attrs = {"nexent.trajectory_id": "t", "nexent.record_id": name, "openinference.span.kind": kind, **extra}
    return {
        "traceId": "f" * 32,
        "spanId": name.ljust(16, "0"),
        "name": name,
        "startTimeUnixNano": "1000000000",
        "endTimeUnixNano": "1200000000",
        "attributes": [{"key": k, "value": {"stringValue": v}} for k, v in attrs.items()],
    }


def _collect(*spans, complete=True):
    collector = StepCollector(RUN)
    build_nodes(
        [{"resourceSpans": [{"scopeSpans": [{"spans": deepcopy(spans)}]}]}],
        conversation_id="12",
        on_original=collector,
        complete=complete,
    )
    return collector


def _tool(name, **extra):
    attrs = {
        "nexent.parent_record_id": "root",
        "tool.name": "lookup",
        "input.value": '{"query":"sensitive"}',
        "output.value": "private body",
        **extra,
    }
    return _span(name, "TOOL", **attrs)


def test_repeated_tool_keeps_real_attempts_not_duplicate_exports():
    first = _tool("first")
    rows = _collect(_span("root", "AGENT"), first, first, _tool("retry")).rows
    assert [r["node_id"] for r in rows] == ["root", "first", "retry"]
    assert rows[1]["same_target"] is None
    assert rows[2]["same_target"] is True
    assert rows[2]["parameters_changed"] is False and rows[2]["result_changed"] is False
    assert rows[2]["agent_version_no"] == 7 and rows[2]["step_order"] == 2
    assert "sensitive" not in str(rows) and "private body" not in str(rows)


def test_unknown_comparison_and_subagent_version_do_not_inherit_root():
    rows = _collect(
        _span("root", "AGENT"),
        _span("child", "AGENT", **{"agent.id": "48", "nexent.parent_record_id": "root"}),
        _tool("s1", **{"nexent.parent_record_id": "child", "output.truncated": True}),
        _tool("s2", **{"nexent.parent_record_id": "child"}),
    ).rows
    assert rows[-1]["agent_id"] == 48 and rows[-1]["agent_version_no"] is None
    assert rows[-1]["result_changed"] is None and rows[-1]["same_target"] is True
    assert not rows[-2]["evidence_complete"]


@pytest.mark.parametrize("overrides", [{"nexent.trajectory_id": "wrong"}, {"tool.name": "x" * 513}])
def test_invalid_metadata_cannot_publish_or_break_the_execution_summary(overrides):
    collector = _collect(_span("root", "AGENT"), _tool("tool", **overrides))
    assert collector.rows is None


def test_search_target_uses_actual_tool_owner_and_does_not_guess_a_conflicting_version():
    nodes, root, _ = build_nodes(
        [
            {
                "resourceSpans": [
                    {
                        "scopeSpans": [
                            {
                                "spans": [
                                    _span("root", "AGENT"),
                                    _tool("first"),
                                    _span("child", "AGENT", **{"agent.id": "48", "nexent.parent_record_id": "root"}),
                                    _tool("last", **{"nexent.parent_record_id": "child"}),
                                ]
                            }
                        ]
                    }
                ]
            }
        ],
        conversation_id="12",
    )
    by_id = {node["id"]: node for node in nodes}
    assert search_target(by_id["root"], root, RUN) is None
    assert search_target(by_id["first"], root, RUN) == {"agent_id": "42", "agent_version_no": 7, "tool_name": "lookup"}
    assert search_target(by_id["last"], root, RUN) == {
        "agent_id": "48",
        "agent_version_no": None,
        "tool_name": "lookup",
    }
    by_id["first"]["_facts"]["agent_version_no"] = 8
    assert search_target(by_id["first"], root, RUN)["agent_version_no"] is None
    by_id["first"]["_facts"]["agent_id"] = "99"
    assert search_target(by_id["first"], root, RUN) is None


@pytest.mark.parametrize("raw", ["/private/note.md", "https://example.test/?token=private", "Bearer private"])
def test_metadata_cannot_retain_a_path_url_or_authorization_value(raw, caplog):
    collector = _collect(_span("root", "AGENT"), _tool("tool", **{"nexent.skill.id": raw}))
    assert collector.rows is None and raw not in caplog.text


def test_queue_is_bounded_without_dropping_or_replacing_an_inflight_execution():
    worker = StepIndexWorker(None, None)
    run = {**RUN, "publication_no": 1, "confirmed_sha256": "a" * 64}
    worker.submit(None, run, [{}] * 8192)
    worker.submit(None, run, [])
    worker.submit(None, {**run, "trajectory_id": "another"}, [{}])
    assert len(worker._pending) == 1 and worker._count == 8192 and worker._keys == {"t"}
    worker.request_stop()
    worker.submit(None, {**run, "trajectory_id": "stopping"}, [])
    assert worker._keys == {"t"}


def test_partial_capture_is_not_complete_evidence():
    collector = _collect(_span("root", "AGENT"), _tool("tool"), complete=False)
    assert collector.rows and not any(r["evidence_complete"] for r in collector.rows)
