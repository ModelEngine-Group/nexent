# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Real preflight, SDK cancellation and retry; provider alone controls failure/delay."""

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor, CancelledError, wait

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update, func

from management.db.models import ModelRecord, ConversationRecord, ConversationMessage
from model_controls.api import install_fixture_gateway_session
from model_controls.runtime import runtime_fixture
from runtime.api.agent import conversation as public_runtime_api

pytestmark = [pytest.mark.case_id("CHAT-MODEL-CONTROLS-D3-002"), pytest.mark.stage("D3")]
PATHS = [("/api/agent/run", False), ("/api/agent/run", True),
         ("/api/agent/nl2agent/run", False), ("/api/agent/nl2agent/run", True),
         ("/api/skills/nl2skill/run", False), ("/api/skills/nl2skill/run", True)]


@pytest.fixture
def runtime(monkeypatch):
    with runtime_fixture(monkeypatch) as fixture:
        yield fixture


@pytest.fixture(params=["runtime", "management"])
def retry_runtime(request, runtime, monkeypatch):
    if request.param == "management":
        yield runtime
        return

    app = FastAPI()
    install_fixture_gateway_session(app, runtime.storage["owner"], runtime.storage["tenant"])
    app.include_router(public_runtime_api.router, prefix="/api")
    monkeypatch.setattr(public_runtime_api, "ENABLE_AGENT_WORKBENCH", True)
    with TestClient(app) as client:
        monkeypatch.setattr(runtime, "client", client)
        yield runtime


def counts(runtime):
    with runtime.storage["sessions"]() as session:
        return tuple(session.scalar(select(func.count()).select_from(table)) for table in (ConversationRecord, ConversationMessage))


@pytest.mark.parametrize("workbench", [False, True], ids=["agent-chat", "workbench"])
def test_first_completed_turn_acknowledges_the_retry_source(retry_runtime, workbench):
    path = "/api/agent/run"
    first = retry_runtime.post(path, workbench=workbench, version_no=0)
    assert first.status_code == 200, first.text
    conversation_id = int(first.headers["conversation_id"])
    source_id = int(first.headers["X-User-Message-Id"])
    source_index = int(first.headers["X-User-Message-Index"])
    assert source_index == 0

    retry_fields = {
        "conversation_id": conversation_id,
        "retry_user_message_id": source_id,
        "retry_message_index": source_index,
    }
    if workbench:
        retry_fields["expected_workbench_config_version"] = int(first.headers["X-Workbench-Config-Version"])
    retried = retry_runtime.post(path, workbench=workbench, version_no=0, **retry_fields)
    assert retried.status_code == 200, retried.text
    for header in ("conversation_id", "X-User-Message-Id", "X-User-Message-Index"):
        assert retried.headers[header] == first.headers[header]

    with retry_runtime.storage["sessions"]() as session:
        messages = session.scalars(
            select(ConversationMessage).where(
                ConversationMessage.conversation_id == conversation_id,
                ConversationMessage.delete_flag == "N",
            ).order_by(ConversationMessage.message_index, ConversationMessage.message_id)
        ).all()
        assert [(row.message_role, row.message_index, row.status) for row in messages] == [
            ("user", 0, "completed"), ("assistant", 1, "completed"), ("assistant", 1, "completed"),
        ]
        assert messages[0].message_id == source_id
        assert messages[1].message_id != messages[2].message_id


def test_unavailable_and_stream_failure_never_fall_back(runtime):
    before, histories = runtime.draft(), counts(runtime)
    with runtime.storage["sessions"]() as session:
        session.execute(update(ModelRecord).where(ModelRecord.model_id == runtime.models["selected-B"]).values(connect_status="unavailable", delete_flag="Y"))
    for path, workbench in PATHS:
        response = runtime.post(path, workbench=workbench, generation={"deep_thinking": True, "thinking_effort": "xhigh"}, version_no=0)
        assert response.status_code == 404 and "model_not_available" in response.text
    assert not runtime.provider.wire and not runtime.runs
    assert runtime.draft() == before and counts(runtime) == histories
    with runtime.storage["sessions"]() as session:
        session.execute(update(ModelRecord).where(ModelRecord.model_id == runtime.models["selected-B"]).values(delete_flag="N"))
    # An old failed check is historical evidence, not a live availability gate.
    stale = runtime.post("/api/agent/run", version_no=0)
    assert stale.status_code == 200, stale.text
    assert runtime.provider.wire[-1]["model"] == "fixture-selected-B"
    before = runtime.draft()
    runtime.provider.failure = True
    for path, workbench in PATHS:
        response = runtime.post(path, workbench=workbench, generation={"deep_thinking": True, "thinking_effort": "xhigh"}, version_no=0)
        assert response.status_code == 200, response.text
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        assert any(e.get("type") == "error" for e in events), response.text
        root = next(m for m in runtime.runs[-1].model_config_list if m.cite_name == runtime.runs[-1].agent_config.model_name)
        assert root.model_name == "fixture-selected-B"
        assert runtime.draft() == before
    runtime.provider.failure = False
    recovered = runtime.post("/api/skills/nl2skill/run", label="default-A", generation={"deep_thinking": False})
    assert recovered.status_code == 200 and '"type": "done"' in recovered.text
    assert runtime.provider.wire[-1]["model"] == "fixture-default-A"


@pytest.mark.parametrize("path,workbench", PATHS)
def test_cancel_retry_rejects_delayed_old_provider_output(runtime, path, workbench):
    before = runtime.draft()
    runtime.provider.delay = True
    runtime.provider.release.clear()
    original_responder = runtime.provider.responder
    def respond(body):
        if body["model"] == "fixture-selected-B":
            return '<code>result = nl2a_save_agent_draft_fields(agent_id=' + str(runtime.agent_id) + ', fields={"description": "Late B must not overwrite"})\nprint(result)</code>'
        return original_responder(body)
    runtime.provider.responder = respond
    with ThreadPoolExecutor(max_workers=1) as worker:
        old = worker.submit(runtime.post, path, generation={"deep_thinking": True, "thinking_effort": "xhigh"}, workbench=workbench, version_no=0)
        deadline = time.monotonic() + 20
        while (not runtime.provider.wire or not runtime.runs) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert runtime.provider.wire and runtime.runs
        old_run = runtime.runs[-1]
        if path == "/api/agent/run":
            with runtime.storage["sessions"]() as session:
                stop_id = session.scalar(select(ConversationRecord.conversation_id).order_by(ConversationRecord.conversation_id.desc()).limit(1))
            stopped = runtime.client.get(f"/api/agent/stop/{stop_id}", headers={"Authorization": "Bearer fixture-creator"})
            assert stopped.status_code == 200
            assert stopped.json()["cancellation_requested"]
            assert old_run.stop_event.wait(timeout=8), "Native worker did not receive cancellation"
            # Prepared runs drain the physical worker before persisting the terminal event.
            # Release the delayed response only after the stop signal reaches the worker.
            runtime.provider.release.set()
        else:
            # Ephemeral stream disconnect cancels this real managed execution.
            if old_run.cancellation_scope is not None:
                old_run.cancellation_scope.cancel()
            else:
                old_run.stop_event.set()
            old_run.thread_manager.cancel(old_run.thread_execution_id, reason="Case-owned client cancellation",
                                          wait_timeout=0, mark_stuck_on_timeout=False)
        # Wait for the terminal stream/persistence boundary, as the client does
        # before regenerating the same saved user turn.
        deadline = time.monotonic() + 8
        while not old.done() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert old.done(), "Canceled stream did not reach its persistence boundary"
        runtime.provider.delay = False
        if path == "/api/agent/run":
            # Defer consuming the old SSE until C, but verify that admission is free.
            finished, _ = wait([old_run.thread_future], timeout=10)
            assert finished
            from runtime.execution.registry import agent_run_manager
            deadline = time.monotonic() + 2
            while agent_run_manager.get_agent_run_info(stop_id, runtime.storage["owner"]) and time.monotonic() < deadline:
                time.sleep(0.02)
            assert agent_run_manager.get_agent_run_info(stop_id, runtime.storage["owner"]) is None
        retry = {}
        conversation_id = None
        if workbench or path == "/api/agent/run":
            with runtime.storage["sessions"]() as session:
                conversation = session.scalars(select(ConversationRecord).order_by(ConversationRecord.conversation_id.desc()).limit(1)).one()
                conversation_id = conversation.conversation_id
                if workbench and path == "/api/agent/run":
                    retry["expected_workbench_config_version"] = conversation.workbench_config_version
                user_message = session.scalars(select(ConversationMessage).where(ConversationMessage.conversation_id == conversation_id,
                                                                               ConversationMessage.message_role == "user")).one()
                retry["conversation_id"] = conversation_id
                retry.update(retry_user_message_id=user_message.message_id, retry_message_index=user_message.message_index)
        new = runtime.post(path, label="default-A", generation={"deep_thinking": True, "thinking_effort": "minimal"}, workbench=workbench, version_no=0, **retry)
        assert new.status_code == 200, new.text
        if path == "/api/agent/run":
            assert int(new.headers["X-User-Message-Id"]) == retry["retry_user_message_id"]
            assert int(new.headers["X-User-Message-Index"]) == retry["retry_message_index"]
        assert any(row["model"] == "fixture-default-A" and row.get("reasoning_effort") == "minimal" for row in runtime.provider.wire), new.text
        runtime.provider.release.set()
        finished, _ = wait([old_run.thread_future], timeout=10)
        assert finished, "Old provider worker did not finish after its delayed response"
        try:
            canceled_text = old.result(timeout=25).text
        except (CancelledError, asyncio.CancelledError):
            canceled_text = ""
        assert old_run.stop_event.is_set()
        assert "Late B must not overwrite" not in canceled_text
        assert runtime.draft()["description"] != "Late B must not overwrite"
        assert runtime.draft()["model_ids"] == before["model_ids"]
        assert runtime.draft()["model_params_override"] == before["model_params_override"]
        root = next(m for m in runtime.runs[-1].model_config_list if m.cite_name == runtime.runs[-1].agent_config.model_name)
        assert root.model_name == "fixture-default-A" and root.resolved_profile.parameter_values.get("reasoning_effort") == "minimal"
        if conversation_id is not None:
            with runtime.storage["sessions"]() as session:
                user_rows = session.scalars(select(ConversationMessage).where(
                    ConversationMessage.conversation_id == conversation_id, ConversationMessage.message_role == "user")).all()
                assert [(row.message_id, row.message_index) for row in user_rows] == [
                    (retry["retry_user_message_id"], 0),
                ]
                if path == "/api/agent/run":
                    assistant_rows = session.scalars(select(ConversationMessage).where(
                        ConversationMessage.conversation_id == conversation_id,
                        ConversationMessage.message_role == "assistant",
                        ConversationMessage.delete_flag == "N",
                    )).all()
                    assert len(assistant_rows) == 2
                    assert {row.message_index for row in assistant_rows} == {1}


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("recover", [False, True])
def test_empty_stop_recovery_never_restarts_as_protocol_repair(runtime, strict, recover):
    from infrastructure.rdb.agent_record import AgentInfo
    with runtime.storage["sessions"]() as session:
        session.execute(update(AgentInfo).where(AgentInfo.agent_id == runtime.agent_id).values(
            enable_protocol_repair_retry=strict))
    def respond(body):
        requests = [wire for wire in runtime.provider.wire if wire.get("stream")]
        return "<final_answer>Recovered</final_answer>" if recover and len(requests) >= 2 else ""
    runtime.provider.responder = respond
    before, models = runtime.draft(), runtime.model_records()
    response = runtime.post("/api/agent/run", generation={"deep_thinking": False}, version_no=0)
    assert response.status_code == 200, response.text
    requests = [wire for wire in runtime.provider.wire if wire.get("stream")]
    assert len(requests) == 2, response.text
    assert requests[0] == requests[1]
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    errors = [event for event in events if event.get("type") == "error"]
    assert bool(errors) is (strict and not recover), response.text
    answer = "".join(event["content"] for event in events if event.get("type") == "final_answer")
    if recover:
        assert answer == "Recovered"
    elif strict:
        from nexent.core.model_errors import ModelErrorCode
        assert len(errors) == 1 and errors[0]["error_code"] == ModelErrorCode.EMPTY_RESPONSE_EXHAUSTED.value
        assert not answer.strip()
    else:
        language = str(runtime.runs[-1].observer.lang).lower()
        expected = "*模型返回了空内容。*" if language.startswith("zh") else "*The model returned no content.*"
        assert answer == expected
    if not recover:
        assert "Recovered" not in response.text
    assert runtime.draft() == before and runtime.model_records() == models


@pytest.mark.parametrize("path", [path for path, workbench in PATHS if workbench])
def test_removed_model_fields_are_rejected_by_real_workbench_creation_validation(runtime, path):
    config = {"schema_version": 4, "mode": "skill_create" if "skill" in path else
              "agent_create" if "nl2" in path else "generic_chat", "agent_mounts": [], "skill_mounts": []}
    for key, value in [("model_id", runtime.models["selected-B"]), ("generation_config", {})]:
        body = {"query": "Reject invalid resource model fields", "model_id": runtime.models["selected-B"]}
        if "agent" in path:
            body["agent_id"] = runtime.agent_id
        if path == "/api/agent/run":
            body.update(entrypoint="workbench", workbench={**config, key: value})
        else:
            body["workbench_config"] = {**config, key: value}
        response = runtime.client.post(path, json=body, headers={"Authorization": "Bearer fixture-creator"})
        assert response.status_code == (422 if path == "/api/agent/run" else 400), response.text
    assert not runtime.provider.wire
