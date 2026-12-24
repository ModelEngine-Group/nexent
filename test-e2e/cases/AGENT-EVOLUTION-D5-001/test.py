# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""D5. Re-check private evidence and write permissions across real Management and Ops transactions."""

import asyncio
import json
from contextlib import contextmanager
from datetime import datetime, timezone
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jiuwen_context_runtime import context_database, seed_agent
from sqlalchemy import func, select, update

from web.server.exception_handlers import register_exception_handlers
from contracts.constants import environment
from infrastructure.rdb.account_record import RolePermission, TenantGroupInfo, TenantGroupUser, UserAccount, UserTenant
from infrastructure.rdb.agent_record import AgentInfo, AgentRelation, AgentVersion
from infrastructure.rdb.mcp_execution_records import ToolInstance
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationRecord
from infrastructure.rdb.evaluation_ownership import AgentEvaluation
from infrastructure.rdb.skill_execution_records import SkillInfo, SkillInstance, SkillToolRelation
from infrastructure.rdb.trajectory.models import TrajectoryExecution
from management.api.conversation import management as chat
from management.api.evaluation import set as sets
from management.api.evolution import tasks
from management.db.evaluation.models import EvaluationSet, EvaluationSetCase
from management.db.evolution import repository
from management.db.evolution.models import EvolutionAttempt, EvolutionCandidate, EvolutionTask
from management.services.conversation import reply_trace, reply_wakeup
from management.services.evolution import material, runner
from management.services.evolution.preflight import digest
from nexent.core.concurrency import LanePolicy, ThreadManager
from ops.api.trajectory import routes as trajectory
from ops.db.trajectory.catalog import TrajectoryCatalog
from ops.db.trajectory.queries import ExecutionCatalog
from ops.services.trajectory.primitives import ReferenceStore
from ops.services.trajectory.inspection import TrajectoryService

CASE_ID = "AGENT-EVOLUTION-D5-001"
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D5")]
TENANT = "spike-tenant"
SECRET = "synthetic-private-" + uuid4().hex
TARGET = {"kind": "agent_version", "agent_id": 42, "base_version": 1}
ROLES = {"owner": ["USER"], "editor": ["ADMIN"], "reader": ["DEV"], "reviewer": ["OPS", "DEV"],
         "foreign": ["OPS", "DEV"]}
PROMPT = {"component": "prompt", "field_path": "agent_info.prompt", "before": "prior", "after": "derived"}
GUIDE = {"component": "skill_content", "field_path": "content", "before": "shared", "after": SECRET,
         "binding_id": 7, "skill_id": 7}
DRAFT = {"component": "new_skill", "field_path": "SKILL.md", "before": None,
         "after": {"name": "new-skill", "description": "New", "content": SECRET}}


def _tenant(user):
    return "other" if user == "foreign" else TENANT


def _role(user, roles):
    with get_db_session() as session:
        session.execute(update(UserAccount).where(UserAccount.user_id == user).values(user_roles=roles))
    ROLES[user] = roles


def _seed_task(session, delta, owner, cid, state, index):
    kind = "online" if cid else "offline"
    task = repository.create(
        session, EvolutionTask, owner, TENANT, kind=kind, title=SECRET if cid else "Shared", status="COMPLETED",
        trigger="manual", agent_id=42, base_version=1, conversation_id=cid,
        snapshot={"agent_name": "Fixture", "source": {"conversation_id": cid} if cid else {}},
        max_rounds=1, batch_size=1,
    )
    attempt = repository.create(
        session, EvolutionAttempt, owner, TENANT, task_id=task.task_id, phase="FULL_EVAL",
        result="ACCEPTED", attempt_no=1, target_ids=[1], report_refs={},
    )
    candidate = repository.create(
        session, EvolutionCandidate, owner, TENANT, attempt_id=attempt.attempt_id, status=state,
        content_digest=digest([delta]), validation={"full": {"report_evaluation_id": 25}, "destination": TARGET},
        approved_target=TARGET if state == "APPROVED" else None, approved_by="editor" if state == "APPROVED" else None,
        delta_ref=f"evolution/{TENANT}/{index}", cumulative_diff_ref=f"evolution/{TENANT}/{index}-changes",
    )
    task.selected_candidate_id = candidate.candidate_id
    if state == "APPROVED":
        session.add(AgentEvaluation(
            agent_evaluation_id=25, agent_id=42, agent_version_no=1, tenant_id=TENANT, evaluation_set_id=31,
            status="COMPLETED", evaluator_config={"evolution": dict(
                task_id=task.task_id, attempt_id=attempt.attempt_id, candidate_id=candidate.candidate_id, phase="FULL_EVAL",
            )},
        ))
        task.snapshot = dict(task.snapshot, dataset_ref="evolution/" + TENANT + "/cases",
                             core="jiuwen", asset_digest="fixture", runtime_build="fixture")
    return task.task_id, candidate.candidate_id


def _seed(engine):
    for model in (RolePermission, TenantGroupInfo, TenantGroupUser, AgentVersion, AgentRelation, ToolInstance, SkillInfo, SkillInstance,
                  SkillToolRelation, EvaluationSet,
                  EvaluationSetCase, AgentEvaluation, EvolutionTask, EvolutionAttempt, EvolutionCandidate):
        model.__table__.create(engine, checkfirst=True)
    seed_agent(engine)
    actor = "owner"
    run_id, tid = uuid4().hex, str(uuid4())
    with get_db_session() as session:
        session.execute(update(AgentInfo).values(group_ids="1", ingroup_permission="READ_ONLY", prompt="prior"))
        session.add(AgentVersion(agent_id=42, tenant_id=TENANT, version_no=1, created_by=actor))
        session.add(TenantGroupInfo(group_id=1, tenant_id=TENANT, group_name="Shared"))
        for user, roles in ROLES.items():
            session.add(UserAccount(user_id=user, user_email=user + "@example.test", user_roles=roles))
            if user != actor:
                session.add(UserTenant(user_id=user, tenant_id=_tenant(user)))
            if user != "foreign":
                session.add(TenantGroupUser(group_id=1, user_id=user))
        session.add(SkillInfo(skill_id=7, skill_name="refund", tenant_id=TENANT, skill_content="shared",
                              source="custom", group_ids="1", ingroup_permission="READ_ONLY", created_by="reader"))
        for cid, user in [(61, actor), (62, "reader")]:
            session.add(ConversationRecord(
                conversation_id=cid, created_by=user, agent_id=42, conversation_title=SECRET if cid == 61 else "Other",
                workbench_config_version=1, workbench_config={"schema_version": 4, "mode": "generic_chat"},
            ))
        session.add(ConversationMessage(conversation_id=61, message_id=11, message_role="user", created_by=actor,
                                        message_content=SECRET, message_index=1, minio_files=json.dumps([
                                            {"object_name": "attachments/" + SECRET, "name": SECRET}])))
        session.add(ConversationMessage(
            conversation_id=61, message_id=12, message_role="assistant", message_content=SECRET, created_by=actor,
            message_index=2, source_user_message_id=11, source_run_id=run_id,
        ))
        session.add(TrajectoryExecution(
            trajectory_id=tid, source_run_id=run_id, conversation_id=61, turn_no=1, agent_id=42, agent_version_no=1,
            status="success", created_by=actor, started_at=datetime.now(timezone.utc),
        ))
        approved = _seed_task(session, PROMPT, actor, None, "APPROVED", 0)
        online = _seed_task(session, GUIDE, actor, 61, "DRAFT", 1)
        draft = _seed_task(session, DRAFT, actor, 61, "DRAFT", 2)
        validated = _seed_task(session, PROMPT, actor, None, "VALIDATED", 3)
    return SimpleNamespace(tid=tid, approved=approved, online=online, draft=draft, validated=validated)


@pytest.fixture
def scenario(monkeypatch):
    with context_database(monkeypatch) as engine:
        state = _seed(engine)
        state.archive_reads = []
        events = []
        original_roles = ROLES.copy()

        class Archive:
            def __init__(self, root, *, authorize, **options):
                self.authorize = authorize

            @contextmanager
            def _session(self, identity, *, read_only):
                state.archive_reads.append(identity.conversation_id)
                self.authorize(identity)
                assert read_only and str(identity.conversation_id) == "61"
                yield SimpleNamespace(read_json=lambda _: {"runs": [{
                    "trajectory_id": state.tid, "capture_state": "ready", "root_agent_id": "42",
                    "publication_no": 1, "root_agent_version_no": 1, "business_status": "completed",
                }]})

        def read_material(key):
            name = key.split("/")[-1]
            if name == "cases":
                return BytesIO(b'{"cases":[{"evaluation_set_case_id":1,"inputs":{"query":"test"}}]}')
            delta = [PROMPT, GUIDE, DRAFT, PROMPT][int(name.split("-")[0])]
            return BytesIO(json.dumps([delta] if name.endswith("-changes") else delta).encode())

        monkeypatch.setattr(material, "get_file_stream", read_material)
        monkeypatch.setattr(reply_trace, "TrajectoryFileStore", Archive)
        monkeypatch.setattr(environment, "TRAJECTORY_READ_ENABLED", True)
        monkeypatch.setattr(reply_wakeup, "notify_reply", lambda *args: events.append("notify"))
        monkeypatch.setattr(runner, "dispatch", lambda *args: events.append("model"))
        catalog = TrajectoryCatalog()
        monkeypatch.setattr(catalog, "names", lambda tenants: {tenant: "Test" for tenant in tenants})
        ops = TrajectoryService(None, catalog, ReferenceStore(), execution_catalog=ExecutionCatalog())
        monkeypatch.setattr(trajectory, "get_service", lambda: ops)
        monkeypatch.setattr(trajectory, "get_current_user_context", lambda name: (name, _tenant(name), ROLES[name]))
        monkeypatch.setattr(tasks, "get_current_user_info", lambda name, req: (name, _tenant(name), ROLES[name]))
        for module in (chat, sets):
            monkeypatch.setattr(module, "get_current_user_id", lambda name: (name, _tenant(name)))

        app = FastAPI()
        register_exception_handlers(app)
        for router in (chat.router, sets.router, tasks.router):
            app.include_router(router, prefix="/api")
        app.include_router(trajectory.router)
        manager = ThreadManager(CASE_ID, {lane: LanePolicy(lane, 2, 2) for lane in ("control-io", "trajectory-read")})
        manager.start()
        app.state.thread_manager = manager
        monkeypatch.setattr(sets, "config_thread_manager", manager)
        try:
            with TestClient(app) as client:
                def request(user, path, status=200, body=None, **params):
                    result = client.request("POST" if body is not None else "GET", path, json=body,
                                            headers={"Authorization": user}, params=params)
                    assert result.status_code == status, result.text
                    if status != 200 or user not in ("owner", "reviewer"):
                        assert SECRET not in result.text
                    return result.json()

                state.request = request
                state.events = events
                yield state
        finally:
            ROLES.update(original_roles)
            asyncio.run(manager.shutdown(timeout=3))


def test_evolution_access_private_evidence(scenario):
    call = scenario.request
    vote = "/api/conversation/message/update_opinion"
    feedback = {"message_id": 12, "opinion": "N", "comment": SECRET}
    call("owner", vote, body=feedback)
    original_events = scenario.events.copy()
    source = {"conversation_id": 61, "assistant_message_id": 12, "reply_revision": 1, "feedback_revision": 1}
    preview = "/api/evaluation-sets/trace-preview"
    body = {"sources": [source]}
    allowed = call("reviewer", preview, body=body)
    assert allowed["drafts"][0]["answer"] == SECRET
    _role("reviewer", ["DEV"])
    for user in ("reader", "reviewer", "foreign"):
        foreign = user == "foreign"
        call(user, vote, 404, {**feedback, "comment": "overwritten"})
        records = call(user, "/trajectory/records", 200 if foreign else 403, view="conversation", include_replies=True)
        if foreign:
            assert not records["data"]["matched_reply_count"]
        call(user, "/trajectory/conversations/61/export", 404 if foreign else 403, {})
        result = call(user, preview, 200 if foreign else 403, body)
        if foreign:
            assert not result["drafts"]
        export_case = {"source": source, "inputs": {"query": "review"}, "label": {"answer": "yes"},
                       "review": "human_verified"}
        call(user, "/api/evaluation-sets/trace-import", 404 if foreign else 403,
             {"cases": [export_case], "new_set_name": "Rejected export"})
        offline = {"title": "Restricted task", "agent_id": 42, "agent_version_no": 1,
                   "evaluation_set_id": 31, "primary_evaluator_id": 5, "focus_case_ids": [1]}
        for route, payload in (("/preview", offline), ("", {**offline, "config_digest": "prior-preview"})):
            denied = call(user, "/api/evolution/tasks" + route, 404 if foreign else 403, payload)
            if not foreign:
                assert denied["details"]["reason"] == "agent_edit_required"
    assert scenario.events == original_events
    with get_db_session() as session:
        assert session.get(ConversationMessage, 12).opinion_comment == SECRET
        assert session.scalar(select(func.count()).select_from(EvaluationSetCase)) == 0
        assert session.scalar(select(func.count()).select_from(EvolutionTask)) == 4
    _role("reviewer", ["OPS", "DEV"])
    assert call("reviewer", preview, body=body)["drafts"] == allowed["drafts"]


def test_evolution_access_retired_route(scenario):
    source = {"conversation_id": 61, "assistant_message_id": 12, "reply_revision": 1, "feedback_revision": 0}
    allowed = scenario.request("reviewer", "/api/evaluation-sets/trace-preview", body={"sources": [source]})
    assert allowed["drafts"][0]["answer"] == SECRET
    reads = scenario.archive_reads.copy()
    assert reads
    path = "/api/evolution/tasks/from-trace"
    refusal = scenario.request("reviewer", path, 422, {"sources": [source]})
    assert refusal["code"] == "160601" and refusal["details"] == {"reason": "manual_online_retired"}
    _role("reviewer", ["DEV"])
    for user in ("reader", "reviewer", "foreign"):
        for selected in (source, {**source, "assistant_message_id": 999}):
            assert scenario.request(user, path, 422, {"sources": [selected]}) == refusal
    assert scenario.archive_reads == reads and not scenario.events
    with get_db_session() as session:
        assert session.scalar(select(func.count()).select_from(EvolutionTask)) == 4
        assert session.scalar(select(func.count()).select_from(EvaluationSetCase)) == 0
    _role("reviewer", ["OPS", "DEV"])
    assert scenario.request("reviewer", "/api/evaluation-sets/trace-preview", body={"sources": [source]}) == allowed


def test_evolution_access_release_rechecks(scenario, monkeypatch):
    call = scenario.request
    approved = f"/api/evolution/candidates/{scenario.approved[1]}"
    validated = f"/api/evolution/candidates/{scenario.validated[1]}"
    body = {"content_digest": digest([PROMPT]), "target": TARGET}
    assert "publish" in call("editor", approved)["actions"]
    _role("editor", ["DEV"])
    call("editor", approved + "/publish", 403, body)
    assert call("reader", validated)["delta"]["restricted"]
    call("reader", validated + "/approve", 403, body)
    call("foreign", approved, 404)
    _role("editor", ["ADMIN"])
    with get_db_session() as session:
        session.execute(update(AgentInfo).where(AgentInfo.version_no == 0).values(prompt="Independent edit"))
    from management.services.evolution import execution

    async def prepared_environment(**kwargs):
        assert kwargs["agent_id"] == 42 and kwargs["agent_version_no"] == 1
        return dict(asset_digest="fixture", core="jiuwen", runtime_build="fixture")

    monkeypatch.setattr(execution, "freeze_execution", prepared_environment)
    denied = call("editor", approved + "/publish", 409, body)
    assert denied["details"]["reason"] == "draft_changed"
    with get_db_session() as session:
        assert session.scalar(select(AgentInfo.prompt).where(AgentInfo.version_no == 0)) == "Independent edit"
        assert session.scalar(select(AgentInfo.prompt).where(AgentInfo.version_no == 1)) == "prior"
        assert session.scalar(select(func.count()).select_from(AgentVersion)) == 1
        assert session.get(EvolutionCandidate, scenario.approved[1]).status == "APPROVED"
        assert session.get(EvolutionCandidate, scenario.validated[1]).status == "VALIDATED"
    assert "publish" in call("editor", approved)["actions"]
    assert not scenario.events


def test_evolution_access_skill_scope(scenario):
    call = scenario.request
    guide = f"/api/evolution/candidates/{scenario.online[1]}"
    draft = f"/api/evolution/candidates/{scenario.draft[1]}"
    assert call("owner", guide)["delta"]["after"] == SECRET
    for user in ("reader", "editor", "foreign"):
        call(user, guide, 404)
        call(user, f"/api/evolution/tasks/{scenario.online[0]}", 404)
        listing = call(user, "/api/evolution/tasks", kind="online")
        assert listing["total"] == 0 and listing["pending_count"] == 0
    request = {"evaluation_set_id": 31, "primary_evaluator_id": 5}
    call("owner", guide + "/validate", 403, {
        **request, "content_digest": digest([GUIDE]), "target": {**TARGET, "binding_id": 7}, "target_case_ids": [1],
    })
    call("owner", draft + "/validate", 403, {
        **request, "content_digest": digest([DRAFT]),
        "target": {"kind": "workbench_mount", "conversation_id": 62, "expected_version": 1},
        "case_groups": {"positive": [1], "varied_input": [2], "negative": [3], "regression": [4]},
    })
    with get_db_session() as session:
        assert session.get(SkillInfo, 7).skill_content == "shared"
        assert session.get(ConversationRecord, 62).workbench_config_version == 1
        assert session.get(EvolutionCandidate, scenario.online[1]).status == "DRAFT"
    assert call("owner", guide)["actions"] and not scenario.events
