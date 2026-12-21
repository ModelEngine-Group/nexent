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
from sqlalchemy import select, text

from backend.http.server.exception_handlers import register_exception_handlers
from contracts.constants import environment
from infrastructure.rdb.account_record import UserAccount, UserTenant
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_projection_receipt import ConversationProjectionReceipt
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationRecord
from infrastructure.rdb.evaluation_ownership import AgentEvaluation
from infrastructure.rdb.trajectory.models import TrajectoryExecution
from infrastructure.rdb.trajectory.repository import ExecutionRepository
from infrastructure.trace.trajectory_store import CaptureIdentity, TrajectoryFileStore
from management.api.conversation import conversation_management as chat
from management.api.evaluation import evaluation_set as sets
from management.api.evolution import tasks
from management.db.evaluation.models import EvaluationSet, EvaluationSetCase
from management.services.conversation import reply_trace, reply_wakeup
from nexent.core.concurrency import LanePolicy, ThreadManager
from ops.api import trajectory
from ops.db.trajectory.catalog import TrajectoryCatalog
from ops.db.trajectory.queries import ExecutionCatalog
from ops.services.trajectory.legacy_feedback import backfill_identity
from ops.services.trajectory.primitives import ReferenceStore
from ops.services.trajectory.projection import Projector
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
                yield SimpleNamespace(client=client, start=start, wakeups=wakeups, archive_reads=archive_reads, service=service)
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
    _rate(http, 833, None, feedback_revision=6)
    _rate(http, 833, "Y", reply_revision=1, feedback_revision=5, status=409)
    assert value() == (None, None, 6)
    assert http.wakeups == [
        ({"conversation_id": 61, "assistant_message_id": 833, "reply_revision": 1,
          "feedback_revision": revision}, "owner", TENANT)
        for revision in range(1, 7)
    ]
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


def test_evolution_reply_conversation_search(http):
    with get_db_session() as session:
        session.get(ConversationRecord, 61).conversation_title = "月报_10% Audit"
        session.get(ConversationRecord, 62).conversation_title = "月报A100 Audit"
        session.get(ConversationRecord, 63).conversation_title = "日结"
    initial = _records(http)
    pages = [_records(http, conversation_query=" 月报 ", page=i, page_size=1) for i in (1, 2)]
    assert {page["items"][0]["conversation_id"] for page in pages} == {"61", "62"}
    for page in pages:
        assert page["total"] == 2 and page["matched_reply_count"] == 5
        assert page["summary"] == initial["summary"]
    assert _records(http, conversation_query="audit")["total"] == 2
    assert _records(http, conversation_query="_10%")["matched_reply_count"] == 3
    assert _records(http, conversation_query="6")["total"] == 3
    assert _records(http, conversation_query="62")["matched_reply_count"] == 2
    assert _records(http, conversation_query="月报", agent_id="43")["total"] == 0
    assert _records(http, conversation_id="61", conversation_query="月报")["total"] == 1
    assert _records(http, id_query="月报")["total"] == 0
    assert _records(http, conversation_query="不存在")["total"] == 0
    _request(http, "GET", "/trajectory/records", status=422, params={"conversation_query": "月" * 201})
    _request(http, "GET", "/trajectory/records", actor="dev", status=403, params={"conversation_query": "月报"})
    assert not http.archive_reads and not http.wakeups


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
    _rate(http, 833, "Y")
    changed = {**refreshed, "feedback_revision": refreshed["feedback_revision"] + 1}
    assert _preview(http, changed, evaluation_set_id=existing)["drafts"][0]["duplicate"]
    other = second["source"]
    other_draft, = _preview(http, other)["drafts"]
    batch = [{**case, "source": changed}, {**case, "source": other, "inputs": other_draft["inputs"]}]
    body = {"evaluation_set_id": existing, "cases": batch}
    path = "/api/evaluation-sets/trace-import"
    with get_db_session() as session:
        session.scalar(select(UserAccount).where(UserAccount.user_id == "auditor")).user_roles = ["OPS"]
    _request(http, "POST", path, json=body, status=403)
    with get_db_session() as session:
        assert session.get(EvaluationSet, existing).case_count == 1
        session.scalar(select(UserAccount).where(UserAccount.user_id == "auditor")).user_roles = ROLES["auditor"]
    mixed = _request(http, "POST", path, json=body)
    assert mixed["skipped_sources"] == [changed] and len(mixed["added_case_ids"]) == 1
    again = _request(http, "POST", path, json=body)
    assert again["added_case_ids"] == [] and again["skipped_sources"] == [changed, other]
    with get_db_session() as session:
        saved = session.get(EvaluationSetCase, mixed["added_case_ids"][0])
        assert saved.source_ref["assistant_message_id"] == other["assistant_message_id"]
        session.get(ConversationMessage, 833).reply_revision += 1
    revised = {**changed, "reply_revision": 2}
    fresh, = _preview(http, revised, evaluation_set_id=existing)["drafts"]
    assert not fresh["duplicate"]
    pending = {**case, "source": revised, "inputs": {**fresh["inputs"], "context": "Prior month"},
               "label": {"answer": "  "}}
    added = _submit(http, pending, evaluation_set_id=existing)
    assert not added["skipped_sources"] and len(added["added_case_ids"]) == 1
    with get_db_session() as session:
        saved = session.get(EvaluationSetCase, added["added_case_ids"][0])
        assert saved.label["answer"] == "" and saved.inputs["context"] == "Prior month"
        assert saved.source_ref["reviewed_by"] and saved.source_ref["reviewed_at"]
        assert session.get(EvaluationSet, existing).case_count == 3
    for mid in (833, 835, 837, 839, 841, 843, 845):
        _rate(http, mid, None)


def test_evolution_reply_segment_filters_and_task_preview(http, monkeypatch):
    _rate(http, 833, "Y")
    _rate(http, 835, "N")
    before_preview = list(http.wakeups)
    with get_db_session() as session:
        runs = session.scalars(select(TrajectoryExecution).where(
            TrajectoryExecution.conversation_id == 61
        ).order_by(TrajectoryExecution.turn_no)).all()
        runs[0].models, runs[0].duration_ms, runs[0].total_tokens = ["model-A"], 0, 0
        runs[1].models, runs[1].duration_ms, runs[1].total_tokens = ["model-B", "model-C"], 2310, 1504
        runs[0].status = "error"
        runs[1].agent_version_no = 8
        runs[2].agent_id = 43
        runs[2].agent_version_no = 8
        runs[2].status = "error"
        tid = str(uuid.uuid4())
        session.add(TrajectoryExecution(trajectory_id=tid, source_run_id=uuid.uuid4().hex, conversation_id=61,
                                        turn_no=5, agent_id=42, agent_version_no=0, status="success",
                                        models=["standalone"], duration_ms=790, total_tokens=55,
                                        started_at=http.start + timedelta(minutes=5), created_by="owner"))
    scoped = dict(conversation_id="61", agent_id="42")
    assert _records(http, **scoped, agent_version_no=8, reply_status="error")["total"] == 0
    assert _records(http, **scoped, agent_version_no=7, opinion="N")["total"] == 0
    result = _records(http, **scoped, agent_version_no=8, reply_status="success", opinion="Y", has_comment=False)
    assert (result["total"], result["matched_reply_count"]) == (1, 1)
    assert result["agent_version_options"] == [8, 7, 0]
    row, = result["items"]
    assert row["status"] == "success" and row["root_agent_version_no"] == 0
    reply, = row["matched_replies"]
    assert reply["question_preview"] == ASK
    assert [(s["models"], s["duration_ms"], s["total_tokens"]) for s in reply["segments"]] == [
        (["model-A"], 0, 0), (["model-B", "model-C"], 2310, 1504),
    ]
    assert reply["source"]["assistant_message_id"] == 833
    assert [(s["agent_version_no"], s["status"]) for s in reply["segments"]] == [(7, "error"), (8, "success")]
    assert _records(http, **scoped, agent_version_no=7, reply_status="error", opinion="Y")["matched_reply_count"] == 1
    independent = _records(http, **scoped, agent_version_no=0)
    assert independent["matched_reply_count"] == 0 and independent["total"] == 1
    execution, = independent["items"][0]["independent_executions"]
    assert execution["trajectory_id"] == tid and "assistant_message_id" not in execution
    assert (execution["models"], execution["duration_ms"], execution["total_tokens"]) == (["standalone"], 790, 55)
    assert not http.archive_reads
    run = {"trajectory_id": tid, "publication_no": 1, "capture_state": "ready",
           "confirmed_sha256": "test", "source_message_id": "832"}
    manifest = {"runs": [run], "cleanup_version": 0, "publication_no": 1}
    monkeypatch.setattr(http.service.archive, "manifest", lambda row: manifest)
    path = "/trajectory/conversations/61"
    params = {"include": "round_inputs", "trajectory_ids": [tid]}
    preview_row, = _request(http, "GET", path, params=params)["data"]["items"]
    assert preview_row["question_preview"] == ASK and preview_row["trajectory_id"] == tid
    run["source_message_id"] = "838"  # Another conversation owned by the same user.
    assert _request(http, "GET", path, params=params)["data"]["items"][0]["question_preview"] is None
    _request(http, "GET", path, params=params, actor="dev", status=403)
    _request(http, "GET", path, params={**params, "trajectory_ids": [tid] * 11}, status=422)
    assert _records(http, **scoped, agent_version_no=0, opinion="none")["total"] == 0
    assert _records(http, **scoped, opinion="none", has_comment=False)["matched_reply_count"] == 1
    later = dict(reply["source"], assistant_message_id=835)
    preview = _preview(http, later, purpose="task")
    draft, = preview["drafts"]
    assert ASK in draft["inputs"]["context"] and WRONG in draft["inputs"]["context"]
    assert draft["label"]["answer"] == "" and draft["answer"] == WRONG
    assert http.wakeups == before_preview
    with get_db_session() as session:
        assert session.scalar(select(EvaluationSetCase)) is None and session.scalar(select(EvaluationSet)) is None


def _legacy_root(cid, tid, turn_id, run_id):
    attrs = {
        "tenant.id": TENANT, "nexent.owner_user_id": "owner", "conversation.id": str(cid),
        "session.id": str(cid), "nexent.trace_id": str(cid), "nexent.trajectory_id": tid,
        "nexent.turn_id": turn_id, "openinference.span.kind": "AGENT", "nexent.agent_run_id": run_id,
        "nexent.record_id": "root", "nexent.availability.source_message_id": "not_captured",
        "metadata": json.dumps({"agentos_run_id": run_id, "is_debug": False,
                                "conversation_id": cid, "tenant_id": TENANT}),
    }
    span = {
        "traceId": "a" * 32, "spanId": "b" * 16, "name": "root",
        "startTimeUnixNano": "1000000000", "endTimeUnixNano": "2000000000",
        "attributes": [{"key": k, "value": {"stringValue": v}} for k, v in attrs.items()]
                      + [{"key": "nexent.trajectory.root", "value": {"boolValue": True}}],
    }
    return [{"resourceSpans": [{"scopeSpans": [{"spans": [span]}]}]}]


@pytest.mark.parametrize("run_only", [False, True])
def test_evolution_reply_legacy_feedback(http, monkeypatch, tmp_path, run_only):
    migration = Path(__file__).resolve().parents[3] / "deploy/sql/migrations/v2.9.2_003_trajectory_reply_links.sql"
    with get_db_session() as session:
        # Restore the previous schema on this disposable database, then exercise migration replay.
        session.execute(text("ALTER TABLE nexent.trajectory_execution_t DROP COLUMN legacy_tenant_id, "
                             "DROP COLUMN legacy_user_message_id, DROP COLUMN legacy_assistant_message_id"))
        for _ in range(2):
            session.execute(text(migration.read_text(encoding="utf8")))
    store = TrajectoryFileStore(tmp_path / "archive", authorize=lambda _: None)
    repository = ExecutionRepository()
    executions = {}
    run_ids = {}
    with get_db_session() as session:
        for cid, mid in ((61, 920), (62, 930)):
            tid = str(uuid.uuid4())
            identity = CaptureIdentity(TENANT, "owner", str(cid), "42")
            executions[cid] = (identity, tid)
            turn_id, run_ids[cid] = str(uuid.uuid4()), uuid.uuid4().hex
            with store.start(identity, tid, turn_id, core_type="smolagents",
                             source_message_id=None if run_only else str(mid), turn_no=25, started_at=http.start) as writer:
                if run_only:
                    writer.append(_legacy_root(cid, tid, turn_id, run_ids[cid]),
                                  batch_id=str(uuid.uuid4()), expected_offset=0)
                writer.finish("completed")
            for index, role in enumerate(("user", "assistant")):
                session.add(ConversationMessage(
                    conversation_id=cid, created_by="owner", message_id=mid + index,
                    message_index=20 + index, message_role=role, message_content=ASK if not index else WRONG,
                ))
            session.add(TrajectoryExecution(
                conversation_id=cid, created_by="owner", trajectory_id=tid, turn_no=25,
                agent_id=42, agent_version_no=7, status="success", started_at=http.start,
            ))
    if run_only:
        # A verified root alone cannot identify an assistant message.
        assert backfill_identity(store, repository, executions[61][0], apply=True) == 0
        with get_db_session() as session:
            for cid, mid in ((61, 921), (62, 931)):
                session.add(ConversationProjectionReceipt(
                    run_id=run_ids[cid], message_id=mid, tenant_id=TENANT, created_by="owner",
                    unit_ids={}, payload_sha256="a" * 64,
                ))
        identity, tid = executions[61]
        for field, invalid, correct in (("tenant_id", "other", TENANT), ("created_by", "other", "owner"),
                                        ("delete_flag", "Y", "N")):
            with get_db_session() as session:
                setattr(session.get(ConversationProjectionReceipt, run_ids[61]), field, invalid)
            assert backfill_identity(store, repository, identity, apply=True) == 0
            with get_db_session() as session:
                setattr(session.get(ConversationProjectionReceipt, run_ids[61]), field, correct)
        assert repository.link_legacy_replies(
            identity, [{"tid": tid, "turn_no": 25, "run_id": run_ids[62]}], apply=True,
        ) == 0
    # A different conversation's question must not bind, even for the same owner.
    identity, tid = executions[62]
    assert repository.link_legacy_replies(identity, [{"tid": tid, "turn_no": 25, "question_id": 920}], apply=True) == 0
    wrong_tenant = CaptureIdentity("another", "owner", "62", "42")
    assert repository.link_legacy_replies(wrong_tenant, [{"tid": tid, "turn_no": 25, "question_id": 930}], apply=True) == 0
    for cid, mid in ((61, 920), (62, 930)):
        identity, tid = executions[cid]
        before = store.manifest(identity)
        assert backfill_identity(store, repository, identity, apply=False) == 1
        with get_db_session() as session:
            assert session.get(TrajectoryExecution, tid).legacy_assistant_message_id is None
        if run_only and cid == 62:
            # A publication can arrive before the scheduled scan. Reuse the verified cached root.
            projector = Projector(store, repository)
            projector.sync(identity, trajectory_id=tid)
            projector.sync(identity)
        else:
            assert backfill_identity(store, repository, identity, apply=True) == 1
        assert backfill_identity(store, repository, identity, apply=True) == 0
        assert store.manifest(identity) == before
        with get_db_session() as session:
            record = session.get(TrajectoryExecution, tid)
            assert (record.legacy_tenant_id, record.legacy_user_message_id, record.legacy_assistant_message_id) == (
                TENANT, mid, mid + 1,
            )
            assert record.source_run_id is None and record.turn_no == 25
            message = session.get(ConversationMessage, mid + 1)
            assert message.source_run_id is None and message.message_content == WRONG and not message.feedback_revision
    monkeypatch.setattr(http.service.archive, "manifest", lambda _: pytest.fail("List must use PostgreSQL only"))
    for mid in (921, 931):
        _rate(http, mid, "N", comment="Needs work")
    assert _history(http)[921]["opinion_flag"] == "N"
    assert _records(http, opinion="N")["total"] == 0
    opts = dict(include_legacy_feedback=True)
    row, = _records(http, **opts, conversation_id="61")["items"]
    segment, = row["independent_executions"]
    assert segment["feedback"] == {
        "opinion_flag": "N", "has_comment": True, "comment_preview": "Needs work",
        "question_preview": ASK, "answer_preview": WRONG,
    }
    assert "source" not in segment and "_legacy" not in segment
    for page in (1, 2):
        result = _records(http, **opts, opinion="N", has_comment=True, page=page, page_size=1)
        assert result["total"] == result["independent_execution_count"] == 2
        assert result["matched_reply_count"] == 0
        assert len(result["items"]) == 1
    assert _records(http, **opts, opinion="N", reply_started_from=http.start.isoformat())["total"] == 2
    later = (http.start + timedelta(seconds=1)).isoformat()
    assert _records(http, **opts, opinion="N", reply_started_from=later)["total"] == 0
    assert _records(http, **opts, opinion="N", agent_id="42", agent_version_no=8)["total"] == 0
    _rate(http, 921, "Y")
    assert _records(http, **opts, opinion="Y", has_comment=False)["total"] == 1
    assert _records(http, **opts, opinion="Y", has_comment=True)["total"] == 0
    _rate(http, 921, None)
    assert _records(http, **opts, opinion="Y")["total"] == 0
    result = _records(http, **opts, opinion="none", conversation_id="61")
    assert result["items"][0]["independent_executions"][0]["feedback"]["opinion_flag"] is None
    with get_db_session() as session:
        session.add(ConversationMessage(conversation_id=62, created_by="owner", message_id=932,
                                        message_index=21, message_role="assistant", message_content=WRONG))
    assert _records(http, **opts, opinion="N")["total"] == 0
    assert not http.archive_reads and not http.wakeups
