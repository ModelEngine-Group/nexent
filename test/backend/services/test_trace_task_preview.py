# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Task previews retain provenance but never import shared cases."""

from unittest.mock import ANY
from uuid import uuid4

import pytest
from pydantic import ValidationError

from contracts.reply_trace import TracePreview
from management.services.evaluation import trace_cases


def test_independent_preview_is_task_only(mocker):
    source = {"conversation_id": 31, "trajectory_id": str(uuid4())}
    for fields in ({}, {"purpose": "task", "evaluation_set_id": 2}):
        with pytest.raises(ValidationError):
            TracePreview(sources=[source], **fields)
    mocker.patch.object(trace_cases, "get_db_session")
    mocker.patch.object(trace_cases, "_permissions", return_value=["OPS"])
    resolve = mocker.patch.object(trace_cases, "resolve_execution", return_value={
        "source": source, "executions": [source["trajectory_id"]], "agent_id": 3, "agent_version_no": 0,
    })
    read = mocker.patch.object(trace_cases, "read_segments", return_value=[
        {"root": True, "input": "replay me", "output": "reference only"}
    ])
    shared = mocker.patch.object(trace_cases, "target_cases")
    preview = TracePreview(sources=[source, source], purpose="task")
    draft, = trace_cases.preview_cases(preview, "u", "tenant")["drafts"]
    assert draft["source"] == source and draft["inputs"]["query"] == "replay me"
    assert draft["label"]["answer"] == "" and draft["answer"] == "reference only"
    assert "turn_order" not in draft and "session_id" not in draft
    resolve.assert_called_once_with(ANY, source, "tenant")
    read.return_value = [{"root": True, "input": None, "output": None}]
    partial, = trace_cases.preview_cases(preview, "u", "tenant")["drafts"]
    assert partial["inputs"]["query"] == "" and "query" in partial["missing"]
    shared.assert_not_called()


def test_revoked_attachment_is_never_returned(mocker):
    source = dict(conversation_id=31, assistant_message_id=4, reply_revision=1, feedback_revision=0)
    mocker.patch.object(trace_cases, "get_db_session")
    mocker.patch.object(trace_cases, "_permissions", return_value=["OPS"])
    mocker.patch.object(trace_cases, "resolve_source", return_value={
        "question": "question", "minio_files": [{"object_name": "attachments/private"}],
    })
    mocker.patch.object(trace_cases, "read_segments")
    mocker.patch.object(trace_cases, "validate_attachment_references", side_effect=PermissionError)
    result = trace_cases.preview_cases(TracePreview(sources=[source], purpose="task"), "u", "tenant")
    assert result == {"drafts": [], "missing": [{"source": source, "reason": "attachment_unavailable"}]}


def test_task_context_is_private_and_bounded():
    from contracts.reply_trace import TraceInputs
    from management.services.evolution.preflight import TaskCase

    fields = dict(inputs={"query": "why", "context": "first question"}, label={"answer": "reviewed"},
                  is_target=True, review="human_verified")
    assert TaskCase(**fields).inputs.context == "first question"
    with pytest.raises(ValidationError):
        TraceInputs(**fields["inputs"])
    with pytest.raises(ValidationError):
        TaskCase(**dict(fields, inputs={"query": "why", "context": "x" * 12001}))
