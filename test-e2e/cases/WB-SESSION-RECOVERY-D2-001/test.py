# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""HTTP/SSE creator contract with real routes and lifecycle, controlled storage/provider."""

import asyncio
import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI

CASE_ID = "WB-SESSION-RECOVERY-D2-001"


async def http(app, path, body=None, disconnect_after=None):
    parsed = urlsplit(path)
    disconnected = asyncio.Event()
    request_sent = False
    messages = []

    async def receive():
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {
                "type": "http.request",
                "body": json.dumps(body).encode(),
                "more_body": False,
            }
        await disconnected.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        messages.append(message)
        if disconnect_after and disconnect_after in message.get("body", b""):
            disconnected.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST" if body is not None else "GET",
        "scheme": "http",
        "path": parsed.path,
        "raw_path": parsed.path.encode(),
        "root_path": "",
        "query_string": parsed.query.encode(),
        "headers": [(b"content-type", b"application/json")],
        "client": ("127.0.0.1", 1),
        "server": ("test", 80),
    }
    await asyncio.wait_for(app(scope, receive, send), timeout=5)
    start = next(m for m in messages if m["type"] == "http.response.start")
    return (
        start["status"],
        b"".join(m.get("body", b"") for m in messages),
        dict(start["headers"]),
    )


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage("D2")
@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["agent", "skill"])
async def test_creator_http_reconnect_ownership_and_retry(monkeypatch, kind):
    from contracts.agent import SystemAgentRef
    from contracts.agentos import PreparedAgentCreatorRun, PreparedSkillCreatorRun
    from management.api.agent import conversation_run
    from management.api.agent.creator import routes as agent_api
    from management.api.skill import creation as skill_api
    from management.services.conversation import creation_history
    from management.services.conversation.creator import checkpoints as creator_checkpoints
    from management.services.conversation.creator import events as creator_events
    from management.services.conversation.creator import runtime as creator_runtime
    from management.services.conversation.creator import execution as executor

    rows = []
    gate = asyncio.Event()
    runs = []
    target = {"type": kind, "id": 42}

    def history(*_):
        return {
            "agent_id": 77,
            "target": target,
            "message_records": copy.deepcopy(rows),
        }

    def save(request, **kwargs):
        mid = len(rows) + 1
        rows.append(
            {
                "message_id": mid,
                "role": request.role,
                "message_index": request.message_idx,
                "message_content": request.message[0].content
                if request.message
                else "",
                "status": kwargs.get("status", "completed"),
                "units": [],
            }
        )
        return mid

    def checkpoint(mid, cid, user, units, content, status):
        row = next(r for r in rows if r["message_id"] == mid)
        assert row["status"] == "streaming"
        row["units"].extend(copy.deepcopy(units))
        row.update(status=status, message_content=content)

    def authorize(value, *_):
        if value != target:
            raise PermissionError("Target is not editable")
        return value

    def mark_status(message_id, status, *_):
        row = next(r for r in rows if r["message_id"] == message_id)
        row["status"] = status

    async def agent_snapshot(*_):
        # Controlled generation boundary: the payload only needs the attributes
        # the route copies; the provider mock below owns the actual output.
        return PreparedAgentCreatorRun.model_construct(
            mode="nl2agent", run_id="creator-snapshot", agent_id=target["id"],
            bound_resources="controlled", conversation_id=None, system_agent=None,
        )

    def skill_snapshot(*_):
        return PreparedSkillCreatorRun.model_construct(
            mode="nl2skill", run_id="creator-snapshot",
            conversation_id=None, system_agent=None,
        )

    async def provider(*_, **kwargs):
        # The current creator routes consume the stream factory result directly
        # as an async iterator, so the controlled provider is a generator itself.
        runs.append(kwargs)
        yield 'data: {"type":"model_attempt_control","content":"","phase":"begin","step_id":"creator-step","attempt_id":"creator-attempt"}\n\n'
        yield 'data: {"type":"final_answer","content":"first","answer_phase":"delta","step_id":"creator-step","attempt_id":"creator-attempt"}\n\n'
        await gate.wait()
        if len(runs) == 1:
            yield 'data: {"type":"error","content":"controlled failure"}\n\n'
        elif len(runs) == 4:
            yield 'data: {"type":"final_answer","content":"second","answer_phase":"delta","step_id":"creator-step","attempt_id":"creator-attempt"}\n\n'
            yield 'data: {"type":"final_answer","content":"","answer_phase":"complete","step_id":"creator-step","attempt_id":"creator-attempt"}\n\n'
        else:
            yield (
                "data: "
                + json.dumps(
                    {
                        "type": "nl2a",
                        "content": json.dumps(
                            {
                                "subtype": "requirement_clarification",
                                "agent_id": 42,
                                "questions": [
                                    {
                                        "question_id": "next",
                                        "question_type": "text",
                                        "title": "Next requirement?",
                                        "required": True,
                                        "options": [],
                                        "allow_other": False,
                                        "other_input_expanded": False,
                                    }
                                ],
                            }
                        ),
                    }
                )
                + "\n\n"
            )

    monkeypatch.setattr(
        executor.system_agent_provider,
        "get_creator_ref",
        lambda *_: SystemAgentRef("shared", f"nl2{kind}_main", 77, 0),
    )
    monkeypatch.setattr(executor, "authorize_target", authorize)
    # Pin the default startup recovery mode so the local ownership path is deterministic.
    monkeypatch.setattr(executor, "uses_durable_agent_admission", lambda: False)
    monkeypatch.setattr(executor, "update_message_status", mark_status)
    for module in [executor, creation_history, creator_runtime]:
        monkeypatch.setattr(module, "get_conversation_history", history)
    monkeypatch.setattr(
        creation_history, "create_new_conversation", lambda **_: {"conversation_id": 91}
    )
    monkeypatch.setattr(creation_history, "save_message", save)
    monkeypatch.setattr(executor, "save_message", save)
    monkeypatch.setattr(creator_checkpoints, "checkpoint_creator_message", checkpoint)
    monkeypatch.setattr(
        creator_runtime,
        "get_message_units",
        lambda mid: copy.deepcopy(
            next(r["units"] for r in rows if r["message_id"] == mid)
        ),
    )
    monkeypatch.setattr(
        "management.services.conversation.model_preferences.read_model_preferences",
        lambda *_: {"model_parameter_preferences": {}, "selected_model_id": None},
    )
    async def run_managed(_name, function, *args, **kwargs):
        return await function(*args, **kwargs)

    state = SimpleNamespace(
        enabled=False,
        claim_creator_run_async=AsyncMock(return_value=True),
        creator_lease_async=AsyncMock(return_value=True),
        is_cancelled_async=AsyncMock(return_value=False),
        get_run_state_async=AsyncMock(return_value={}),
        mark_stream_completed_async=AsyncMock(),
        mark_run_finished=AsyncMock(),
        _run_managed=run_managed,
    )
    monkeypatch.setattr(executor, "runtime_state_service", state)
    monkeypatch.setattr(creator_runtime, "runtime_state_service", state)
    creator_runtime._request_claims.clear()
    for api in [agent_api, skill_api]:
        monkeypatch.setattr(api, "ENABLE_AGENT_WORKBENCH", True)
        monkeypatch.setattr(
            api,
            "get_current_user_info",
            lambda *_: ("formal-creator-user", "tenant", "en"),
        )
    monkeypatch.setattr(agent_api, "create_nl2agent_stream", provider)
    monkeypatch.setattr(agent_api, "prepare_nl2agent_snapshot", agent_snapshot)
    monkeypatch.setattr(skill_api, "create_nl2skill_stream", provider)
    monkeypatch.setattr(skill_api, "prepare_nl2skill_snapshot", skill_snapshot)
    monkeypatch.setattr(
        conversation_run, "get_current_user_id", lambda *_: ("formal-creator-user", "tenant")
    )
    app = FastAPI()
    app.include_router(agent_api.router)
    app.include_router(skill_api.skill_creator_router)
    app.include_router(conversation_run.router)
    app.dependency_overrides[agent_api.require_agent_create_permission] = lambda: (
        object()
    )
    app.dependency_overrides[skill_api.require_skill_create_permission] = lambda: (
        object()
    )
    path = "/agent/nl2agent/run" if kind == "agent" else "/skills/nl2skill/run"
    request = {"query": "build", "target": target, "request_id": f"{kind}-first"}
    try:
        status, output, headers = await http(
            app, path, request, disconnect_after=b"first"
        )
        assert status == 200 and b"first" in output
        assert headers[b"conversation_id"] == b"91" and headers[b"run_id"]
        assert rows[-1]["status"] == "streaming" and creator_runtime._producers
        resumed_status, resumed_output, resumed_headers = await http(
            app,
            path + "?resume=true",
            {**request, "conversation_id": 91},
            disconnect_after=b"first",
        )
        assert resumed_status == 200 and b"first" in resumed_output
        assert resumed_headers[b"run_id"] == headers[b"run_id"] and len(runs) == 1
        concurrent, _, _ = await http(
            app,
            path,
            {**request, "conversation_id": 91, "request_id": f"{kind}-duplicate"},
        )
        assert concurrent == 409 and len(runs) == 1 and len(rows) == 2
        denied, _, _ = await http(
            app,
            path + "?resume=true",
            {**request, "conversation_id": 91, "target": {"type": kind, "id": 99}},
        )
        assert denied in {400, 403} and len(runs) == 1
        gate.set()
        await asyncio.wait_for(asyncio.gather(*creator_runtime._producers), timeout=2)
        assert rows[-1]["status"] == "failed"
        status, output, _ = await http(
            app, path + "?resume=true", {**request, "conversation_id": 91}
        )
        assert status == 200 and b"controlled failure" in output and len(runs) == 1
        gate.clear()
        status, output, retry_headers = await http(
            app,
            path,
            {
                **request,
                "conversation_id": 91,
                "request_id": f"{kind}-retry",
                "retry_message_index": 0,
                "retry_user_message_id": 1,
            },
            disconnect_after=b"first",
        )
        assert status == 200 and rows[-1]["status"] == "streaming"
        # An old tab's stop must not cancel a newly accepted retry.
        await http(app, "/agent/stop/91?generation=" + headers[b"run_id"].decode())
        current = creator_runtime.agent_run_manager.get_agent_run_info(
            91, "formal-creator-user"
        )
        assert current is not None and not current.stop_event.is_set()
        await http(
            app, "/agent/stop/91?generation=" + retry_headers[b"run_id"].decode()
        )
        await asyncio.wait_for(asyncio.gather(*creator_runtime._producers), timeout=2)
        assert rows[-1]["status"] == "stopped"
        gate.set()
        status, output, _ = await http(
            app,
            path,
            {
                **request,
                "conversation_id": 91,
                "request_id": f"{kind}-retry-after-stop",
                "retry_message_index": 0,
                "retry_user_message_id": 1,
            },
        )
        assert status == 200 and b"nl2a" in output
        assert rows[-1]["status"] == "completed" and rows[-1]["message_index"] == 1
        assert len([r for r in rows if r["role"] == "user"]) == 1
        assert len(runs) == 3
        # Exercise the actual endpoint decoder, not only stored event counts.
        status, output, _ = await http(
            app, path, {**request, "query": "continue with text", "conversation_id": 91, "request_id": f"{kind}-text"}
        )
        assert status == 200 and rows[-1]["message_content"] == "firstsecond"
        status, replayed, _ = await http(app, path + "?resume=true", {**request, "conversation_id": 91})
        events = [json.loads(line[6:]) for line in replayed.decode().splitlines() if line.startswith("data: ")]
        answers = [event for event in events if event.get("type") == "final_answer"]
        assert status == 200 and [event["answer_phase"] for event in answers] == ["delta", "delta", "complete"]
        assert [event["content"] for event in answers] == ["first", "second", ""]
        assert all(event["step_id"] == "creator-step" and event["attempt_id"] == "creator-attempt" for event in answers)
        # An existing unversioned conversation must retain append semantics too.
        for unit in rows[-1]["units"]:
            if unit["unit_type"] == "final_answer":
                unit["unit_content"] = creator_events.unit_event(unit)["content"]
        status, legacy, _ = await http(app, path + "?resume=true", {**request, "conversation_id": 91})
        old = [json.loads(line[6:]) for line in legacy.decode().splitlines() if line.startswith("data: ")]
        old_answers = [event for event in old if event.get("type") == "final_answer"]
        assert status == 200 and "".join(event["content"] for event in old_answers) == "firstsecond"
        assert all(event["answer_phase"] == "delta" and event["step_id"] == "creator-step" for event in old_answers)
        assert len(runs) == 4
    finally:
        gate.set()
        await creator_runtime.shutdown_creator_streams(2)
        assert not creator_runtime._producers
