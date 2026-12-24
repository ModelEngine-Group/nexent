# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from contracts.conversation.messages import OpinionRequest
from contracts.errors.exceptions import AppException
from contracts.system.trajectory import RecordsQuery


def test_old_opinion_keeps_comments_and_explicit_null_clears():
    from management.db.conversation.reply import change_opinion

    reply = SimpleNamespace(opinion_flag="N", opinion_comment="old", reply_revision=2, feedback_revision=1)
    change_opinion(reply, OpinionRequest(message_id=2, opinion="N"), "me")
    assert (reply.opinion_comment, reply.feedback_revision) == ("old", 1)
    change_opinion(reply, OpinionRequest(message_id=2, opinion="N", comment=None), "me")
    assert (reply.opinion_comment, reply.feedback_revision) == (None, 2)
    change_opinion(reply, OpinionRequest(message_id=2, opinion="Y", comment=" new "), "me")
    assert (reply.opinion_comment, reply.feedback_revision) == ("new", 3)
    change_opinion(reply, OpinionRequest(message_id=2, opinion="N"), "me")
    assert (reply.opinion_comment, reply.feedback_revision) == (None, 4)
    change_opinion(reply, OpinionRequest(message_id=2, opinion=None, comment="invalid"), "me")
    assert (reply.opinion_flag, reply.opinion_comment, reply.feedback_revision) == (None, None, 5)
    with pytest.raises(AppException) as error:
        change_opinion(reply, OpinionRequest(message_id=2, opinion="Y", reply_revision=1), "me")
    assert error.value.http_status == 409 and reply.feedback_revision == 5


def test_stale_feedback_cannot_overwrite_a_newer_comment():
    from management.db.conversation.reply import change_opinion

    reply = SimpleNamespace(opinion_flag="N", opinion_comment="new", reply_revision=2, feedback_revision=4)
    with pytest.raises(AppException) as error:
        change_opinion(reply, OpinionRequest(message_id=2, reply_revision=2, feedback_revision=3), "me")
    assert error.value.http_status == 409
    assert (reply.opinion_flag, reply.opinion_comment, reply.feedback_revision) == ("N", "new", 4)


def test_epoch_compare_and_set():
    from management.db.conversation.reply import apply_switch

    c = SimpleNamespace(online_evolution_enabled=False, online_evolution_epoch=0, conversation_id=42)
    assert apply_switch(c, True, 0, "me") == {"conversation_id": 42, "enabled": True, "epoch": 1}
    assert apply_switch(c, True, 0, "me")["epoch"] == 1
    with pytest.raises(AppException) as error:
        apply_switch(c, False, 0, "me")
    assert error.value.http_status == 409
    assert apply_switch(c, False, 1, "me")["epoch"] == 2


@pytest.mark.parametrize("filters", [
    {"agent_version_no": 7}, {"agent_version_no": -1, "agent_id": "2"},
    {"reply_started_from": "2026-12-10T12:00:00"}, {"opinion": "yes"},
    {"reply_started_from": "2026-12-12T00:00:00Z", "reply_started_to": "2026-12-11T00:00:00Z"},
])
def test_invalid_reply_query(filters):
    with pytest.raises(ValidationError):
        RecordsQuery(view="conversation", include_replies=True, **filters)


def test_draft_and_no_comment_remain_filters():
    filters = RecordsQuery(view="conversation", include_replies=True, agent_version_no="0",
                           agent_id="42", opinion="none", has_comment="false").filters
    assert filters["has_comment"] is False and filters["agent_version_no"] == 0
    assert filters["agent_id"] == "42" and filters["opinion"] == "none"
    assert "include_replies" not in RecordsQuery().filters


def test_trace_import_contract():
    from contracts.reply_trace import TraceImport

    source = {"conversation_id": 61, "assistant_message_id": 833, "reply_revision": 1, "feedback_revision": 0}
    case = {"source": source, "inputs": {"query": "q"}, "label": {"answer": "USD 12"}, "review": "human_verified"}
    assert TraceImport(cases=[case], new_set_name="Monthly").cases[0].label.answer == "USD 12"
    pending = {**case, "label": {"answer": "  ", "requirements": [" ", " rule "]}}
    assert TraceImport(cases=[pending], new_set_name="Monthly").cases[0].label.model_dump() == {
        "answer": "", "requirements": ["rule"]}
    for change in ({"review": None}, {"inputs": {"query": ""}}):
        with pytest.raises(ValidationError):
            TraceImport(cases=[{**case, **change}], evaluation_set_id=23)
    with pytest.raises(ValidationError):
        TraceImport(cases=[case], new_set_name="Monthly", evaluation_set_id=1)


def test_shared_execution_facts_before_display_folding():
    from management.services.conversation import reply_trace
    from ops.services.trajectory.nodes import build_nodes
    from test.backend.services.trajectory.test_argument_rejections import model, rejection
    from test.backend.services.trajectory.test_nodes import request, span

    root = span("root", **{"nexent.trajectory.root": True})
    wrapper = span("python_interpreter", "root", "TOOL")
    first = span("a", "python_interpreter", "TOOL", **{
        "tool.name": "lookup", "input.value": '{"query":"q"}', "output.value": "denied",
        "nexent.model.request_id": "r2", "nexent.tool.local_call_id": "a", "nexent.tool.result.is_error": True,
    })
    second = span("b", "root", "TOOL", **{
        "tool.name": "lookup", "input.value": '{"query":"q","limit":3}', "output.value": "ok",
        "nexent.model.request_id": "r2", "nexent.tool.local_call_id": "b",
    })
    data = request(root, model("m", "r1"), rejection("bad", "r1"), wrapper, first, first, second)
    for item in data[0]["resourceSpans"][0]["scopeSpans"][0]["spans"]:
        item["attributes"].append({"key": "nexent.trajectory_id", "value": {"stringValue": "t"}})
    from ops.services.trajectory.step_index import StepCollector

    collector = StepCollector({"trajectory_id": "t", "root_agent_id": "42", "root_agent_version_no": 7})
    display, _, _ = build_nodes(data, conversation_id="1", on_original=collector)
    indexed = {row["node_id"]: row for row in collector.rows}
    assert list(indexed) == ["root", "m", "bad", "a", "b"]
    assert not indexed["bad"]["dispatched"] and indexed["bad"]["step_status"] == "rejected"
    assert indexed["bad"]["tool_name"] == "lookup"
    assert indexed["a"]["step_status"] == "failed" and indexed["a"]["recovered_by"] == "b"
    assert indexed["b"]["parameters_changed"] and indexed["b"]["agent_id"] == 42
    assert all("input" not in row and "output" not in row for row in collector.rows)
    assert display[0]["business_tool_call_count"] == 2
    assert display[-2]["status"] == "completed"
    assert display[-2]["_facts"]["business_status"] == "failed"
    nodes, complete = reply_trace.project_execution(data, "t", complete=True)
    assert complete
    assert [n["node_id"] for n in nodes if n["dispatched"]] == ["a", "b"]
    assert [n["node_id"] for n in nodes if n["rejection"]] == ["bad"]
    assert [n["recovered_by"] for n in nodes if n.get("recovered_by")] == ["b", "b"]
    assert nodes[-1]["parameters_changed"] and nodes[-1]["call_id"] == "b"
    assert nodes[-2]["status"] == "error"
    from nexent.monitor.trajectory.trajectory_nodes import parse_nodes

    original, *_ = parse_nodes(data, conversation_id="1")
    assert len(original) == len(nodes)
    for node in original.values():
        projected = next(n for n in nodes if n["node_id"] == node["id"])
        assert node["_facts"].items() <= projected.items()
    assert not reply_trace.project_execution(data, "t", complete=False)[1]


@pytest.mark.parametrize("next_input", [
    '{"query":"other"}', '{"query":"q","page":2}', '{"kwargs":{"query":"other"}}',
    '{"kwargs":{"query":"q","batch_id":2}}',
])
def test_different_target_or_page_does_not_recover_failure(next_input):
    from nexent.monitor.trajectory.trajectory_nodes import parse_nodes
    from test.backend.services.trajectory.test_nodes import request, span

    data = request(
        span("root", **{"nexent.trajectory.root": True}),
        span("a", "root", "TOOL", **{"tool.name": "lookup", "input.value": '{"kwargs":{"query":"q"}}',
                                     "nexent.tool.result.is_error": True, "output.value": "same",
                                     "output.truncated": True}),
        span("b", "root", "TOOL", **{"tool.name": "lookup", "input.value": next_input, "output.value": "same"}),
    )
    nodes, *_ = parse_nodes(data, conversation_id="1")
    assert "recovered_by" not in nodes["a"]["_facts"]
    assert nodes["b"]["_facts"]["result_changed"] is None


def test_reply_status_is_independent_of_conversation_status():
    filters = RecordsQuery(view="conversation", include_replies=True, status=["success", "cancelled"],
                           reply_status="error", model=["a", "b"]).filters
    assert filters["reply_status"] == "error"
    assert filters["status"] == ["success", "cancelled"] and filters["model"] == ["a", "b"]
    for invalid in ({"view": "conversation", "reply_status": "error"},
                    {"view": "conversation", "include_replies": True, "reply_status": "unknown"},
                    {"view": "execution", "include_replies": True, "reply_status": "success"}):
        with pytest.raises(ValidationError):
            RecordsQuery(**invalid)


@pytest.mark.parametrize("incomplete", [None, "preview", "truncated", "unavailable"])
def test_deferred_recovery_needs_complete_input(incomplete):
    from nexent.monitor.trajectory.trajectory_nodes import parse_nodes
    from nexent.monitor.trajectory.reader import Text
    from test.backend.services.trajectory.test_nodes import request, span

    raw = '{"query":"q"}'
    value = Text(raw, start=10, end=30, byte_count=len(raw), char_count=len(raw) + int(incomplete == "preview"),
                 digest="a" * 64)
    attrs = {"input.value": value, "tool.name": "lookup"}
    if incomplete == "truncated":
        attrs["input.truncated"] = True
    if incomplete == "unavailable":
        attrs["nexent.availability.input"] = "unavailable"
    nodes, *_ = parse_nodes(request(
        span("root", **{"nexent.trajectory.root": True}),
        span("a", "root", "TOOL", **attrs, **{"nexent.tool.result.is_error": True}),
        span("b", "root", "TOOL", **{"tool.name": "lookup", "input.value": raw}),
    ), conversation_id="1", defer_previews=True)
    body = nodes["a"]["_bodies"]["input"]
    assert isinstance(body, Text) and not body
    assert (body.start, body.end, body.digest, body.char_count) == (10, 30, value.digest, value.char_count)
    assert nodes["a"]["_facts"].get("recovered_by") == (None if incomplete else "b")
    assert nodes["b"]["_facts"]["same_target"] is (None if incomplete else True)
