# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""AGENT-EVOLUTION-D2-002. Exercise Management and Ops routers on one disposable PostgreSQL database."""

import asyncio
import json
import uuid
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jiuwen_context_runtime import context_database
from sqlalchemy import select

from backend.http.server.exception_handlers import register_exception_handlers
from contracts.constants import environment
from infrastructure.rdb.account_record import UserAccount, UserTenant
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationRecord
from infrastructure.rdb.evaluation_ownership import AgentEvaluation
from infrastructure.rdb.trajectory.models import TrajectoryExecution
from management.api.conversation import conversation_management as chat
from management.api.evaluation import evaluation_set as sets
from management.api.evolution import tasks
from management.db.evaluation.models import EvaluationSet, EvaluationSetCase
from management.services.conversation import reply_trace, reply_wakeup
from nexent.core.concurrency import LanePolicy, ThreadManager
from ops.api import trajectory
from ops.db.trajectory.catalog import TrajectoryCatalog
from ops.db.trajectory.queries import ExecutionCatalog
from ops.services.trajectory.primitives import ReferenceStore
from ops.services.trajectory.service import TrajectoryService

CASE_ID = "AGENT-EVOLUTION-D2-002"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D2")]
TENANT = "spike-tenant"
ROLES = {"owner": ["USER"], "auditor": ["OPS", "DEV"], "operator": ["OPS"], "dev": ["DEV"]}
ASK = "Summarize each currency in minor units"
WRONG = "Combined 32000"
EXPECTED = '{"USD":12000,"CNY":20000}'


def _seed(folder):
    # A1 spans two captures. B has a downvote and a comment on different replies.
    fixture = [(61, 42, 7, 2), (61, 42, 7, 1), (61, 42, 8, 1),
               (62, 42, 7, 1), (62, 42, 8, 1), (63, 43, 6, 1), (63, 43, 7, 1)]
    executions = defaultdict(list)
    start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=10)
    file = folder / "transactions.csv"
    file.write_text("USD,12000\nCNY,20000", encoding="utf8")
    attachment = json.dumps([{"object_name": "attachments/" + file.name, "name": file.name}])
    with get_db_session() as session:
        for actor, roles in ROLES.items():
            session.add(UserAccount(user_id=actor, user_email=actor + "@example.test", user_roles=roles))
            if actor != "owner":
                session.add(UserTenant(user_id=actor, tenant_id=TENANT))
        for cid in (61, 62, 63):
            session.add(ConversationRecord(
                conversation_id=cid, created_by="owner", agent_id=43 if cid == 63 else 42,
                conversation_title=f"Owned {cid}",
            ))
        for index, (cid, agent, version, segments) in enumerate(fixture):
            uid = 832 + 2 * index
            run = uuid.uuid4().hex
            session.add(ConversationMessage(
                conversation_id=cid, message_id=uid, message_role="user", message_content=ASK, created_by="owner",
                message_index=2 * index + 1, minio_files=attachment if index == 0 else None,
            ))
            session.add(ConversationMessage(
                conversation_id=cid, message_id=uid + 1, message_role="assistant", message_content=WRONG,
                created_by="owner", message_index=2 * index + 2, source_user_message_id=uid, source_run_id=run,
            ))
            for segment in range(segments):
                tid = str(uuid.uuid4())
                executions[cid].append({
                    "trajectory_id": tid, "publication_no": len(executions[cid]) + 1, "capture_state": "ready",
                    "root_agent_id": str(agent), "root_agent_version_no": version, "business_status": "completed",
                })
                session.add(TrajectoryExecution(
                    trajectory_id=tid, source_run_id=run, conversation_id=cid, turn_no=len(executions[cid]),
                    agent_id=agent, agent_version_no=version, status="success", created_by="owner",
                    started_at=start + timedelta(minutes=index, seconds=segment),
                ))
        # Regenerated answer to the original user message, without an archive.
        session.add(ConversationMessage(
            conversation_id=61, message_id=851, message_role="assistant", message_content=WRONG,
            created_by="owner", message_index=2, source_user_message_id=832, source_run_id=uuid.uuid4().hex,
        ))
    for cid, runs in executions.items():
        (folder / str(cid)).write_text(json.dumps({"runs": runs}), encoding="utf8")
    return start


@pytest.fixture
def http(monkeypatch):
    with context_database(monkeypatch) as engine, TemporaryDirectory() as temp:
        for model in (EvaluationSet, EvaluationSetCase, AgentEvaluation):
            model.__table__.create(engine)
        folder = Path(temp)
        start = _seed(folder)
        original = {p: p.read_bytes() for p in folder.iterdir()}
        wakeups = []
        archive_reads = []

        class ArchiveFixture:
            def __init__(self, root, *, authorize, **options):
                self.authorize = authorize

            @contextmanager
            def _session(self, identity, *, read_only):
                assert read_only
                archive_reads.append(identity.conversation_id)
                self.authorize(identity)
                path = folder / identity.conversation_id
                yield SimpleNamespace(read_json=lambda _: json.loads(path.read_text(encoding="utf8")))

        monkeypatch.setattr(reply_trace, "TrajectoryFileStore", ArchiveFixture)
        monkeypatch.setattr(reply_wakeup, "notify_reply", lambda *args: wakeups.append(args))
        monkeypatch.setattr(environment, "TRAJECTORY_READ_ENABLED", True)
        catalog = TrajectoryCatalog()
        monkeypatch.setattr(catalog, "names", lambda tenants: {TENANT: "Test"})
        service = TrajectoryService(None, catalog, ReferenceStore(), execution_catalog=ExecutionCatalog())
        monkeypatch.setattr(trajectory, "get_service", lambda: service)
        monkeypatch.setattr(trajectory, "get_current_user_context", lambda name: (name, TENANT, ROLES[name]))
        monkeypatch.setattr(tasks, "get_current_user_info", lambda name, req: (name, TENANT, ROLES[name]))
        for module in (chat, sets):
            monkeypatch.setattr(module, "get_current_user_id", lambda name: (name, TENANT))

        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(chat.router, prefix="/api")
        app.include_router(sets.router, prefix="/api")
        app.include_router(tasks.router, prefix="/api")
        app.include_router(trajectory.router)
        manager = ThreadManager(CASE_ID, {name: LanePolicy(name, 2, 2) for name in ("control-io", "trajectory-read")})
        manager.start()
        app.state.thread_manager = manager
        monkeypatch.setattr(sets, "config_thread_manager", manager)
        try:
            with TestClient(app) as client:
                yield SimpleNamespace(client=client, start=start, wakeups=wakeups, archive_reads=archive_reads)
        finally:
            asyncio.run(manager.shutdown(timeout=3))
            assert original == {p: p.read_bytes() for p in folder.iterdir()}
    assert not folder.exists()


def _request(http, method, path, *, actor="auditor", status=200, **options):
    response = http.client.request(method, path, headers={"Authorization": actor}, **options)
    assert response.status_code == status, response.text
    return response.json()


def _rate(http, mid, opinion, *, actor="owner", status=200, **fields):
    result = _request(http, "POST", "/api/conversation/message/update_opinion", actor=actor, status=status,
                      json={"message_id": mid, "opinion": opinion, **fields})
    if status == 200:
        assert result["code"] == 0 and result["data"] is True


def _history(http, cid=61):
    result = _request(http, "GET", f"/api/conversation/{cid}", actor="owner")
    return {int(item["message_id"]): item for item in result["data"][0]["message"]}


def _preview(http, source, **options):
    body = {"sources": [source, source], **options}
    return _request(http, "POST", "/api/evaluation-sets/trace-preview", json=body)


def test_evolution_reply_retired_route(http):
    path = "/api/evolution/tasks/from-trace"
    operation = _request(http, "GET", "/openapi.json")["paths"][path]["post"]
    assert operation["deprecated"] is True
    assert "422" in operation["responses"]
    first = {"conversation_id": 61, "assistant_message_id": 833, "reply_revision": 1, "feedback_revision": 0}
    second = {**first, "assistant_message_id": 835}
    for sources in ([first], [{**first, "assistant_message_id": 851}], [first, second]):
        result = _request(http, "POST", path, json={"sources": sources}, status=422)
        assert result["code"] == "160601" and result["details"] == {"reason": "manual_online_retired"}
        assert "offline" in result["message"].lower()
    malformed = _request(http, "POST", path, json={"sources": []}, status=422)
    assert malformed.get("details") != {"reason": "manual_online_retired"}
    assert not http.archive_reads and not http.wakeups


def test_evolution_reply_feedback(http):
    def value():
        item = _history(http)[833]
        return item["opinion_flag"], item["comment"], item["feedback_revision"]

    _rate(http, 833, "N", actor="auditor", status=404)
    _rate(http, 833, "N")
    assert value() == ("N", None, 1)
    _rate(http, 833, "N", comment="mixed")
    _rate(http, 833, "N")
    assert value() == ("N", "mixed", 2)
    branch = _request(http, "POST", "/api/conversation/branch", actor="owner",
                      json={"conversation_id": 61, "turn_index": 1, "source_message_id": 833})["data"]
    copied = [m for m in _history(http, branch["conversation_id"]).values() if m["role"] == "assistant"]
    assert len(copied) == 1 and copied[0]["message_id"] != 833
    for item in [copied[0], _history(http)[851]]:
        assert item["opinion_flag"] is None and item["comment"] is None and item["feedback_revision"] == 0
    _rate(http, 833, "N", comment="  ")
    assert value() == ("N", None, 3)
    _rate(http, 833, "N", comment="mixed")
    _rate(http, 833, "Y")
    assert value() == ("Y", None, 5)
    _rate(http, 833, None)
    assert value() == (None, None, 6)
    _rate(http, 851, "N")
    assert _history(http)[851]["opinion_flag"] == "N"
    source = {"conversation_id": 61, "assistant_message_id": 851, "reply_revision": 1, "feedback_revision": 1}
    result = _preview(http, source)
    assert not result["drafts"] and result["missing"][0]["reason"] == "trace_unavailable"
    _rate(http, 851, None)


def _records(http, **params):
    query = {"view": "conversation", "include_replies": True, **params}
    return _request(http, "GET", "/trajectory/records", params=query)["data"]


def _submit(http, case, *, actor="auditor", status=200, **options):
    return _request(http, "POST", "/api/evaluation-sets/trace-import", actor=actor, status=status,
                    json={"cases": [case], **options})


def test_evolution_reply_review_and_import(http):
    for mid, opinion, comment in [(833, "N", "mixed"), (835, "N", "missing"), (837, "Y", None),
                                  (839, "N", None), (841, "Y", "OK"), (843, "N", "mixed"), (845, "N", "mixed")]:
        _rate(http, mid, opinion, comment=comment)
    initial = _request(http, "GET", "/trajectory/records", params={"view": "conversation"})["data"]
    assert initial["total"] == 3 and "matched_reply_count" not in initial
    _request(http, "GET", "/trajectory/records", status=422,
             params={"view": "conversation", "include_replies": True, "agent_version_no": 7})
    all_agents = _records(http)
    assert all_agents["agent_version_options"] == [] and all_agents["summary"] == initial["summary"]
    assert all_agents["total"] == 3 and all_agents["matched_reply_count"] == 7
    assert _records(http, agent_id="43", page_size=1)["agent_version_options"] == [7, 6]
    metrics = _records(http, agent_id="42", page_size=1)
    assert metrics["total"] == 2 and metrics["matched_reply_count"] == 5
    assert metrics["agent_version_options"] == [8, 7] and len(metrics["items"]) == 1
    filters = {"agent_id": "42", "agent_version_no": 7, "opinion": "N", "has_comment": True}
    assert _records(http, **filters)["total"] == 1
    window = {"reply_started_from": http.start.isoformat(),
              "reply_started_to": (http.start + timedelta(minutes=1)).isoformat()}
    selected = _records(http, **filters, **window)
    assert selected["total"] == 1 and selected["matched_reply_count"] == 2
    row, = selected["items"]
    assert str(row["conversation_id"]) == "61" and row["root_agent_version_no"] == 8
    assert row["matched_reply_count"] == 2 and selected["agent_version_options"] == [8, 7]
    first, second = row["matched_replies"]
    assert (first["execution_count"], second["execution_count"]) == (2, 1)
    assert [item["agent_version_no"] for item in (first, second)] == [7, 7]
    assert _records(http, **{**filters, "agent_version_no": 8})["total"] == 0
    assert _records(http, **filters, reply_started_to=http.start.isoformat())["matched_reply_count"] == 1

    source = first["source"]
    assert source["assistant_message_id"] == 833
    events = len(http.wakeups)
    _request(http, "POST", "/api/evaluation-sets/trace-preview", json={"sources": [source]}, actor="dev", status=403)
    draft, = _preview(http, source)["drafts"]
    assert len(draft["execution_ids"]) == 2 and draft["agent_version_no"] == 7 and not draft["duplicate"]
    assert draft["answer"] == WRONG and draft["comment"] == "mixed" and not draft["label"]["answer"]
    assert draft["inputs"]["attachment_refs"][0].endswith("/attachments/transactions.csv")
    existing = _request(http, "POST", "/api/evaluation-sets", json={"name": "Empty set"})["data"]["evaluation_set_id"]
    assert not _preview(http, source, evaluation_set_id=existing)["drafts"][0]["duplicate"]
    assert len(http.wakeups) == events
    case = {"source": source, "inputs": draft["inputs"], "label": {"answer": EXPECTED}}
    _submit(http, case, status=422, evaluation_set_id=existing)
    case["review"] = "human_verified"
    _submit(http, case, actor="operator", status=403, evaluation_set_id=existing)
    tampered = {**case, "inputs": {**case["inputs"], "attachment_refs": ["https://example.test/foreign"]}}
    _submit(http, tampered, status=422, evaluation_set_id=existing)
    _rate(http, 833, "N", comment="needs currency subtotals")
    events = len(http.wakeups)
    _submit(http, case, status=409, evaluation_set_id=existing)
    with get_db_session() as session:
        assert session.scalar(select(EvaluationSetCase)) is None
        assert session.get(EvaluationSet, existing).case_count == 0
    refreshed = _records(http, **filters)["items"][0]["matched_replies"][0]["source"]
    assert refreshed["feedback_revision"] == source["feedback_revision"] + 1
    draft, = _preview(http, refreshed)["drafts"]
    assert draft["answer"] == WRONG and draft["comment"] == "needs currency subtotals"
    case.update(source=refreshed, inputs=draft["inputs"])
    new = _submit(http, case, new_set_name="Monthly")
    assert _preview(http, refreshed, evaluation_set_id=new["evaluation_set_id"])["drafts"][0]["duplicate"]
    assert not _preview(http, refreshed, evaluation_set_id=existing)["drafts"][0]["duplicate"]
    for result in [new, _submit(http, case, evaluation_set_id=existing)]:
        set_id = result["evaluation_set_id"]
        assert not result["skipped_sources"] and len(result["added_case_ids"]) == 1
        again = _submit(http, case, evaluation_set_id=set_id)
        assert again["added_case_ids"] == [] and again["skipped_sources"] == [refreshed]
        with get_db_session() as session:
            assert session.get(EvaluationSet, set_id).case_count == 1
            saved = session.get(EvaluationSetCase, result["added_case_ids"][0])
            assert saved.label["answer"] == EXPECTED and saved.inputs == draft["inputs"]
            assert "answer" not in saved.source_ref and "comment" not in saved.source_ref
            assert saved.source_ref["execution_ids"] == draft["execution_ids"]
    assert len(http.wakeups) == events
    for mid in (833, 835, 837, 839, 841, 843, 845):
        _rate(http, mid, None)
