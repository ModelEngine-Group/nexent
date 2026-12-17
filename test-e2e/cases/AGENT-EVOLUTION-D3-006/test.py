# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from tempfile import TemporaryDirectory
from pathlib import Path

import pytest

from management.services.conversation.reply_trace import project_execution
from management.services.evolution import trace_agent
from ops.services.trajectory.nodes import build_nodes

pytestmark = [pytest.mark.case_id("AGENT-EVOLUTION-D3-006"), pytest.mark.stage("D3")]


def span(sid, **extra):
    attrs = {"nexent.trajectory_id": "run", "nexent.record_id": sid,
             "openinference.span.kind": "AGENT" if sid == "root" else "TOOL", **extra}
    if sid != "root":
        attrs.update({"nexent.parent_record_id": "root", "tool.name": "lookup"})
    return dict(traceId="a" * 32, spanId=sid.ljust(16, "0"), name=sid, startTimeUnixNano="1", endTimeUnixNano="2",
                attributes=[dict(key=k, value={"boolValue" if isinstance(v, bool) else "stringValue": v})
                            for k, v in attrs.items()])


@pytest.mark.asyncio
async def test_diagnosis_archive(monkeypatch):
    first = span("first", **{"nexent.tool.result.is_error": True, "output.value": '{"api_key":"private","code":500}'})
    retry = span("retry", **{"output.value": "found"})
    with TemporaryDirectory() as folder:
        path = Path(folder) / "archive.jsonl"
        raw = "".join(json.dumps({"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}) + "\n" for spans in (
            [span("root", **{"nexent.trajectory.root": True}), first], [first, retry],
        ))
        path.write_text(raw, encoding="utf8")

        def requests():
            with path.open(encoding="utf8") as stream:
                yield from map(json.loads, stream)

        display, _, _ = build_nodes(requests(), conversation_id="1")
        nodes, complete = project_execution(requests(), "run", complete=True)
        assert complete and display[0]["business_tool_call_count"] == 2
        business = [n["_facts"] for n in display if n.get("_facts", {}).get("dispatched")]
        assert [n["node_id"] for n in business] == ["first", "retry"]
        for facts, node in zip(business, nodes[1:], strict=True):
            assert facts.items() <= node.items()
        assert nodes[1]["business_status"] == "failed" and nodes[1]["recovered_by"] == "retry"
        seen = []

        async def provider(user, tenant, facts):
            seen.append(facts)
            assert "private" not in json.dumps(facts)
            if len(seen) == 1:
                return {"inspect": ["E2"]}
            assert set(facts["inspected"]) == {"E2"} and "500" in facts["inspected"]["E2"]["output"]
            return {"status": "findings", "findings": [
                dict(evidence=["E2"], counterevidence=["E3"], phenomenon="error", cause="upstream",
                     alternative="transient", impact="recovered", expected="response", verification="compare results"),
            ]}

        monkeypatch.setattr(trace_agent, "_ask", provider)
        record = dict(source={"conversation_id": 1}, segments=[dict(complete=True)], nodes=nodes)
        result = await trace_agent.analyze_trace(record, "ops", "tenant", "", "auto")
        assert result["model_calls"] == len(seen) == 2
        assert result["statistics"]["tool_calls"] == 2
        assert result["findings"][0]["evidence"][0]["node_id"] == "first"
        assert result["findings"][0]["counterevidence"][0]["node_id"] == "retry"
        assert path.read_text(encoding="utf8") == raw
    assert not path.exists()
