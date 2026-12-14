# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from contracts.conversation import OpinionRequest
from contracts.errors.exceptions import AppException
from contracts.trajectory import RecordsQuery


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
    for change in ({"review": None}, {"label": {"answer": "  "}}, {"inputs": {"query": ""}}):
        with pytest.raises(ValidationError):
            TraceImport(cases=[{**case, **change}], evaluation_set_id=23)
    with pytest.raises(ValidationError):
        TraceImport(cases=[case], new_set_name="Monthly", evaluation_set_id=1)
