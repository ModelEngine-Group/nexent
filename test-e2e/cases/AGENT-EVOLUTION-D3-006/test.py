# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest

from nexent.monitor.trajectory import reader as trajectory_reader
from nexent.monitor.trajectory.reader import PREVIEW_BYTES, JSONReader
from management.services.conversation.reply_trace import project_execution
from management.services.evolution import trace_agent
from ops.services.trajectory import nodes as ops
from ops.services.trajectory.primitives import Budget

pytestmark = [pytest.mark.case_id("AGENT-EVOLUTION-D3-006"), pytest.mark.stage("D3")]


def span(sid, **extra):
    attrs = {"nexent.trajectory_id": "run", "nexent.record_id": sid,
             "openinference.span.kind": "AGENT" if sid == "root" else "TOOL", **extra}
    if sid != "root":
        attrs.update({"nexent.parent_record_id": "root", "tool.name": "lookup"})
    return dict(traceId="a" * 32, spanId=sid.ljust(16, "0"), name=sid, startTimeUnixNano="1", endTimeUnixNano="2",
                attributes=[dict(key=k, value={"boolValue" if isinstance(v, bool) else "stringValue": v})
                            for k, v in attrs.items()])


def read_both(path, first, retry, monkeypatch, core, *, fragmented=False):
    second_export = [first, retry]
    if fragmented:
        fragment = span("fragment", **{"nexent.span.role": "fragment", "nexent.owner_span_id": retry["spanId"]})
        attribute = next(a for a in retry["attributes"] if a["key"] == "input.value")
        retry["attributes"].remove(attribute)
        fragment["events"] = [{"attributes": [
            {"key": "nexent.snapshot_mode", "value": {"stringValue": "replace"}}, attribute,
        ]}]
        second_export.append(fragment)

    raw = b"".join(json.dumps({"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}).encode() + b"\n"
                   for spans in ([span("root", **{"nexent.trajectory.root": True}), first], second_export))
    path.write_bytes(raw)
    if not hasattr(os, "pread"):
        # Windows lacks positional reads. Use an independent handle only for this fixture.
        def pread(_fd, size, offset):
            with path.open("rb") as handle:
                handle.seek(offset)
                return handle.read(size)

        monkeypatch.setattr(trajectory_reader, "os", SimpleNamespace(pread=pread))

    facts = {}
    parse_nodes = ops.parse_nodes

    def before_folding(*args, **kwargs):
        parsed = parse_nodes(*args, **kwargs)
        facts.update({n["id"]: dict(n["_facts"]) for n in parsed[0].values()})
        return parsed

    monkeypatch.setattr(ops, "parse_nodes", before_folding)
    with path.open("rb") as stream:
        fd, size = stream.fileno(), len(raw)
        budget = Budget()
        budget.check(size=size)
        display, _, _ = ops.build_nodes(
            JSONReader(fd, size, check=budget.check).requests(), conversation_id="1", complete=True,
            check=budget.check, defer_previews=True, archived_bodies=True, run_core_type=core,
        )
        nodes, complete = project_execution(
            JSONReader(fd, size).requests(), "run", complete=True, archived_bodies=True, fd=fd,
        )
    assert complete and len(nodes) == len(facts) == 3
    # Include optional facts even if one side omitted them on every node.
    keys = {"same_target", "parameters_changed", "result_changed", "recovered_by"}
    keys.update(k for values in facts.values() for k in values)
    for node in nodes:
        assert facts[node["node_id"]] == {k: node[k] for k in keys if k in node}
    assert path.read_bytes() == raw
    return display, nodes, raw


@pytest.mark.parametrize(("scenario", "change"), [
    ("different-target", {"query": "other"}),
    ("next-page", {"page": 2}),
    ("next-batch", {"batch_id": 2}),
    ("corrected-arguments", {"limit": 3}),
    ("incomplete-preview", {"page": 2}),
])
def test_diagnosis_archive_boundaries(monkeypatch, scenario, change):
    rejected = scenario == "corrected-arguments"
    incomplete = scenario == "incomplete-preview"
    params = {"query": "q" * (PREVIEW_BYTES if incomplete else 1), "page": 1, "batch_id": 1}
    if rejected:
        first = span("first", **{
            "openinference.span.kind": "CHAIN", "nexent.node.kind": "phase", "nexent.business_status": "failed",
            "nexent.logical_request_id": "r1", "nexent.diagnostic_code": "arguments_required",
        })
        first["name"] = "jiuwen.tool_arguments.rejected"
    else:
        first = span("first", **{"nexent.tool.result.is_error": True, "input.value": json.dumps(params)})
    retry = span("retry", **{"input.value": json.dumps({**params, **change}), "output.value": "found"})
    with TemporaryDirectory() as folder:
        _, nodes, _ = read_both(Path(folder) / "archive.jsonl", first, retry, monkeypatch, "jiuwen")
    assert nodes[1]["business_status"] == ("rejected" if rejected else "failed")
    assert nodes[2]["dispatched"] and nodes[2]["business_status"] == "completed"
    if rejected:
        assert not nodes[1]["dispatched"] and nodes[1]["recovered_by"] == "retry"
    else:
        assert nodes[2]["same_target"] is (None if incomplete else False)
        assert "recovered_by" not in nodes[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("fragmented", [False, True])
async def test_diagnosis_archive(monkeypatch, fragmented):
    first = span("first", **{"nexent.tool.result.is_error": True, "input.value": '{"kwargs":{"query":"q"}}',
                              "output.value": '{"api_key":"private","code":500}'})
    retry = span("retry", **{"input.value": '{"query":"q","limit":3}', "output.value": "found"})
    with TemporaryDirectory() as folder:
        path = Path(folder) / "archive.jsonl"
        display, nodes, raw = read_both(path, first, retry, monkeypatch, "smolagents", fragmented=fragmented)
        assert display[0]["business_tool_call_count"] == 2
        business = [n["_facts"] for n in display if n.get("_facts", {}).get("dispatched")]
        assert [n["node_id"] for n in business] == ["first", "retry"]
        assert nodes[1]["business_status"] == "failed" and nodes[1]["recovered_by"] == "retry"
        assert nodes[2]["same_target"] and nodes[2]["parameters_changed"] and nodes[2]["result_changed"]
        seen = []

        async def provider(user, tenant, facts):
            seen.append(facts)
            assert "private" not in json.dumps(facts)
            if len(seen) == 1:
                return {"inspect": ["E2"]}
            assert set(facts["inspected"]) == {"E2"} and "500" in facts["inspected"]["E2"]["output"]
            if fragmented and len(seen) == 2:
                return {"status": "findings", "findings": []}
            if fragmented:
                assert facts["repair"] == "inconsistent_conclusion"
                assert facts["final_answer_required"]
            return {"status": "findings", "findings": [
                dict(evidence=["E2"], counterevidence=["E3"], phenomenon="error", cause="upstream",
                     alternative="transient", impact="recovered", expected="response", verification="compare results"),
            ]}

        monkeypatch.setattr(trace_agent, "_ask", provider)
        record = dict(source={"conversation_id": 1}, segments=[dict(complete=True)], nodes=nodes)
        result = await trace_agent.analyze_trace(record, "ops", "tenant", "", "auto")
        assert result["model_calls"] == len(seen) == (3 if fragmented else 2)
        assert result["statistics"]["tool_calls"] == 2
        assert result["findings"][0]["evidence"][0]["node_id"] == "first"
        assert result["findings"][0]["counterevidence"][0]["node_id"] == "retry"
        assert path.read_bytes() == raw
    assert not path.exists()
