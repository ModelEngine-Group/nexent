# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Hierarchy and complete-subtree metric arithmetic, isolated from file I/O."""

import json

import pytest

from infrastructure.trace.trajectory_io import TrajectoryCorrupt
from infrastructure.trace.trajectory_reader import Text
from ops.services.trajectory.nodes import build_nodes

TRACE = "a" * 32


def span(identity, parent=None, kind="AGENT", **attrs):
    attrs = {"nexent.record_id": identity, "openinference.span.kind": kind, **attrs}
    if parent:
        attrs["nexent.parent_record_id"] = parent
    return {
        "traceId": TRACE,
        "spanId": identity.ljust(16, "0"),
        "name": identity,
        "startTimeUnixNano": "1000000000",
        "endTimeUnixNano": "1020000000",
        "attributes": [
            {"key": k, "value": {"stringValue": v}} for k, v in attrs.items()
        ],
    }


def request(*spans):
    return [{"resourceSpans": [{"scopeSpans": [{"spans": list(spans)}]}]}]


@pytest.mark.parametrize(("manifest", "recorded", "expected"), [
    ("jiuwen", "smolagents", "jiuwen"), (None, "jiuwen", "jiuwen"), ([], "invalid", None),
])
def test_execution_core_is_scoped_to_the_agent(manifest, recorded, expected):
    nodes, _, _ = build_nodes(
        request(span("root", **{"nexent.core_type": recorded}), span("child", "root"),
                span("other", "root", **{"nexent.core_type": "smolagents"})),
        conversation_id="123", run_core_type=manifest,
    )
    assert [node["attributes"].get("nexent.core_type") for node in nodes] == [expected, None, "smolagents"]


@pytest.mark.parametrize("origin", ["attribute", "status", "event"])
def test_historical_root_recovers_explicit_timeout_without_raw_message(origin):
    message = "Error in agent_run_thread: MCP connection timed out after 10 seconds"
    root = span("root", **{"nexent.business_status": "failed", "agent.language": "zh"})
    root["status"] = {"code": 2, "message": "private-value"}
    field = {"key": "error.message", "value": {"stringValue": message}}
    if origin == "attribute":
        root["attributes"].append(field)
    elif origin == "event":
        root["events"] = [{"name": "agent.run.error", "attributes": [field]}]
    else:
        root["status"]["message"] = message
    nodes, _, _ = build_nodes(request(root), conversation_id="123")
    node, = nodes
    assert "MCP" in node["failure_reason"] and "连接超时" in node["failure_reason"]
    assert "private-value" not in str(node)
    assert node["model_call_count"] == node["tool_call_count"] == 0


def test_agent_failure_is_not_inferred_from_duration_or_raw_exception():
    root = span("root", **{"nexent.business_status": "failed", "error.message": "private-value",
                           "error.type": "ValueError", "nexent.duration_ms": "10060"})
    nodes, _, _ = build_nodes(request(root), conversation_id="123")
    assert "failure_reason" not in nodes[0]


def test_failed_model_keeps_safe_reason_and_partial_output():
    failed = span(
        "failed", "root", "LLM",
        **{
            "nexent.business_status": "failed",
            "nexent.error": json.dumps({
                "safe_message": "The model request timed out.",
                "category": "MODEL_TIMEOUT",
                "raw": "private provider response",
            }),
            "nexent.provider.response.format": "openai_chat",
            "nexent.provider.response.value": '{"choices":[{"delta":{"content":"partial"}}]}',
        },
    )
    failed["status"] = {"code": 2, "message": "MODEL_TIMEOUT"}
    retried = span("retried", "root", "LLM", **{"nexent.business_status": "completed"})
    nodes, _, _ = build_nodes(request(span("root"), failed, retried), conversation_id="123")
    indexed = {node["id"]: node for node in nodes}
    assert indexed["failed"]["failure_reason"] == "The model request timed out."
    assert '"content":"partial"' in indexed["failed"]["_bodies"]["output"]
    assert "failure_reason" not in indexed["retried"]


@pytest.mark.parametrize(("status", "diagnostic", "expected"), [
    ("failed", "First turn preparation failed (model_capacity_not_configured)",
     "First turn preparation failed (model_capacity_not_configured)"),
    ("failed", None, None),
    ("failed", "  ", None),
    ("completed", "unused diagnostic", None),
    ("cancelled", "unused diagnostic", None),
])
def test_agent_exposes_only_recorded_preparation_failure(status, diagnostic, expected):
    attrs = {"nexent.business_status": status, "error.message": "private setup details"}
    if diagnostic is not None:
        attrs["nexent.preparation.failure_reason"] = diagnostic
    root = span("root", **attrs)
    root["status"] = {"code": 2, "message": "private exception text"}
    nodes, _, _ = build_nodes(request(root), conversation_id="123")
    assert len(nodes) == 1
    assert nodes[0].get("failure_reason") == expected


@pytest.mark.parametrize(("error", "expected"), [
    ('{"category":"model_timeout"}', "model_timeout"),
    ('{"diagnostic_code":"MODEL_RESPONSE_INCOMPLETE","category":"MODEL_PROTOCOL_ERROR"}',
     "MODEL_RESPONSE_INCOMPLETE"),
    ("invalid json", "MODEL_PROTOCOL_ERROR"),
    ("[]", "MODEL_PROTOCOL_ERROR"),
    (None, "MODEL_PROTOCOL_ERROR"),
    ("truncated", "MODEL_PROTOCOL_ERROR"),
])
def test_failed_model_falls_back_to_recorded_diagnostic_or_status(error, expected):
    if error == "truncated":
        preview = '{"safe_message":"misleading prefix"}'
        error = Text(preview, start=0, end=128, byte_count=128, char_count=128)
    model = span("model", "root", "LLM", **{"nexent.error": error})
    model["status"] = {"code": "STATUS_CODE_ERROR", "message": "MODEL_PROTOCOL_ERROR"}
    nodes, _, _ = build_nodes(request(span("root"), model), conversation_id="123")
    assert next(node for node in nodes if node["id"] == "model")["failure_reason"] == expected


@pytest.mark.parametrize(("attrs", "expected"), [
    ({"error.message": "  service refused access  ", "error.type": "PermissionError"}, "service refused access"),
    ({"error.message": "", "error.type": "TimeoutError"}, "TimeoutError"),
    ({"error.message": "错" * 1025}, "错" * 1023 + "…"),
    ({}, None),
])
def test_failed_tool_uses_recorded_reason_without_replacing_output(attrs, expected):
    tool = span("tool", "root", "TOOL", **{"output.value": "partial output", **attrs})
    tool["status"] = {"code": 2}
    nodes, _, _ = build_nodes(request(span("root"), tool), conversation_id="123")
    node = next(node for node in nodes if node["id"] == "tool")
    assert node.get("failure_reason") == expected
    assert node["_bodies"]["output"] == "partial output"


def test_tool_success_flag_fallback_and_cancelled_status_precedence():
    tool = span("tool", "root", "TOOL", **{"error.message": "recorded error"})
    tool["attributes"].append({"key": "agent.tool.success", "value": {"boolValue": False}})
    nodes, _, _ = build_nodes(request(span("root"), tool), conversation_id="123")
    node = next(node for node in nodes if node["id"] == "tool")
    assert node["status"] == "failed" and node["failure_reason"] == "recorded error"

    tool["attributes"].append({"key": "nexent.business_status", "value": {"stringValue": "cancelled"}})
    nodes, _, _ = build_nodes(request(span("root"), tool), conversation_id="123")
    node = next(node for node in nodes if node["id"] == "tool")
    assert node["status"] == "cancelled" and "failure_reason" not in node


def test_nested_parallel_metrics_deduplicate_exports():
    model = span(
        "m",
        "sub",
        "LLM",
        **{
            "llm.model_name": "model-a",
            "llm.token_count.prompt": "4",
            "llm.token_count.completion": "2",
            "llm.ttft_ms": "0",
        },
    )
    nodes, root, coverage = build_nodes(
        request(
            span("root"),
            span("sub", "root"),
            model,
            model,
            span("tool", "root", "TOOL"),
        ),
        conversation_id="123",
    )
    nodes = {n["id"]: n for n in nodes}
    assert root == "root" and coverage["complete"]
    assert nodes[root]["display_trace_id"] == "123"
    assert nodes["m"]["display_trace_id"] == "m"
    assert nodes[root]["usage"]["total"] == 6
    assert nodes[root]["model_call_count"] == 1
    assert nodes[root]["tool_call_count"] == 1
    assert nodes[root]["direct_child_count"] == 2
    assert nodes["sub"]["usage"]["total"] == 6
    assert nodes["m"]["duration_ms"] == 20
    assert nodes["m"]["ttft_ms"] == 0
    assert nodes["m"]["throughput"] == 100
    assert nodes["tool"]["usage"] is None and nodes[root]["throughput"] is None


@pytest.mark.parametrize("version, expected", [
    (3, 3), (0, 0), ("0", 0), ("3", 3), (str(2**63 - 1), 2**63 - 1),
    (None, None), (True, None), (-1, None), (1.5, None), ("garbage", None), (str(2**63), None),
])
def test_agent_version_uses_otlp_integer_and_preserves_unknown(version, expected):
    root = span("root")
    if version is not None:
        root["attributes"].append({"key": "agent.version_no", "value": {"intValue": version}})
    root["attributes"].append({"key": "agent.version_name", "value": {"stringValue": "Frozen"}})
    nodes, _, _ = build_nodes(request(root), conversation_id="1")
    assert nodes[0]["agent_version_no"] == expected
    assert nodes[0]["agent_version_name"] == ("Frozen" if expected is not None else None)
    if expected is None:
        assert "nexent.availability.agent_version_no" in nodes[0]["attributes"]


def test_version_is_independent_for_children_and_absent_on_non_agents():
    items = [span("root"), span("child", "root"), span("model", "child", "LLM"), span("tool", "child", "TOOL")]
    for item, version in zip(items, (3, 2, 99, 99)):
        item["attributes"].append({"key": "agent.version_no", "value": {"intValue": str(version)}})
    nodes, _, _ = build_nodes(request(*items), conversation_id="1")
    assert [n["agent_version_no"] for n in nodes] == [3, 2, None, None]


def test_string_attribute_cannot_masquerade_as_integer_version():
    nodes, _, _ = build_nodes(request(span("root", **{"agent.version_no": "3"})), conversation_id="1")
    assert nodes[0]["agent_version_no"] is None


def test_version_name_requires_string_attribute():
    root = span("root")
    root["attributes"].extend([
        {"key": "agent.version_no", "value": {"intValue": "3"}},
        {"key": "agent.version_name", "value": {"intValue": "99"}},
    ])
    nodes, _, _ = build_nodes(request(root), conversation_id="1")
    assert nodes[0]["agent_version_no"] == 3
    assert nodes[0]["agent_version_name"] is None


@pytest.mark.parametrize("ttft", ["-1", "21", "nan", "inf", "unknown"])
def test_unknown_usage_and_invalid_ttft_stay_null(ttft):
    nodes, _, _ = build_nodes(
        request(span("root"), span("m", "root", "LLM", **{"llm.ttft_ms": ttft})),
        conversation_id="1",
    )
    assert nodes[0]["usage"]["total"] is None
    assert nodes[0]["usage"]["complete"] is False
    assert nodes[1]["ttft_ms"] is None
    assert nodes[1]["throughput"] is None


@pytest.mark.parametrize("generation_rate", [None, "42.5", "0"])
def test_shared_attempt_keeps_provider_total_and_generation_rate(generation_rate):
    attributes = {
        "nexent.model_attempt.outcome": "succeeded",
        "llm.token_count.prompt": "0",
        "llm.token_count.completion": "2",
    }
    if generation_rate is not None:
        attributes["llm.generation_rate"] = generation_rate
    nodes, _, _ = build_nodes(request(span("root"), span("m", "root", "LLM", **attributes)), conversation_id="1")

    assert nodes[1]["usage"] == {"input": 0, "output": 2, "total": None, "complete": False}
    assert nodes[1]["throughput"] == (float(generation_rate) if generation_rate is not None else None)


@pytest.mark.parametrize(("missing_field", "expected_input", "expected_output"), [
    (None, 13_000, 610),
    ("llm.token_count.prompt", None, 610),
    ("llm.token_count.completion", 13_000, None),
])
def test_agent_keeps_reported_total_when_model_breakdown_is_partial(missing_field, expected_input, expected_output):
    first = {"llm.token_count.prompt": "7000", "llm.token_count.completion": "600", "llm.token_count.total": "7600"}
    second = {"llm.token_count.prompt": "6000", "llm.token_count.completion": "10", "llm.token_count.total": "6010"}
    second.pop(missing_field, None)
    nodes, _, coverage = build_nodes(request(
        span("root"), span("first", "root", "LLM", **first), span("child", "root"),
        span("second", "child", "LLM", **second),
    ), conversation_id="1")

    root = next(node for node in nodes if node["id"] == "root")
    usage = root["usage"]
    assert coverage["complete"] and root["model_call_count"] == 2
    assert (usage["input"], usage["output"]) == (expected_input, expected_output)
    assert usage["known"]["total"] == usage["total"] == 13_610
    assert usage["complete"] is (missing_field is None)


def test_invocation_association_is_preserved_in_node_details():
    nodes, _, _ = build_nodes(
        request(
            span("root", **{"nexent.invocation_id": "root-call"}),
            span(
                "child",
                "root",
                **{
                    "nexent.invocation_id": "child-call",
                    "nexent.parent_invocation_id": "root-call",
                },
            ),
            span("tool", "child", "TOOL", **{"nexent.invocation_id": "child-call"}),
        ),
        conversation_id="1",
    )
    assert nodes[0]["attributes"]["nexent.invocation_id"] == "root-call"
    assert nodes[1]["attributes"]["nexent.parent_invocation_id"] == "root-call"
    assert nodes[2]["attributes"]["nexent.invocation_id"] == "child-call"


def test_missing_parent_and_cycle_are_explicit():
    nodes, _, coverage = build_nodes(request(span("root", "lost")), conversation_id="1")
    assert not coverage["complete"] and nodes[0]["attributes"]["missing_parent"]
    with pytest.raises(TrajectoryCorrupt):
        build_nodes(
            request(span("root", "sub"), span("sub", "root")), conversation_id="1"
        )


def test_technical_chain_is_collapsed_without_duplicate_call_counts():
    nodes, root, coverage = build_nodes(
        request(
            span("root"), span("chain", "root", "CHAIN"), span("model", "chain", "LLM")
        ),
        conversation_id="1",
    )
    assert len(nodes) == 2 and root == "root" and coverage["complete"]
    assert nodes[1]["parent_id"] == "root"
    assert nodes[0]["model_call_count"] == 1 and nodes[0]["direct_child_count"] == 1


def test_nanosecond_subtraction_precedes_float_conversion():
    record = span("root")
    record["startTimeUnixNano"] = "1794272400123456789"
    record["endTimeUnixNano"] = "1794272400143456789"
    nodes, _, _ = build_nodes(request(record), conversation_id="1")
    assert nodes[0]["duration_ms"] == 20


@pytest.mark.parametrize("wall_end", ["1020000000", "500000000"])
def test_observed_monotonic_duration_drives_ttft_and_throughput(wall_end):
    model = span(
        "model",
        "root",
        "LLM",
        **{
            "nexent.duration_ms": "200",
            "llm.ttft_ms": "100",
            "llm.token_count.completion": "10",
        },
    )
    model["endTimeUnixNano"] = wall_end
    nodes, _, _ = build_nodes(request(span("root"), model), conversation_id="1")
    assert nodes[1]["duration_ms"] == 200
    assert nodes[1]["ttft_ms"] == 100
    assert nodes[1]["throughput"] == 50
    assert nodes[1]["finished_at"] is not None


@pytest.mark.parametrize("duration", ["-1", "NaN", "Infinity", "unknown", True])
def test_explicit_invalid_duration_does_not_fall_back_to_wall_clock(duration):
    model = span(
        "model",
        "root",
        "LLM",
        **{
            "nexent.duration_ms": duration,
            "llm.ttft_ms": "0",
            "llm.token_count.completion": "10",
        },
    )
    nodes, _, _ = build_nodes(request(span("root"), model), conversation_id="1")
    assert nodes[1]["duration_ms"] is None
    assert nodes[1]["ttft_ms"] is None
    assert nodes[1]["throughput"] is None


@pytest.mark.parametrize("duration", [None, "200"])
def test_explicit_unavailable_duration_does_not_fall_back_to_wall_clock(duration):
    attributes = {"nexent.availability.duration_ms": "not_captured"}
    if duration is not None:
        attributes["nexent.duration_ms"] = duration
    record = span("root", **attributes)
    nodes, _, _ = build_nodes(request(record), conversation_id="1")
    assert nodes[0]["duration_ms"] is None


def test_measured_zero_duration_remains_distinct_from_unknown():
    model = span(
        "model",
        "root",
        "LLM",
        **{
            "nexent.duration_ms": "0",
            "llm.ttft_ms": "0",
            "llm.token_count.completion": "0",
        },
    )
    nodes, _, _ = build_nodes(request(span("root"), model), conversation_id="1")
    assert nodes[1]["duration_ms"] == 0
    assert nodes[1]["ttft_ms"] == 0
    assert nodes[1]["throughput"] is None


def test_unfinished_operation_has_no_terminal_duration():
    record = span("root", **{"nexent.duration_ms": "200"})
    record["endTimeUnixNano"] = None
    nodes, _, _ = build_nodes(request(record), conversation_id="1")
    assert nodes[0]["duration_ms"] is None
    assert nodes[0]["status"] == "interrupted"


def test_unclassified_transport_span_is_not_an_agent_call():
    technical = span("http", "root", "")
    nodes, root, coverage = build_nodes(
        request(span("root"), technical, span("model", "http", "LLM")),
        conversation_id="1",
    )
    assert root == "root" and coverage["complete"]
    assert [n["id"] for n in nodes] == ["root", "model"]
    assert nodes[1]["parent_id"] == "root" and nodes[0]["direct_child_count"] == 1


def test_inherited_agent_name_does_not_replace_model_or_tool_name():
    nodes, _, _ = build_nodes(
        request(
            span("root", **{"agent.name": "Report Agent"}),
            span(
                "m",
                "root",
                "LLM",
                **{"agent.name": "Report Agent", "llm.model_name": "deepseek"},
            ),
            span(
                "t",
                "root",
                "TOOL",
                **{"agent.name": "Report Agent", "tool.name": "search"},
            ),
        ),
        conversation_id="1",
    )
    assert [node["name"] for node in nodes] == ["Report Agent", "deepseek", "search"]


@pytest.mark.parametrize("defer_previews", [False, True])
def test_duplicate_large_bodies_compare_full_content_not_preview(tmp_path, defer_previews):
    import json
    import os

    from infrastructure.trace.trajectory_reader import JSONReader

    def parsed_requests(*records):
        path = tmp_path / "duplicate.otlp.jsonl"
        path.write_text(json.dumps(request(*records)[0]))
        fd = os.open(path, os.O_RDONLY)
        try:
            return list(JSONReader(fd, path.stat().st_size).requests())
        finally:
            os.close(fd)

    first = span("root", **{"output.value": "a" * 20_000 + "original"})
    repeated = span("root", **{"output.value": "a" * 20_000 + "original"})
    changed = span("root", **{"output.value": "a" * 20_000 + "modified"})
    nodes, _, _ = build_nodes(
        parsed_requests(first, repeated), conversation_id="1", defer_previews=defer_previews
    )
    assert len(nodes) == 1
    with pytest.raises(TrajectoryCorrupt, match="Conflicting duplicate"):
        build_nodes(
            parsed_requests(first, changed), conversation_id="1", defer_previews=defer_previews
        )


@pytest.mark.parametrize(
    "dropped", ["droppedAttributesCount", "droppedEventsCount", "droppedLinksCount"]
)
def test_dropped_otlp_facts_make_subtree_metrics_partial(dropped):
    record = span("root")
    record[dropped] = 1
    model = span("m", "root", "LLM", **{
        "llm.token_count.prompt": "13000", "llm.token_count.completion": "610", "llm.token_count.total": "13610",
    })
    nodes, _, coverage = build_nodes(request(record, model), conversation_id="1")
    assert not coverage["complete"] and coverage["capture_gap"]
    assert nodes[1]["usage"]["complete"]
    assert nodes[0]["model_call_count"] is None and not nodes[0]["usage"]["complete"]
    assert nodes[0]["usage"]["total"] is None and nodes[0]["usage"]["known"]["total"] == 13_610


@pytest.mark.parametrize("run_id", ["a" * 32, "not-an-id", "a" * 32 + "\n", None])
def test_preparation_failure_only_exposes_valid_run_id(run_id):
    attrs = {"nexent.business_status": "failed", "nexent.preparation.failure_reason": "First turn preparation failed"}
    if run_id is not None:
        attrs["nexent.agent_run_id"] = run_id
    nodes, _, _ = build_nodes(request(span("root", **attrs)), conversation_id="30")
    assert nodes[0]["attributes"].get("nexent.agent_run_id") == (run_id if run_id == "a" * 32 else None)
