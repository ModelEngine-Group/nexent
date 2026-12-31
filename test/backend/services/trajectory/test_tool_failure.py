# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Historical tool failures must not guess a cause from user arguments."""

import pytest

from ops.services.trajectory.nodes import build_nodes
from test.backend.services.trajectory.test_nodes import request, span


@pytest.mark.parametrize("run_id", ["a" * 32, "invalid", "a" * 32 + "\n"])
def test_historical_generic_exception_keeps_only_valid_run_reference(run_id):
    tool = span("list_directory", "root", "TOOL", **{
        "error.type": "Exception", "error.message": "Exception", "nexent.agentos.run_id": run_id,
        "input.value": '{"directory_path":"missing"}',
    })
    tool["status"] = {"code": 2, "message": "Exception"}
    nodes, _, _ = build_nodes(request(span("root"), tool), conversation_id="32")
    assert nodes[1]["status"] == "failed" and "failure_reason" not in nodes[1]
    assert nodes[1]["attributes"].get("nexent.agent_run_id") == (run_id if run_id == "a" * 32 else None)


def test_tool_placeholder_does_not_shadow_a_more_specific_status():
    tool = span("tool", "root", "TOOL", **{"error.message": "Exception", "error.type": "Exception"})
    tool["status"] = {"code": 2, "message": "Directory not found"}
    nodes, _, _ = build_nodes(request(span("root"), tool), conversation_id="32")
    assert nodes[1]["failure_reason"] == "Directory not found"


def test_structured_result_does_not_replace_transport_status_or_output():
    tool = span("lookup", "root", "TOOL", **{"output.value": '{"success":false}'})
    tool["attributes"].append({"key": "nexent.tool.result.is_error", "value": {"boolValue": True}})
    nodes, _, _ = build_nodes(request(span("root"), tool), conversation_id="32")
    assert nodes[1]["attributes"]["nexent.tool.result.is_error"] is True
    assert nodes[1]["status"] == "completed" and "failure_reason" not in nodes[1]
    assert nodes[1]["_bodies"]["output"] == '{"success":false}'
