# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from concurrent.futures import Future
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jiuwen_context_runtime import context_database
from sqlalchemy import select

from web.server.exception_handlers import register_exception_handlers
from contracts.constants import environment
from infrastructure.rdb.account_record import UserAccount, UserTenant
from infrastructure.rdb.agent_admission import ConversationRunAdmission
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationRecord
from infrastructure.rdb.trajectory.models import TrajectoryExecution
from management.api.evolution import attribution, tasks
from management.db.evolution.models import DiagnosisHistory, EvolutionTask
from management.services.conversation import reply_trace
from management.services.evolution import trace_agent

pytestmark = [pytest.mark.case_id("AGENT-EVOLUTION-D2-003"), pytest.mark.stage("D2")]


def test_diagnosis_access(monkeypatch):
    tenant = "spike-tenant"
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(attribution.router, prefix="/api")
    app.include_router(tasks.router, prefix="/api")
    monkeypatch.setattr(environment, "TRAJECTORY_READ_ENABLED", True)
    monkeypatch.setattr(tasks, "get_current_user_info", lambda name, req: (name, tenant, "en"))
    reads = []
    calls = []

    def archive(record, *, include_nodes):
        assert include_nodes
        reads.append(record["executions"])
        record.update(agent_name="test", core="jiuwen", business_status="completed")
        record["segments"] = [dict(complete=True, trajectory_id=t) for t in record["executions"]]
        return [dict(root=True, kind="agent", name="root", dispatched=False, executor=False, rejection=None,
                     duration_ms=13, input="private question", output="private answer", business_status="completed")]

    monkeypatch.setattr(reply_trace, "read_segments", archive)
    monkeypatch.setattr(trace_agent, "_ask", lambda *args: calls.append(args))
    with context_database(monkeypatch) as engine, TestClient(app) as client:
        EvolutionTask.__table__.create(engine)
        DiagnosisHistory.__table__.create(engine)
        ConversationRunAdmission.__table__.create(engine, checkfirst=True)
        run, tid = uuid4().hex, str(uuid4())
        with get_db_session() as session:
            session.add(UserAccount(user_id="owner", user_email="owner@example.test", user_roles=["USER"]))
            session.add(UserAccount(user_id="ops", user_email="ops@example.test", user_roles=["OPS"]))
            session.add(UserTenant(user_id="ops", tenant_id=tenant))
            session.add(ConversationRecord(conversation_id=61, created_by="owner", agent_id=42))
            session.add(ConversationMessage(message_id=1, conversation_id=61, message_role="user",
                                            message_content="private question", message_index=1, created_by="owner"))
            session.add(ConversationMessage(message_id=2, conversation_id=61, message_role="assistant",
                                            message_content="private answer", source_user_message_id=1,
                                            source_run_id=run, message_index=2, created_by="owner"))
            session.add(TrajectoryExecution(trajectory_id=tid, conversation_id=61, source_run_id=run, turn_no=1,
                                            status="success", agent_id=42, agent_version_no=1, created_by="owner"))

        def post(*sources, who="ops", mode="auto"):
            return client.post("/api/attribution/analyze", headers={"Authorization": who}, json={
                "sources": list(sources), "objective": "Count tool calls", "mode": mode,
            })

        reply = dict(conversation_id=61, assistant_message_id=2, reply_revision=1, feedback_revision=0)
        execution = dict(conversation_id=61, trajectory_id=tid)
        assert post(reply, who="owner").status_code == 403
        assert post(execution, who="owner").status_code == 403
        assert post(dict(reply, feedback_revision=3)).status_code == 409
        assert post(dict(execution, conversation_id=62)).status_code == 404
        assert post(reply, execution, mode="deep").status_code == 422
        assert not reads
        answer = post(reply, execution)
        assert answer.status_code == 200, answer.text
        assert "private" not in answer.text
        assert [i["statistics"]["duration_ms"] for i in answer.json()["items"]] == [13, 13]
        assert reads == [[tid], [tid]] and not calls
        assert answer.json()["model_calls"] == 0
        mixed = post(execution, dict(execution, conversation_id=62)).json()
        assert mixed["counts"]["failed"] == 1 and mixed["items"][0]["statistics"]["duration_ms"] == 13
        assert "private" not in str(mixed) and not calls
        with get_db_session() as session:
            assert session.scalar(select(EvolutionTask)) is None
            assert session.get(ConversationMessage, 2).message_content == "private answer"
            assert session.query(ConversationMessage).count() == 2

        history = "/api/attribution/history"
        mine = {"Authorization": "ops"}
        other = {"Authorization": "owner"}
        page = client.get(history, headers=mine).json()
        assert page["total"] == 2 and "private" not in str(page)
        assert all(row["create_time"].endswith("+00:00") for row in page["items"])
        assert client.get(history, params={"source": "reply"}, headers=mine).json()["total"] == 1
        assert client.get(history, params={"source": "evaluation"}, headers=mine).json()["total"] == 0
        search = dict(source="reply", result="no_findings", agent="TEST", keyword="private question")
        matched = client.get(history, params=search, headers=mine).json()
        assert matched["total"] == 1 and matched["items"][0]["history_id"] == answer.json()["history_id"]
        assert "private" not in str(matched)
        assert client.get(history, params=dict(search, result="failed"), headers=mine).json()["total"] == 0
        end = page["items"][-1]["create_time"]
        assert client.get(history, params={"until": end}, headers=mine).json()["total"] == 0
        assert client.get(history, params={"since": end}, headers=mine).json()["total"] == 2
        assert client.get(history, params={"since": "2026-12-10T00:00"}, headers=mine).status_code == 422
        assert client.get(history, headers=other).json()["total"] == 0
        path = f"{history}/{answer.json()['history_id']}"
        assert client.get(path, headers=other).status_code == 404
        assert client.get(path, headers=mine).json()["report"]["items"] == answer.json()["items"]
        assert client.get(path, headers=mine).headers["Cache-Control"] == "no-store"
        assert reads == [[tid], [tid], [tid]] and not calls
        monkeypatch.setattr(environment, "TRAJECTORY_READ_ENABLED", False)
        assert client.get(path, headers=mine).status_code == 403
        assert client.get(history, params=search, headers=mine).json()["total"] == 0
        denied = client.get(history, headers=mine).json()["items"]
        assert all(r["unavailable"] and "title" not in r and "agents" not in r for r in denied)
        monkeypatch.setattr(environment, "TRAJECTORY_READ_ENABLED", True)

        # Keep the worker pending while the API returns and readers switch reports.
        from management.services.evolution import diagnosis_jobs, runner

        pending = []

        def schedule(lane, spec, fn, *args):
            pending.append(lambda: fn(*args))
            return SimpleNamespace(future=Future())

        monkeypatch.setattr(diagnosis_jobs.config_thread_manager, "submit", schedule)
        async_url = "/api/attribution/analyze?background=true"
        payload = {"sources": [reply, dict(execution, conversation_id=62)], "objective": "Count tool calls"}
        assert client.post(async_url, headers=other, json=payload).status_code == 403
        accepted = client.post(async_url, headers=mine, json=payload)
        assert accepted.status_code == 202 and len(pending) == 1
        hid = accepted.json()["history_id"]
        queued = client.get(history, params={"result": "running"}, headers=mine).json()
        assert queued["total"] == 1 and queued["items"][0]["history_id"] == hid
        assert queued["items"][0]["job_status"] == "queued"
        assert client.get(path, headers=mine).status_code == 200
        assert client.get(f"{history}/{hid}", headers=other).status_code == 404
        assert len(reads) == 3
        pending.pop()()
        completed = client.get(f"{history}/{hid}", headers=mine).json()["report"]
        assert completed["job_status"] == "completed" and completed["history_id"] == hid
        assert completed["counts"]["failed"] == 1
        assert completed["items"][1]["missing"] == ["source_unavailable"]
        assert len(reads) == 4 and not calls
        assert client.get(history, params={"result": "running"}, headers=mine).json()["total"] == 0

        queue = []
        monkeypatch.setattr(runner, "dispatch", lambda *args: queue.append(args))
        reads.clear()
        request = dict(source=reply, request_id="owner-1", objective="Improve the answer", action="suggest")

        def manual(who="owner", **changes):
            return client.post("/api/evolution/online-requests", headers={"Authorization": who},
                               json={**request, **changes})

        assert manual("ops").status_code == 404
        assert manual(source=dict(reply, feedback_revision=5)).status_code == 409
        assert manual(action="publish").status_code == 422
        assert manual(objective="  ").status_code == 422
        assert not reads and not queue
        first = manual()
        assert first.status_code == 202, first.text
        assert manual().json() == first.json()
        assert manual(action="draft_skill").status_code == 409
        second = manual(request_id="owner-2", action="draft_skill", objective="Create a reusable guide")
        assert second.status_code == 202 and second.json()["task_id"] != first.json()["task_id"]
        assert len(queue) == 2 and not calls
        with get_db_session() as session:
            assert session.query(EvolutionTask).count() == 2
            assert session.get(EvolutionTask, first.json()["task_id"]).trigger == "manual"
