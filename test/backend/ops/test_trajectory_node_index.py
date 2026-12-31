# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compare disk-backed projections with the original in-memory tree."""

from threading import BoundedSemaphore

import pytest

from nexent.monitor.trajectory.io import TrajectoryCorrupt
from ops.services.trajectory import span_index
from ops.services.trajectory.node_index import SnapshotIndex
from ops.services.trajectory.nodes import build_nodes
from ops.services.trajectory.primitives import QueryError


def _span(identity, kind, parent=None, *, name=None, start=10, end=90, **fields):
    attributes = {"nexent.record_id": identity, "openinference.span.kind": kind, **fields}
    if kind == "PHASE":
        attributes["nexent.node.kind"] = "phase"
    return {
        "traceId": "a" * 32,
        "spanId": identity,
        "parentSpanId": parent or "",
        "name": name or identity,
        "startTimeUnixNano": str(1_000_000_000 + start * 1_000_000),
        "endTimeUnixNano": str(1_000_000_000 + end * 1_000_000),
        "attributes": [{"key": k, "value": {"stringValue": v}} for k, v in attributes.items()],
    }


def _project(spans, *, compact):
    return build_nodes(
        [{"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}],
        conversation_id="123", run_core_type="jiuwen", compact=compact,
    )


@pytest.mark.parametrize("reverse", [False, True])
def test_disk_and_memory_projections_agree_on_grouping_diagnostics_and_aggregates(monkeypatch, reverse):
    monkeypatch.setattr(span_index, "MEMORY_SPANS", 1)
    spans = [
        _span("root", "AGENT", name="agent.run", start=0, end=100, **{
            "nexent.business_status": "failed", "nexent.terminal.error_category": "INVALID_TOOL_ARGUMENTS",
            "nexent.terminal.request_id": "r", "nexent.terminal.diagnostic_code": "arguments_required",
        }),
        _span("build", "PHASE", "root", name="agent.runtime.prepare", start=1, end=9),
        _span("init", "PHASE", "build", name="agent.sandbox.initialize", start=2, end=7),
        _span("warm", "PHASE", "init", name="agent.sandbox.warmup", start=3, end=6),
        _span("context", "CHAIN", "root", name="context.assemble", start=1, end=9),
        _span("model", "LLM", "context", name="model.attempt", **{
            "nexent.logical_request_id": "r", "llm.token_count.total": "21",
        }),
        _span("rejected", "PHASE", "root", name="agent.tool_arguments.rejected", **{
            "nexent.business_status": "failed", "nexent.logical_request_id": "r",
            "nexent.diagnostic_code": "arguments_required", "tool.name": "tool",
        }),
        _span("wrapper", "TOOL", "root", name="python_interpreter", **{"output.value": "result"}),
        _span("code", "PHASE", "wrapper", name="code.execute"),
    ]
    if reverse:
        spans.reverse()
    expected, root, coverage = _project(spans, compact=False)
    actual, actual_root, actual_coverage = _project(spans, compact=True)
    assert isinstance(actual, SnapshotIndex) and actual_root == root and actual_coverage == coverage
    assert {node["id"] for node in actual} == {node["id"] for node in expected}
    for node in expected:
        restored = actual.by_id(node["id"])
        assert {key: restored[key] for key in node} == node
    assert actual.by_id("code")["_bodies"]["output"] == "result"
    assert actual.by_id("model")["tool_argument_rejection"]["tool_name"] == "tool"
    assert actual.by_id("root")["usage"]["known"]["total"] == 21


def test_spilled_duplicates_orphans_and_cycles(monkeypatch):
    monkeypatch.setattr(span_index, "MEMORY_SPANS", 0)
    leaf = _span("leaf", "LLM", "missing")
    nodes, root, coverage = _project([leaf, leaf], compact=True)
    assert len(nodes) == 1 and root is None and coverage["missing_parent"]
    assert nodes[0]["attributes"]["missing_parent"]
    with pytest.raises(TrajectoryCorrupt, match="Conflicting duplicate"):
        _project([leaf, {**leaf, "name": "another"}], compact=True)
    with pytest.raises(TrajectoryCorrupt, match="cycle"):
        _project([_span("one", "AGENT", "two"), _span("two", "AGENT", "one")], compact=True)


def test_private_index_admission_corruption_and_release(monkeypatch):
    monkeypatch.setattr(span_index, "_OPEN_INDEXES", BoundedSemaphore(1))
    index = span_index.TemporaryIndex()
    with pytest.raises(QueryError, match="query_busy"):
        span_index.TemporaryIndex()
    index.close()
    index.close()
    replacement = span_index.TemporaryIndex()
    replacement.close()
    with pytest.raises(QueryError, match="storage_unavailable"):
        span_index.decode(b"broken")
