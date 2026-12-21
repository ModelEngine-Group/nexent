# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""AGENT-EVOLUTION-D2-001 exercises public task transitions and real PostgreSQL history."""

import asyncio
import json
import sys
from copy import deepcopy
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jiuwen_context_runtime import context_database
from nexent.core.concurrency import LanePolicy, ThreadManager
from sqlalchemy import select

from backend.http.server.exception_handlers import register_exception_handlers
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.conversation_record import ConversationMessage, ConversationRecord
from management import thread_management
from management.api.conversation import conversation_management as chat
from management.api.evolution import tasks
from management.db.evolution.models import EvolutionAttempt, EvolutionCandidate, EvolutionTask
from management.services.agent import authorization
from management.services.evolution import context, execution, material, runner, views
from management.services.evolution.execution import execute_phase

pytestmark = [pytest.mark.case_id("AGENT-EVOLUTION-D2-001"), pytest.mark.stage("D2")]
ROOT = "/api/evolution/tasks"
TENANT = "spike-tenant"
BASE = dict(title="Currency drill", agent_id=42, agent_version_no=7, evaluation_set_id=10,
            primary_evaluator_id=11, max_rounds=2, case_ids=[1, 2])
FIELDS = {"prompt", "skill_description", "skill_content", "tool_description", "tool_parameter_description",
          "tool_config"}


class Runtime:
    """Control only owned resources, model answers and the point at which queued work starts."""

    def __init__(self):
        self.cases = [
            dict(evaluation_set_case_id=i, session_id="monthly", turn_order=i,
                 inputs={"query": f"Q{i}"}, label={"answer": f"A{i}"})
            for i in (1, 2)
        ]
        self.cases.append(dict(evaluation_set_case_id=3, inputs={"query": "unchecked"}, label={"answer": ""},
                               source_ref={"conversation_id": 5, "assistant_message_id": 7}))
        self.rule = dict(status="PUBLISHED", score_range_min=0, score_range_max=1, rubric="original")
        self.tools = [
            dict(enabled=True, tool_instance_id=101, tool_id=31, params={}),
            dict(enabled=True, tool_instance_id=102, tool_id=32, params={"top_k": 3, "private": "opaque"}),
            dict(enabled=False, tool_instance_id=103, tool_id=33, params={"top_k": 9}),
        ]
        self.catalog = {
            31: dict(tool_id=31, name="payments", description="Read ledger",
                     inputs={"amount": {"type": "integer", "description": "Payment in cents"}}),
            32: dict(tool_id=32, name="search", description="Find receipts"),
        }
        self.agent = dict(agent_id=42, version_no=7, name="Finance", tenant_id=TENANT, prompt="Calculate totals")
        self.skill = True
        self.objects, self.pending, self.reports, self.actions = {}, [], [], []
        self.bad_report, self.full_score = False, False
        self.on_phase = None

    def save(self, tenant, category, value):
        key = f"{tenant}/{category}/{len(self.objects)}"
        self.objects[key] = json.dumps(value)
        return key

    async def frozen(self, **args):
        resource = dict(tools=[{"parameters": {"instance_id": b["tool_instance_id"]}} for b in self.tools],
                        skill_refs=[{"instance_id": 201}] if self.skill else [])
        resource["evaluation_options"] = {"context_budget_snapshot": {"input_budget": 4096}}
        return dict(core="smolagents", runtime_build="test", model_ref={"model_id": 4},
                    prepared={"resource": resource, "input_budget": 4096}, attachments={}, asset_digest="frozen")

    async def proposal(self, snapshot, parent, changes, tenant, generating, *, user, record):
        if all(row["passed"] for row in parent["cases"]):
            return {"reason": "no_issue"}
        ids = [next(row["case_id"] for row in reversed(parent["cases"]) if not row["passed"])]
        if not generating(ids):
            return None
        component, value = self.actions.pop(0) if self.actions else ("prompt", "Subtotal by ISO currency")
        target = next(item for item in snapshot["targets"] if item["component"] == component)
        return {"target": target, "value": value, "rationale": "Distinguish currencies", "analysis": ids}

    async def execute(self, *, phase, snapshot, case_ids=None, cumulative_diff=None, **other):
        if self.on_phase:
            self.on_phase()
        ids = case_ids or snapshot["case_ids"]
        self.reports.append((phase, deepcopy(snapshot), ids))
        invalid = self.bad_report
        self.bad_report = False
        changes = [c["after"] for c in cumulative_diff or []]
        improved = bool(changes) and changes != ["wrong"]
        rows = []
        for case_id in ids:
            passed = self.full_score or (improved and (case_id == 2 or len(changes) == 2))
            rows.append(dict(case_id=case_id, quality_score=float(passed), passed=passed,
                             required_passed=True, status="INVALID" if invalid else "VALID",
                             receipt={"execution_id": f"user-{case_id}"}))
        return dict(status="INVALID" if invalid else "VALID", report_ref=len(self.reports), cases=rows,
                    agent_runs=len(execution.expand_cases(snapshot["cases"], ids)))

    def drain(self):
        operation, task_id, user, tenant, *args = self.pending.pop(0)
        try:
            asyncio.run(operation(task_id, *args, user, tenant))
        except ValueError as exc:
            runner.on_error(task_id, user, tenant, exc)
        return self.get(task_id)

    def request(self, path, *, body=None, expected=200):
        response = self.client.request("GET" if body is None else "POST", path, json=body)
        assert response.status_code == expected, response.text
        return response.json()

    def preview(self, expected=200, **values):
        return self.request(ROOT + "/preview", body={**BASE, **values}, expected=expected)

    def start(self, *, digest=None, expected=202, **values):
        digest = digest or self.preview(**values)["config_digest"]
        result = self.request(ROOT, body={**BASE, **values, "config_digest": digest}, expected=expected)
        if expected == 202:
            return result["task_id"]

    def get(self, task_id):
        return self.request(f"{ROOT}/{task_id}")


@pytest.fixture
def proposal_manager(monkeypatch):
    # The isolated API application does not start Management's normal lifespan.
    lane = "background-service"
    manager = ThreadManager("evolution-http-test", {lane: LanePolicy(name=lane, max_workers=1, max_queue_size=1)})
    monkeypatch.setattr(thread_management, "config_thread_manager", manager)
    manager.start()
    try:
        yield
    finally:
        assert not asyncio.run(manager.shutdown(timeout=10)).stuck_execution_ids


@pytest.fixture
def runtime(monkeypatch, proposal_manager):
    from management.services.evolution import trace_agent

    monkeypatch.setattr(trace_agent, "ask_json", AsyncMock(return_value={"unresolved": [], "unsupported": [], "conflicts": []}))
    state = Runtime()
    original = deepcopy(state.agent)
    with context_database(monkeypatch) as engine:
        from management.db.evaluation.sets import EvaluationSet, EvaluationSetCase
        for model in (EvolutionTask, EvolutionAttempt, EvolutionCandidate, EvaluationSet, EvaluationSetCase):
            model.__table__.create(engine, checkfirst=True)
        with get_db_session() as session:
            session.add(ConversationRecord(conversation_id=777, conversation_title="Independent", created_by="owner"))
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(chat.router, prefix="/api")
        app.include_router(tasks.router, prefix="/api")
        app.dependency_overrides[tasks.identity] = lambda: ("owner", TENANT)
        monkeypatch.setattr(chat, "get_current_user_id", lambda _: ("owner", TENANT))
        for module in (authorization, context):
            monkeypatch.setattr(module, "authorize_debug_version", lambda *args, **kw: True)
            monkeypatch.setattr(module, "require_agent_draft_edit", lambda *args, **kw: True)
        monkeypatch.setattr(context, "query_agent_snapshot", lambda *a: (state.agent, state.tools, []))
        monkeypatch.setattr(context, "search_version_by_version_no", lambda *a: {"status": "PUBLISHED"})
        monkeypatch.setattr(context, "get_evaluation_set", lambda *a: {"name": "Approved"})
        monkeypatch.setattr(context, "get_evaluation_set_cases_all", lambda *a: state.cases)
        monkeypatch.setattr(context, "get_evaluator", lambda *a: state.rule)
        monkeypatch.setattr(context, "bound_tools", lambda ids: {i: state.catalog[i] for i in ids})
        monkeypatch.setattr(context, "query_skill_instances_by_agent_id", lambda *a: [
            dict(skill_instance_id=201, skill_id=51, enabled=True)])
        monkeypatch.setattr(context, "get_skill_by_id", lambda *a: {"name": "refund"})
        monkeypatch.setattr(context, "_can_edit_skill", lambda *a: True)
        monkeypatch.setattr(context, "capture_skill_files", lambda *a: {
            "SKILL.md": b"---\nname: refund\ndescription: Refund payments\n---\nUse the refund number."})
        monkeypatch.setattr(views, "batch_query_current_version_nos", lambda *a: {42: 7})
        monkeypatch.setattr(material, "put", state.save)
        monkeypatch.setattr(material, "read", lambda tenant, key: json.loads(state.objects[key]))
        monkeypatch.setattr(execution, "freeze_execution", state.frozen)
        monkeypatch.setattr(execution, "execute_phase", state.execute)
        monkeypatch.setattr(runner, "dispatch", lambda *args: state.pending.append(args))
        planner = ModuleType("management.services.evolution.jiuwen")
        planner.propose = state.proposal
        monkeypatch.setitem(sys.modules, planner.__name__, planner)
        with TestClient(app) as state.client:
            try:
                yield state
            finally:
                for _, task_id, *_ in state.pending:
                    state.request(f"{ROOT}/{task_id}/cancel", body={})
                assert state.agent == original


def test_evolution_contract_budget_freeze_retry(runtime):
    r = runtime
    first = r.preview(max_agent_runs=5)
    assert first["can_start"] and first["core"] == "smolagents"
    assert first["baseline_runs"] == 2 and first["min_agent_runs"] == 5 and first["run_estimate"] == 14
    assert r.preview(scope_mode="custom", components=["prompt"])["run_estimate"] == 10
    assert first["token_budget"] == 4096 * first["run_estimate"] and first["token_budget_basis"] == "max_input_tokens_per_run"
    r.preview(max_rounds=0, expected=422)
    r.preview(path="unsupported", expected=422)
    unverified = r.preview(case_ids=[1, 2, 3])
    assert not unverified["can_start"] and "unreviewed_case" in unverified["reasons"]
    low = r.preview(max_agent_runs=2)
    assert not low["can_start"] and "budget_insufficient" in low["reasons"]
    r.start(max_agent_runs=2, expected=422)
    r.start(max_agent_runs=5, digest="stale", expected=409)
    assert r.request(ROOT)["total"] == 0 and not r.objects
    task_id = r.start(max_agent_runs=5, digest=first["config_digest"])
    assert r.get(task_id)["status"] == "QUEUED"
    r.cases[1]["inputs"]["query"] = "Changed"
    r.rule["rubric"] = "new"
    task = r.drain()
    assert task["status"] == "NO_IMPROVEMENT" and task["stop_reason"] == "budget_exhausted"
    assert task["consumed_runs"] == 2 and len(r.reports) == 1
    snapshot = r.reports[0][1]
    assert len(snapshot["cases"]) == 2 and snapshot["cases"][1]["inputs"]["query"] == "Q2"
    assert snapshot["evaluators"][0]["rubric"] == "original"
    r.start(max_agent_runs=6)
    task = r.drain()
    assert task["status"] == "COMPLETED" and task["stop_reason"] == "budget_exhausted"
    assert task["consumed_runs"] == 6 and task["candidate_count"] == 1
    winner, = [a for a in task["attempts"] if a.get("candidate_id")]
    assert winner["parent_id"] is None and winner["candidate_id"] == task["selected_candidate_id"]
    assert [phase for phase, *_ in r.reports[-3:]] == ["BASELINE", "TARGET_EVAL", "FULL_EVAL"]

    failed_id = r.start(max_agent_runs=12, max_rounds=1)
    r.bad_report = True
    failed = r.drain()
    assert failed["status"] == "FAILED" and failed["stop_reason"] == "invalid_report"
    earlier = failed["attempts"][-1]
    assert earlier["result"] == "INCONCLUSIVE" and failed["consumed_runs"] == 2
    retry = r.request(f"{ROOT}/{failed_id}/retry", body={"attempt_id": earlier["attempt_id"]}, expected=202)
    assert retry["attempt_id"] != earlier["attempt_id"]
    retried = r.drain()
    assert retried["status"] == "COMPLETED" and retried["consumed_runs"] == 8
    assert retried["attempts"][1]["parent_id"] == earlier["parent_id"]
    assert r.reports[-1][1]["config_digest"] == r.reports[-4][1]["config_digest"]


def test_evolution_contract_history_cancel(runtime):
    r = runtime
    r.actions = [("tool_description", "wrong"), ("tool_description", "Read integer cents"),
                 ("skill_content", "Deduplicate by refund ID")]
    task_id = r.start(max_agent_runs=20, max_rounds=3)
    task = r.drain()
    summary, = r.request(ROOT)["items"]
    assert task["status"] == summary["status"] == "COMPLETED"
    assert task["base_version"] == task["production_version"] == 7
    assert task["approved_candidate_id"] is None and task["selected_candidate_id"]
    assert summary["candidate_count"] == task["candidate_count"] == 3
    baseline, first, second, third = task["attempts"]
    assert summary["latest_phase"] == third["phase"] and baseline["phase"] == "BASELINE"
    assert second["report_ref"] and first["parent_id"] is second["parent_id"] is None
    assert first["result"] == "REJECTED" and second["result"] == "ACCEPTED"
    assert third["parent_id"] == second["candidate_id"]
    assert summary["display_candidate_id"] == task["display_candidate_id"] == third["candidate_id"]
    for previous in (first, second):
        historical = r.request(f"/api/evolution/candidates/{previous['candidate_id']}")
        assert not historical["actions"]
        r.request(f"/api/evolution/candidates/{previous['candidate_id']}/approve",
                  body=dict(target=historical["target"], content_digest=historical["content_digest"]), expected=409)
    detail = r.request(f"/api/evolution/candidates/{third['candidate_id']}")
    assert detail["task_id"] == task_id and detail["parent_id"] == second["candidate_id"]
    assert detail["delta"]["component"] == "skill_content" and len(detail["cumulative_diff"]) == 2
    assert {d["origin"]["attempt_id"] for d in detail["cumulative_diff"]} == {second["attempt_id"], third["attempt_id"]}
    assert detail["validation"]["evidence"] and "approve" in detail["actions"]
    r.full_score = True
    r.start(max_agent_runs=12)
    perfect = r.drain()
    assert perfect["status"] == "NO_IMPROVEMENT" and perfect["stop_reason"] == "no_issue"
    assert not perfect["selected_candidate_id"] and perfect["candidate_count"] == 0
    cancelled = r.start(max_agent_runs=10)
    def cancel_active():
        assert r.get(cancelled)["status"] == "RUNNING"
        assert r.request(f"{ROOT}/{cancelled}/cancel", body={})["status"] == "CANCELLED"

    r.on_phase = cancel_active
    assert r.drain()["status"] == "CANCELLED"
    assert r.request(f"{ROOT}/{cancelled}/cancel", body={})["status"] == "CANCELLED"
    assert r.get(task_id)["selected_candidate_id"] == third["candidate_id"]
    # A separate model projection remains writable and the independent answer can still be read.
    with get_db_session() as session:
        for i, role in enumerate(("user", "assistant"), 1):
            session.add(ConversationMessage(conversation_id=777, message_role=role, message_content="ok",
                                            message_index=i, created_by="owner"))
    history = r.request("/api/conversation/777")["data"][0]["message"]
    assert [row["role"] for row in history] == ["user", "assistant"]
    assert history[1]["status"] == "completed"


def test_evolution_contract_cancel_usage(runtime, monkeypatch):
    r = runtime

    def cancel():
        assert r.request(f"{ROOT}/{task_id}/cancel", body={})["status"] == "CANCELLED"

    def check(expected):
        task = r.drain()
        cancel()
        for record in (task, r.get(task_id)):
            assert record["status"] == "CANCELLED" and record["candidate_count"] == 0
            attempt, = record["attempts"]
            assert record["consumed_runs"] == attempt["run_count"] == expected

    task_id = r.start(max_agent_runs=10)
    cancel()
    check(0)
    assert not r.reports

    # Simulate a completed phase racing with the cancellation transaction.
    task_id = r.start(max_agent_runs=10)
    r.on_phase = cancel
    check(2)
    assert [phase for phase, *_ in r.reports] == ["BASELINE"]

    # Use the real phase loop to interrupt the first dispatched call.
    task_id = r.start(max_agent_runs=10)
    calls = []

    async def cancel_during_call(client, payload, *args):
        calls.append(payload)
        cancel()
        return SimpleNamespace(answer="done")

    monkeypatch.setattr(execution, "execute_phase", execute_phase)
    monkeypatch.setattr(execution, "_phase_snapshot", AsyncMock(return_value=MagicMock()))
    monkeypatch.setattr(execution, "_agentos_client", MagicMock())
    monkeypatch.setattr(execution, "_open_report", lambda *args: (77, {1: 41, 2: 42}))
    monkeypatch.setattr(execution, "runs", MagicMock())
    monkeypatch.setattr(execution, "_run_case", cancel_during_call)
    check(1)
    assert len(calls) == 1


def test_evolution_contract_scope(runtime):
    r = runtime
    auto = r.preview()
    assert set(auto["resolved_components"]) == FIELDS
    r.preview(allow_tool_config=False, expected=422)
    r.preview(allow_skill_script=True, expected=422)
    script, = [item for item in auto["component_options"] if item["component"] == "skill_script"]
    assert not script["available"] and script["target_count"] == 0
    assert len(auto["component_options"]) == 7 and set(auto["resolved_components"]) == FIELDS
    config, = [field for field in auto["component_options"] if field["component"] == "tool_config"]
    assert config["available"] and config["target_count"] == 1
    target, = config["targets"]
    assert (target["binding_id"], target["field_path"], target["value"]) == (102, "params.top_k", 3)
    assert (target["type"], target["min"], target["max"]) == ("integer", 1, 10)
    assert "opaque" not in json.dumps(auto)
    for field in FIELDS:
        result = r.preview(scope_mode="custom", components=[field])
        assert result["can_start"] and result["resolved_components"] == [field]
    assert set(r.preview(scope_mode="custom", components=sorted(FIELDS))["resolved_components"]) == FIELDS
    for fields in (None, [], ["prompt", "prompt"], ["skill"], ["rail"], ["config"]):
        r.preview(scope_mode="custom", components=fields, expected=422)
    r.preview(scope_mode="custom", expected=422)
    r.preview(components=["prompt"], expected=422)
    r.preview(scope_mode="custom", components=["prompt"], allow_tool_config=False, expected=422)
    r.start(digest=auto["config_digest"], scope_mode="custom", components=["prompt"], expected=409)
    r.tools[1]["params"].pop("top_k")
    r.start(digest=auto["config_digest"], expected=409)
    missing = r.preview(scope_mode="custom", components=["prompt", "tool_config"])
    assert not missing["can_start"] and not missing["resolved_components"]
    assert "no_tunable_parameter" in missing["reasons"]
    r.tools.clear()
    missing = r.preview(scope_mode="custom", components=["tool_description"])
    assert not missing["can_start"] and "no_bound_tool" in missing["reasons"]
    prompt = r.agent.pop("prompt")
    r.skill = False
    assert not r.preview()["can_start"] and r.request(ROOT)["total"] == 0
    r.agent["prompt"] = prompt
    created = r.start(scope_mode="custom", components=["prompt"])
    with get_db_session() as session:
        task = session.scalar(select(EvolutionTask).where(EvolutionTask.task_id == created))
        assert task.snapshot["scope_mode"] == "custom" and task.snapshot["resolved_components"] == ["prompt"]
        frozen = material.read(TENANT, task.snapshot["asset_ref"])
        assert {row["component"] for row in frozen["targets"]} == {"prompt"}


def test_evolution_contract_trace(runtime, monkeypatch):
    from management.services.evolution import attribution
    from management.services.agent.preparation import evaluation_snapshot

    r = runtime
    reference = dict(trajectory_id="run", node_id="root", trace_id="t", span_id="s")
    source = dict(conversation_id=1, assistant_message_id=2, reply_revision=1, feedback_revision=0)
    node = dict(reference, root=True, agent_id=42, agent_version_no=7, kind="agent")
    monkeypatch.setattr(attribution, "_load", AsyncMock(return_value=dict(source=source, nodes=[node])))
    monkeypatch.setattr(context, "query_current_version_no", lambda *_: 7)
    assets = asyncio.run(r.frozen())
    prepared = SimpleNamespace(model_dump=lambda **_: assets["prepared"],
                               models=SimpleNamespace(llm=SimpleNamespace(model_id=4)))
    monkeypatch.setattr(evaluation_snapshot, "prepare_evaluation_snapshot", AsyncMock(return_value=prepared))
    edit = AsyncMock(return_value=dict(operation="trace_first", analysis=[reference], evidence=[dict(reference, conversation_id=1)], target=dict(
        component="prompt", field_path="agent_info.prompt", value="Calculate totals"),
        value="Subtotal by ISO currency"))
    monkeypatch.setattr(sys.modules["management.services.evolution.jiuwen"], "trace_proposal", edit, raising=False)
    request = dict(title="trace", agent_id=42, agent_version_no=7, trace_sources=[source], max_rounds=1,
                   issues=[dict(cause="unit", expected="cents", verification="compare", evidence=[reference])])
    preview = r.request(ROOT + "/preview", body=request)
    assert preview["can_start"] and preview["validation_missing"] and not edit.called
    r.request(ROOT, body=dict(request, config_digest="old"), expected=409)
    tid = r.request(ROOT, body=dict(request, config_digest=preview["config_digest"]), expected=202)["task_id"]
    draft = r.drain()
    assert not r.reports and draft["status"] == "COMPLETED" and draft["candidate_status"] == "DRAFT"
    assert draft["trace_sources"] == [source]
    assert draft["attempts"][0]["target_ids"] == [] and "trial" in draft["candidate_actions"]
    cid = draft["display_candidate_id"]
    url = f"/api/evolution/candidates/{cid}"
    content = r.request(url)
    assert content["cumulative_diff"][0]["origin"]["evidence"][0]["conversation_id"] == 1
    body = dict(content_digest=content["content_digest"], target=content["target"])
    r.request(url + "/approve", body=body, expected=409)
    inputs = dict(body, evaluation_set_id=10, primary_evaluator_id=11, target_case_ids=[2])
    r.cases.pop()
    r.request(url + "/validate", body=dict(inputs, target_case_ids=[1, 2]), expected=422)
    r.request(url + "/validate", body=inputs, expected=202)
    r.request(url + "/validate", body=inputs, expected=202)
    assert len(r.pending) == 1
    result = r.drain()
    assert result["task_id"] == tid and result["selected_candidate_id"] == cid and edit.await_count == 1
    assert [s[0] for s in r.reports] == ["BASELINE", "TARGET_EVAL", "FULL_EVAL"]
    revised = r.request(url + "/revisions", body=dict(content_digest=content["content_digest"], value="More detail"))
    assert revised["candidate_id"] != cid and not r.request(url)["actions"]
    r.request(url + "/validate", body=inputs, expected=409)
    r.request(url + "/approve", body=body, expected=409)
    r.request(url + "/trial", body=dict(content_digest=content["content_digest"], inputs={"query": "Q"}), expected=409)

    from management.db.evaluation import sets

    private = dict(request, primary_evaluator_id=11, cases=[
        dict(inputs=dict(query=q), label=dict(answer="expected"), is_target=i == 1, review="human_verified")
        for i, q in enumerate(("unrelated control", "primary target"))
    ])
    private["cases"][1].update(source=source, inputs={"query": "primary target", "context": "reviewed prefix"})
    prepared = r.request(ROOT + "/preview", body=private)
    r.request(ROOT, body=dict(private, config_digest=prepared["config_digest"]), expected=202)
    validated = r.drain()
    assert validated["source_summary"]["private_set"] and validated["selected_candidate_id"]
    assert edit.await_count == 2 and "evaluation_set_id" not in validated["source_summary"]
    frozen = r.reports[-1][1]
    sid = frozen["evaluation_set_id"]
    assert frozen["focus_case_ids"] == frozen["case_ids"][1:]
    assert frozen["cases"][1]["inputs"]["context"] == "reviewed prefix"
    assert frozen["cases"][1]["source_ref"]["source"] == source
    assert "trace_sources" not in validated
    from contracts.errors.exceptions import AppException
    with pytest.raises(AppException, match="Evaluation set not found"):
        sets.get_evaluation_set(sid, TENANT)
    assert not sets.list_evaluation_sets(TENANT)
    assert not sets.get_evaluation_set_cases_all(sid, TENANT)
    assert not sets.get_cases_by_ids(frozen["case_ids"], TENANT)
    assert not sets.hard_delete_evaluation_set(sid, TENANT)
