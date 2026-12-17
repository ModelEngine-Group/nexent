# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify Management projection of retained AgentOS events."""

from unittest.mock import AsyncMock

import json

import httpx
import pytest
from starlette.responses import StreamingResponse

from agentos.protocol import AgentRunReference
from contracts.conversation import MessageSource
from contracts.errors.exceptions import RuntimeServiceUnavailableError, RuntimeUpstreamError
from infrastructure.agent_output.prepared_projection import _collect_checkpoint
from management.services.agent.prepared import projection as prepared_projection
from infrastructure.agent_output.stream import AssistantMessageProjection

REFERENCE = AgentRunReference(conversation_id=42, run_id="a" * 32)


def test_only_accepted_summary_cards_persist_once_in_conversation_projection():
    projection = AssistantMessageProjection(persist_units=True)
    events = [
        {"status": "accepted", "display_scope": "turn_start", "display_id": "checkpoint:123"},
        {"status": "compacting", "display_scope": "run", "display_id": "recovery:a"},
        {"status": "accepted", "display_scope": "run", "display_id": "recovery:a"},
        {"status": "accepted", "display_scope": "run", "display_id": "recovery:a"},
        {"status": "accepted", "display_in_next_turn": True, "coverage_scope": "current_completed_turn"},
    ]
    for summary in events:
        projection.project(json.dumps({"type": "history_summary", "content": json.dumps(summary)}))

    assert [unit["type"] for unit in projection.units] == ["history_summary_display", "history_summary_display"]
    assert [json.loads(unit["content"])["display_id"] for unit in projection.units] == [
        "checkpoint:123", "recovery:a",
    ]


def test_deferred_summary_receipt_and_next_turn_checkpoint_project_independently():
    projection = AssistantMessageProjection(persist_units=True)
    projection.project(json.dumps({"type": "final_answer", "content": "Previous answer"}))
    deferred = {"status": "deferred"}
    projection.project(json.dumps({"type": "history_summary", "content": json.dumps(deferred)}))
    assert [unit["type"] for unit in projection.units] == ["final_answer", "history_summary_pending"]

    checkpoints = []
    deferred_summary = {"status": "accepted", "display_id": "deferred:4", "display_scope": "turn_start",
                        "covered_through_message_id": 4, "summary": {"markdown": "Prior facts"},
                        "persist_status": "not_configured", "trigger": "deferred_completed_turn"}
    _collect_checkpoint(checkpoints, deferred)
    _collect_checkpoint(checkpoints, {**deferred_summary, "provisional": True})
    _collect_checkpoint(checkpoints, deferred_summary)
    assert checkpoints == [{"covered_through_message_id": 4, "summary": {"markdown": "Prior facts"},
                            "trigger": "deferred_completed_turn"}]


@pytest.mark.parametrize("status", ["accepted", "idle"])
def test_summary_keeps_progress_position_in_persisted_assistant_units(status):
    projection = AssistantMessageProjection(persist_units=True, next_unit_index=4)

    def summary(phase, **fields):
        return projection.project(json.dumps({
            "type": "history_summary",
            "content": json.dumps({"status": phase, "display_scope": "run", "display_id": "recovery:a", **fields}),
        }))[1]["unit_index"]

    progress_index = summary("compacting")
    assert summary("ready") == progress_index
    assert summary("accepted", provisional=True) == progress_index
    assert projection.units == []
    projection.project(json.dumps({"type": "final_answer", "content": "Text already streamed"}))
    assert summary(status) == progress_index

    expected = [("final_answer", 5)]
    if status == "accepted":
        expected.insert(0, ("history_summary_display", 4))
    assert [(unit["type"], unit["unit_index"]) for unit in projection.units] == expected


def event(index, kind, value):
    return f"id: {REFERENCE.run_id}:{index}\nevent: {kind}\ndata: {value}\n\n".encode()


def response(*values):
    async def body():
        for value in values:
            if isinstance(value, Exception):
                raise value
            yield value
    return StreamingResponse(body())


async def test_projection_does_not_commit_after_upstream_expired_receipt(mocker):
    upstream = response(b'{"code":"AGENTOS_CURSOR_UNAVAILABLE"}')
    upstream.status_code = 410
    resume = AsyncMock(return_value=upstream)
    persist = mocker.patch.object(prepared_projection, "run_blocking")
    with pytest.raises(RuntimeUpstreamError) as expired:
        await prepared_projection.resume_assistant_projection(
            resume, REFERENCE, "actor", "tenant", message_index=3, message_source=MessageSource.CHAT,
        )
    assert expired.value.status_code == 410
    assert expired.value.content == b'{"code":"AGENTOS_CURSOR_UNAVAILABLE"}'
    resume.assert_awaited_once()
    persist.assert_not_awaited()


@pytest.mark.parametrize("frame", [
    event(1, "agentos_observer", "[]"),
    event(1, "agentos_unknown", "{}"),
    event(1, "agentos_terminal", '{"status":"running"}'),
])
async def test_projection_rejects_unknown_event_payloads(mocker, frame):
    resume = AsyncMock(return_value=response(frame))
    persist = mocker.patch.object(prepared_projection, "run_blocking")
    with pytest.raises(RuntimeServiceUnavailableError):
        await prepared_projection.resume_assistant_projection(
            resume, REFERENCE, "actor", "tenant", message_index=3, message_source=MessageSource.CHAT,
        )
    persist.assert_not_awaited()


async def test_projection_ignores_unusable_checkpoints_and_preserves_bound_memory_source(mocker):
    frames = [
        event(1, "agentos_observer", '{"type":"execution_result","content":"internal"}'),
        event(2, "agentos_observer", '{"type":"history_summary","content":"not-json"}'),
        event(3, "agentos_observer", '{"type":"history_summary","content":{"status":"rejected"}}'),
        event(4, "agentos_observer",
              '{"type":"history_summary","content":{"status":"accepted","persist_status":"persisted"}}'),
        event(5, "agentos_terminal", '{"status":"completed"}'),
    ]
    persist = mocker.patch.object(prepared_projection, "run_blocking", return_value=61)
    result = await prepared_projection.resume_assistant_projection(
        AsyncMock(return_value=response(*frames)), REFERENCE, "actor", "tenant", message_index=3,
        message_source=MessageSource.AUTOMATION, assistant_message_id=61, memory_agent_id=7,
        memory_source_message_id=23,
    )
    assert result.assistant_message_id == 61
    fields = persist.await_args.kwargs
    assert fields["history_checkpoints"] == []
    assert (fields["memory_agent_id"], fields["memory_source_message_id"]) == (7, 23)
    assert all(unit["type"] != "execution_result" for unit in fields["message_units"])


@pytest.mark.asyncio
async def test_resumes_from_last_complete_frame_and_commits_one_projection(monkeypatch):
    first = event(1, "agentos_observer", '{"type":"final_answer","content":"hello "}')
    second = event(2, "agentos_observer", '{"type":"final_answer","content":"world"}')
    terminal = event(3, "agentos_terminal", '{"status":"completed"}')
    resume = AsyncMock(side_effect=[response(first[:9], first[9:], second[:8], httpx.ReadError("closed")),
                                    response(second, terminal)])

    async def save(_task, _function, *, lane, owner, **fields):
        assert fields["projection_run_id"] == REFERENCE.run_id
        assert (fields["user_id"], fields["tenant_id"], fields["conversation_id"]) == ("actor", "tenant", 42)
        assert fields["message_content"] == "hello world"
        assert len(fields["message_units"]) == 1
        assert fields["message_source"] is MessageSource.AUTOMATION
        return 91

    persist = AsyncMock(side_effect=save)
    monkeypatch.setattr(prepared_projection, "run_blocking", persist)
    result = await prepared_projection.resume_assistant_projection(
        resume, REFERENCE, "actor", "tenant", message_index=5, message_source=MessageSource.AUTOMATION,
    )
    assert (result.assistant_message_id, result.status, result.chunks) == (91, "completed", 2)
    assert [call.args[0].after_event_id for call in resume.await_args_list] == [None, f"{REFERENCE.run_id}:1"]
    persist.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("frames", [
    [event(2, "agentos_terminal", '{"status":"completed"}')],
    [event(1, "agentos_observer", '{"type":"skill_artifact","content":{"artifacts":[]}}')],
    [event(1, "agentos_observer",
           '{"type":"file_artifact","content":{"artifacts":[{"object_name":"workspace/other/'
           + REFERENCE.run_id + '/outputs/report.txt"}]}}')],

    [event(1, "agentos_observer", '{"type":"final_answer","content":"incomplete"}')],
])
async def test_unsafe_or_incomplete_stream_is_never_committed(monkeypatch, frames):
    resume = AsyncMock(side_effect=[response(*frames), response()])
    persist = AsyncMock()
    monkeypatch.setattr(prepared_projection, "run_blocking", persist)
    with pytest.raises(RuntimeServiceUnavailableError):
        await prepared_projection.resume_assistant_projection(
            resume, REFERENCE, "actor", "tenant", message_index=1, message_source=MessageSource.AUTOMATION,
        )
    persist.assert_not_called()


@pytest.mark.asyncio
async def test_persists_uploaded_artifact_with_stable_fields_only(monkeypatch):
    name = f"workspace/actor/{REFERENCE.run_id}/outputs/report.txt"
    artifact = dict(
        object_name=name, file_name="report.txt", file_size=9,
        url=f"s3://bucket/{name}", presigned_url="short-lived-url",
    )
    raw = json.dumps({"type": "file_artifact", "content": {"artifacts": [artifact]}})
    resume = AsyncMock(return_value=response(
        event(1, "agentos_observer", raw),
        event(2, "agentos_terminal", '{"status":"stopped"}'),
    ))
    persist = AsyncMock(return_value=91)
    monkeypatch.setattr(prepared_projection, "run_blocking", persist)
    result = await prepared_projection.resume_assistant_projection(
        resume, REFERENCE, "actor", "tenant", message_index=5, message_source=MessageSource.AUTOMATION,
    )
    assert result.status == "stopped"
    files = persist.await_args.kwargs["skill_files"]
    assert files == [dict(object_name=name, name="report.txt", type="file", size=9,
                          url=f"s3://bucket/{name}", description="")]


@pytest.mark.asyncio
@pytest.mark.parametrize("with_proofs", [False, True])
async def test_history_checkpoint_is_included_in_the_terminal_transaction(monkeypatch, with_proofs):
    proofs = {"structured_source_proofs": [{"source_kind": "user_message",
        "source_ref": "message:1/user-message", "source_sha256": "a" * 64, "sha256": "b" * 64,
        "part": 0, "json_path": "/rows", "row_count": 20}]} if with_proofs else {}
    def checkpoint(status):
        content = json.dumps({
            "status": status, "persist_status": "not_configured",
            "summary": {"markdown": "earlier history"}, "covered_through_message_id": 16, **proofs,
        })
        return json.dumps({"type": "history_summary", "content": content})

    resume = AsyncMock(return_value=response(
        event(1, "agentos_observer", checkpoint("compacting")),
        event(2, "agentos_observer", checkpoint("accepted")),
        event(3, "agentos_terminal", '{"status":"completed"}'),
    ))
    persist = AsyncMock(return_value=91)
    monkeypatch.setattr(prepared_projection, "run_blocking", persist)
    await prepared_projection.resume_assistant_projection(
        resume, REFERENCE, "actor", "tenant", message_index=5, message_source=MessageSource.AUTOMATION,
    )
    batch = persist.await_args.kwargs
    assert batch["message_units"] == []
    assert batch["history_checkpoints"] == [{
        "summary": {"markdown": "earlier history"}, "covered_through_message_id": 16,
    }]
