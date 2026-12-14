# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import pytest

from infrastructure.trace.trajectory_reader import Text
from ops.services.trajectory.nodes import build_nodes
from test.backend.services.trajectory.test_nodes import request, span


def model(identity, request_id, status="completed"):
    item = span(identity, "root", "LLM", **{
        "nexent.logical_request_id": request_id, "nexent.business_status": status,
    })
    item["name"] = "model.attempt"
    return item


def rejection(identity, request_id, reason="arguments_required"):
    item = span(identity, "root", "CHAIN", **{
        "nexent.node.kind": "phase", "nexent.business_status": "failed",
        "nexent.logical_request_id": request_id, "nexent.diagnostic_code": reason,
        "tool.name": "lookup", "error.message": "private provider value",
    })
    item["name"] = "jiuwen.tool_arguments.rejected"
    item["attributes"].append({
        "key": "nexent.missing_fields", "value": {"arrayValue": {"values": [{"stringValue": "query"}]}},
    })
    return item


def project(*items):
    nodes, _, _ = build_nodes(request(*items), conversation_id="42")
    return {node["id"]: node for node in nodes}


@pytest.mark.parametrize("status", ["failed", "completed"])
def test_attributes_rejection_to_the_rejected_response_and_only_the_matching_failed_agent(status):
    root = span("root", **{
        "nexent.business_status": status, "nexent.terminal.error_category": "INVALID_TOOL_ARGUMENTS",
        "nexent.terminal.request_id": "request-2", "nexent.terminal.diagnostic_code": "arguments_required",
    })
    nodes = project(
        rejection("rejected2", "request-2"), model("accepted2", "request-2"), root,
        model("transport", "request-2", "failed"), model("other", "request-3"),
        model("accepted1", "request-1"), rejection("rejected1", "request-1", "arguments_invalid_json"),
    )
    expected = {"request_id": "request-2", "reason": "arguments_required",
                "tool_name": "lookup", "missing_fields": ["query"]}
    assert nodes["accepted2"]["status"] == "completed"
    assert nodes["rejected2"]["tool_argument_rejection"] == nodes["accepted2"]["tool_argument_rejection"] == expected
    assert nodes["accepted1"]["tool_argument_rejection"] == {
        "request_id": "request-1", "reason": "arguments_invalid_json", "tool_name": "lookup",
    }
    assert nodes["root"].get("tool_argument_rejection") == (expected if status == "failed" else None)
    assert nodes["root"]["tool_call_count"] == 0 and nodes["root"]["model_call_count"] == 4
    assert "tool_argument_rejection" not in nodes["transport"] and "tool_argument_rejection" not in nodes["other"]


def test_partial_or_ambiguous_evidence_never_marks_an_unrelated_response():
    foreign = model("foreign", "id")
    foreign["traceId"] = "b" * 32
    root = span("root", **{
        "nexent.business_status": "failed", "nexent.terminal.error_category": "INVALID_TOOL_ARGUMENTS",
        "nexent.terminal.request_id": "missing", "nexent.terminal.diagnostic_code": "arguments_invalid_json",
    })
    truncated_id = Text("id", start=0, end=8, byte_count=8, char_count=8)
    nodes = project(
        root, foreign, rejection("phase", "id"), model("a", "id"), model("b", "id"),
        rejection("duplicate1", "another"), rejection("duplicate2", "another"), model("c", "another"),
        model("legacy", "alone"), rejection("truncated", truncated_id),
    )
    assert nodes["root"]["tool_argument_rejection"] == {"request_id": "missing", "reason": "arguments_invalid_json"}
    assert nodes["phase"]["tool_argument_rejection"]["tool_name"] == "lookup"
    for identity in ("a", "b", "c", "foreign", "legacy", "truncated"):
        assert "tool_argument_rejection" not in nodes[identity]


def test_request_id_cannot_link_different_traces_or_expose_unrecognized_errors():
    foreign = model("foreign", "id")
    foreign["traceId"] = "b" * 32
    nodes = project(
        span("root"), rejection("phase", "id"), model("matching", "id"), foreign,
        rejection("invalid", "unknown", reason="private error detail"), model("old", "unknown"),
    )
    assert nodes["matching"]["tool_argument_rejection"] == nodes["phase"]["tool_argument_rejection"]
    for identity in ("foreign", "invalid", "old", "root"):
        assert "tool_argument_rejection" not in nodes[identity]


@pytest.mark.parametrize(("phase_name", "reason"), [
    ("agent.action.rejected", "action_malformed"),
    ("agent.tool_arguments.rejected", "arguments_required"),
])
def test_core_neutral_rejections_link_only_their_own_response(phase_name, reason):
    event = rejection("phase", "request", reason)
    event["name"] = phase_name
    nodes = project(span("root"), model("accepted", "request"), event, model("next", "later"))
    assert nodes["accepted"]["attributes"]["nexent.model.request_id"] == "request"
    assert nodes["accepted"]["tool_argument_rejection"]["reason"] == reason
    assert nodes["accepted"]["status"] == "completed"
    assert nodes["phase"]["status"] == "failed" and "tool_argument_rejection" not in nodes["next"]
    assert nodes["root"]["business_tool_call_count"] == 0


def test_missing_identity_keeps_only_the_local_diagnostic_and_rejects_mixed_categories():
    event = rejection("phase", "id")
    event["attributes"] = [a for a in event["attributes"] if a["key"] != "nexent.logical_request_id"]
    nodes = project(span("root"), model("model", "id"), event, rejection("invalid", "id", "action_malformed"))
    assert nodes["phase"]["tool_argument_rejection"] == {
        "reason": "arguments_required", "tool_name": "lookup", "missing_fields": ["query"],
    }
    assert all("tool_argument_rejection" not in nodes[key] for key in ("model", "invalid", "root"))
