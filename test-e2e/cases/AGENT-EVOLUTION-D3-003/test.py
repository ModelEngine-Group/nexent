# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Skill selection, guide evidence and promotion in a private AgentOS deployment."""

import json
import re
from functools import partial, wraps
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from opentelemetry.sdk.trace import TracerProvider
from sqlalchemy import select

from d3 import evolution_runtime
from d3.evolution_publication import object_store, read_version, restore_version, schema
from d3.evolution_runtime import TENANT, USER, deployment_fixture, execute, freeze, row
from jiuwen_bridge_runtime import stop_infrastructure

from contracts.constants import environment
from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from infrastructure.agentos_client import AgentOSClient
from infrastructure.agentos_identity import ServicePrincipal
from infrastructure.rdb.agent_record import AgentInfo
from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.evaluation_ownership import AgentEvaluation, Evaluator
from infrastructure.rdb.skill_execution_records import SkillInfo, SkillInstance
from infrastructure.rdb.workbench_skill_records import read_workbench_skill_rows
from infrastructure.skill_execution import derived_skill_name
from infrastructure.trace.trajectory_otlp import span_request
from management.clients import model
from management.db.evaluation.models import EvaluationSet, EvaluationSetCase
from management.db.evolution import repository
from management.db.evolution.models import EvolutionTask
from management.services.agent import runtime_client
from management.services.conversation.reply_trace import project_execution
from management.services.evolution import decisions, material, mutations, online, online_skills, runner, views
from management.services.skill import service
from nexent.core.tools.read_skill_md_tool import ReadSkillMdTool
from nexent.skills import SkillManager
from runtime.agentos import ephemeral, evolution, prepared_evaluation, prepared_skill_creator
from runtime.agentos.evolution import digest
from runtime.agentos.middleware import AgentOSMiddleware
from runtime.agentos.model import create_model_router
from runtime.model.chat import ModelService, get_adapter_from_config, get_model_by_model_id

pytestmark = [pytest.mark.case_id("AGENT-EVOLUTION-D3-003"), pytest.mark.stage("D3")]

ORIGINAL = "Subtract the refund."
RULE = "Deduplicate refund numbers before subtraction."
SUMMARY = "Adjust the ledger."
REVISED = "Reconcile repeated refunds by transaction number."
CHOICE = dict(skill_id=9, binding_id=8, name="refund")
DESCRIPTION = dict(**CHOICE, component="skill_description", field_path="description", before=SUMMARY, after=REVISED)
CONTENT = dict(**CHOICE, component="skill_content", field_path="content", before=ORIGINAL, after=ORIGINAL + " " + RULE)
SAMPLES = [row(1, "REFUND-123 duplicate", "90"), row(2, "CONTROL", "OK")]


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    stop_infrastructure()


def _seed(monkeypatch, tmp_path):
    root = tmp_path / "skills"
    monkeypatch.setattr(environment, "CONTAINER_SKILLS_PATH", str(root))
    with get_db_session() as session:
        for sid, name, desc, body in [(9, "refund", SUMMARY, ORIGINAL), (10, "rebate", "Review rebates.", "Not refunds.")]:
            path = root / TENANT / name / "SKILL.md"
            path.parent.mkdir(parents=True)
            path.write_text(f"---\nname: {name}\ndescription: {desc}\n---\n{body}\n", encoding="utf-8")
            session.add(SkillInfo(skill_id=sid, skill_name=name, skill_description=desc, skill_content=body,
                                  created_by=USER, tenant_id=TENANT, source="custom"))
            for version in (0, 7):
                session.add(SkillInstance(skill_instance_id=sid - 1, skill_id=sid, agent_id=42, version_no=version,
                                          user_id=USER, tenant_id=TENANT, created_by=USER))
    return root / TENANT / "refund" / "SKILL.md"


def _model(mode):
    def respond(request):
        if "Audit the change" in str(request["messages"][0]):
            return json.dumps(dict(unresolved=[], unsupported=[], conflicts=[])), []
        text = json.dumps(request["messages"], ensure_ascii=False)
        if "CONTROL" in text:
            return "OK", []
        if "read_skill_md" in text and any(m.get("role") == "tool" for m in request["messages"]):
            sufficient = RULE in text or (REVISED in text and "RETRY" not in text)
            return ("90" if sufficient else "80"), []
        if mode == "unread":
            return "90", []
        derived = re.search(r"refund-e\d+-\d+", text)
        name = "rebate" if mode == "wrong" else derived[0] if derived else "refund"
        return "", [("read_skill_md", {"skill_name": name})]
    return respond


def _guide(report, index=0, binding=8):
    return next(s for s in report["cases"][index]["receipt"]["skills"] if s["binding_id"] == binding)


async def _validate(snapshot, changes, cid, baseline):
    options = dict(candidate_id=cid, cumulative_diff=changes, target_ids=[1])
    screen = await execute(snapshot, "TARGET_EVAL", **options, case_ids=[1])
    proof = decisions.screen(baseline, screen, [1], "effect")
    assert proof["qualified"], screen["cases"][0]
    full = await execute(snapshot, "FULL_EVAL", **options)
    assert decisions.decide_full(baseline, baseline, full, proof, "effect")["accepted"]
    assert screen["report_ref"] != full["report_ref"] and full["agent_runs"] == 2
    assert not _guide(full, 1)["skill_read"]
    return full


async def test_evolution_skill_effects(monkeypatch, tmp_path):
    async with deployment_fixture(monkeypatch, tmp_path, "jiuwen", _model("normal")) as state:
        source = _online(monkeypatch, tmp_path, state)
        original = source.read_bytes()
        snapshot = await freeze(SAMPLES)
        baseline = await execute(snapshot)
        assert _guide(baseline)["skill_read"], _guide(baseline)
        assert _guide(baseline)["content_digest"] == digest(ORIGINAL)
        assert _guide(baseline)["description_digest"] == digest(SUMMARY)
        assert baseline["cases"][0]["answer"] == "80"
        _shadow()
        await _missing_description(monkeypatch, snapshot, state)
        for mode, edit in [("wrong", DESCRIPTION), ("unread", CONTENT)]:
            state.answer = _model(mode)
            bad = await execute(snapshot, "TARGET_EVAL", case_ids=[1], target_ids=[1],
                                candidate_id=3, cumulative_diff=[edit])
            assert bad["status"] == "INCONCLUSIVE" and not _guide(bad)["skill_read"]
            assert _guide(bad, binding=9)["skill_read"] == (mode == "wrong")
            with pytest.raises(ValueError, match="invalid_report"):
                decisions.screen(baseline, bad, [1], mode)
        state.answer = _model("normal")
        for cid, edit in [(10, DESCRIPTION), (11, CONTENT)]:
            full = await _validate(snapshot, [edit], cid, baseline)
            guide = _guide(full)
            assert guide["name"] == derived_skill_name("refund", cid, 8)
            assert guide["skill_read"] and guide["skill_id"] == 9 and guide["agent_id"] == 42
            assert guide["content_digest"] == digest(ORIGINAL if edit is DESCRIPTION else CONTENT["after"])
            assert guide["description_digest"] == digest(REVISED if edit is DESCRIPTION else SUMMARY)
            assert guide["name"] in str(state.requests[-1]["messages"])
        from unittest.mock import AsyncMock

        from management.services.evolution import trace_agent

        monkeypatch.setattr(trace_agent, "ask_json", AsyncMock(return_value={"unresolved": [], "unsupported": [], "conflicts": []}))
        with object_store():
            await _cumulative(state)
        assert source.read_bytes() == original


def _online(monkeypatch, tmp_path, state):
    schema(state.engine)
    source = _seed(monkeypatch, tmp_path)
    monkeypatch.setattr(SkillManager, "_instance", None)
    monkeypatch.setattr("management.services.skill.local_config.CONTAINER_SKILLS_PATH", str(tmp_path / "skills"))
    monkeypatch.setattr("management.services.skill.files.CONTAINER_SKILLS_PATH", str(tmp_path / "skills"))
    manager = SkillManager(str(tmp_path / "skills"))
    monkeypatch.setattr(service, "get_skill_manager", lambda: manager)
    monkeypatch.setattr(ephemeral, "runtime_thread_manager", prepared_evaluation.runtime_thread_manager)
    monkeypatch.setattr(prepared_skill_creator, "NEXENT_AGENT_CORE", "jiuwen")
    app = FastAPI(root_path="/api")
    app.add_middleware(AgentOSMiddleware)
    app.include_router(create_model_router(ModelService(get_model_by_model_id, get_adapter_from_config)))
    app.include_router(ephemeral.create_ephemeral_run_router())

    async def response_hook(response):
        response.raise_for_status()

    def local_client(**kwargs):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), trust_env=False,
                                 event_hooks={"response": [response_hook]}, **kwargs)

    client = AgentOSClient("http://runtime.local", local_client)
    monkeypatch.setattr(model, "_model_client", lambda: client)
    monkeypatch.setattr(runtime_client, "_agentos_client", lambda: client)
    return source


async def _trace(monkeypatch, snapshot, *, positive=False):
    """Capture the actual instrumented guide read, including a native local OTLP round trip."""
    nodes = []
    tracer = TracerProvider().get_tracer("guide-test")
    trajectory = str(uuid4())
    read = ReadSkillMdTool.forward

    @wraps(read)
    def traced(self, *args, **kwargs):
        with tracer.start_as_current_span("agent") as root, tracer.start_as_current_span("read_skill_md") as span:
            root.set_attributes({"nexent.trajectory_id": trajectory, "nexent.trajectory.root": True})
            span.set_attribute("openinference.span.kind", "TOOL")
            span.set_attributes({"nexent.trajectory_id": trajectory, "tool.name": "read_skill_md"})
            result = read(self, *args, **kwargs)
            span.set_attribute("output.value", str(result))
        steps, _ = project_execution([span_request(root), span_request(span)], trajectory, complete=True)
        nodes.extend(step for step in steps if step["dispatched"])
        return result

    with monkeypatch.context() as capture:
        capture.setattr(ReadSkillMdTool, "forward", traced)
        report = await execute(snapshot)
    assert len(nodes) == 1 and nodes[0]["skill_id"] == "9", nodes
    assert ORIGINAL in nodes[0]["output"]
    return dict(user_id=USER, tenant_id=TENANT, agent_id=42, agent_version_no=7, workbench_version=None,
                source={"reply_revision": 1}, segments=[dict(complete=True, trajectory_id=trajectory)], question=snapshot["cases"][0]["inputs"]["query"],
                answer=report["cases"][0]["answer"], business_status="completed", nodes=nodes,
                opinion_flag="Y" if positive else "N", comment=None if positive else RULE)


def _diagnosis():
    return dict(status="findings", direction="skill_content", findings=[
        dict(phenomenon="total", impact="wrong result", cause="missing step", alternative="service failed",
             expected="apply refunds", verification="compare receipts", evidence=["E1"])
    ])


async def test_evolution_skill_correction(monkeypatch, tmp_path):
    async with deployment_fixture(monkeypatch, tmp_path, "jiuwen", _model("normal")) as state:
        source = _online(monkeypatch, tmp_path, state)
        original = source.read_bytes()
        snapshot = await freeze(SAMPLES)
        reply = await _trace(monkeypatch, snapshot)
        state.answer = lambda request: (json.dumps(_diagnosis()), [])
        assert (await online_skills.propose(dict(reply, comment=None)))[2] == "missing_correction"
        target = online_skills._bound_skill(reply)
        assert target["binding_id"] == 8
        binding = online_skills._model(TENANT)
        for action, area, merge in [("append", "body", "previous"), ("merge", "body", None),
                                    ("replace", "body", None), ("skip", "body", None),
                                    ("append", "script", None), ("append", "body", None)]:
            content = ORIGINAL if action == "append" and area == "body" and not merge else RULE
            patch = dict(target=area, action=action, content=content, merge_target=merge)
            state.answer = lambda request: (json.dumps([patch]), [])
            assert await online_skills.generate_body(reply, target, binding) is None, patch

        def correction(request):
            if "Audit the change" in str(request["messages"][0]):
                return json.dumps(dict(unresolved=[], unsupported=[], conflicts=[])), []
            if "Investigate the user request" in str(request["messages"]):
                return json.dumps(_diagnosis()), []
            if "supported" in str(request["messages"][0]) and "standalone" in str(request["messages"][0]):
                return json.dumps(dict(supported=True, summary=RULE)), []
            return json.dumps([dict(target="body", action="append", content=RULE)]), []

        state.answer = correction
        jobs = _queue(monkeypatch)
        with object_store():
            tid = await _open(reply)
            cid, status, _ = _candidate(tid)
            assert status == "DRAFT" and not jobs
            candidate = views.get_candidate(cid, USER, TENANT)
            delta = candidate["delta"]
            assert delta["after"] == ORIGINAL + online_skills.EXPERIENCE + RULE
            assert candidate["validation"] in (None, {})
            _dataset(state.engine, snapshot)
            state.answer = _model("normal")
            release = await _review(tid, jobs, state)
            assert release["skill_id"] != 9
            new = await execute(await freeze(SAMPLES, version=release["agent_version_no"]))
            old = await execute(await freeze(SAMPLES))
            assert _guide(new)["skill_id"] == release["skill_id"]
            path = source.parent.parent / _guide(new)["name"] / "SKILL.md"
            body = path.read_bytes().decode("utf-8").split("---", 2)[-1].strip()
            assert _guide(new)["content_digest"] == digest(body)
            assert body.replace("\r\n", "\n") == delta["after"]
            assert _guide(old)["skill_id"] == 9 and _guide(old)["content_digest"] == digest(ORIGINAL)
            await restore_version(state.engine, USER, TENANT, 42, 7)
        assert source.read_bytes() == original


MONTHLY = "Compute total units from the requested month after applying refunds."
PLAN = dict(reusable=True, equivalent=False, title="Monthly report", proposed_name="monthly-report",
            summary="Reconcile monthly totals.", requirements="Use the month and amount from the receipt.",
            steps=["Read the refund guide", "Summarize net receipts for the specified month."])


def _creator(request):
    if "Investigate the user request" in str(request["messages"]):
        return json.dumps(dict(status="no_findings", direction="new_skill")), []
    if "existing_skills" in str(request["messages"]):
        return json.dumps(PLAN), []
    metadata = dict(name=PLAN["proposed_name"], description=PLAN["summary"], tags=["reports"])
    return (f"<final_answer>\n<skill_metadata>\n{json.dumps(metadata)}\n</skill_metadata>\n"
            f"<skill>\n{MONTHLY}\n</skill>\n<summary>\nReady\n</summary>\n</final_answer>"), []


def _queue(monkeypatch):
    jobs = []
    monkeypatch.setattr(runner, "dispatch", lambda func, task, user, tenant, *opts: jobs.append(
        (func, (task, *opts, user, tenant))))
    return jobs


async def _open(reply):
    with get_db_session() as session:
        tid = repository.create(
            session, EvolutionTask, USER, TENANT, kind="online", trigger="manual", status="QUEUED",
            title="Financial assistant", agent_id=42, base_version=7, max_rounds=1, batch_size=1,
            snapshot={"source": reply["source"], "agent_name": "Finance", "workbench_version": None},
        ).task_id
    await online._run(tid, reply, USER, TENANT)
    return tid


def _candidate(tid):
    with get_db_session() as session:
        rows = repository.history(session, session.get(EvolutionTask, tid))
        c = rows[-1][1]
        return c.candidate_id, c.status, c.content_digest


def _monthly(mode):
    def respond(request):
        if "Audit the change" in str(request["messages"][0]):
            return json.dumps(dict(unresolved=[], unsupported=[], conflicts=[])), []
        text = json.dumps(request["messages"], ensure_ascii=False)
        if "CONTROL" in text:
            return ("Regression" if mode == "regress" and "net-month" in text else "OK"), []
        unrelated = "BANK-HOURS" in text
        if unrelated and mode != "unrelated":
            return "09:00", []
        if any(m["role"] == "tool" for m in request["messages"]):
            if unrelated:
                return "09:00", []
            amount = int(re.search(r"([0-9]+) minus refund", text)[1])
            return ("80" if mode == "copy" else str(amount - 20)), []
        return "", [("read_skill_md", {"skill_name": "net-month"})]
    return respond


async def test_evolution_skill_draft(monkeypatch, tmp_path):
    monkeypatch.setattr(evolution_runtime, "LanePolicy", partial(evolution_runtime.LanePolicy, queue_timeout_seconds=5))
    async with deployment_fixture(monkeypatch, tmp_path, "jiuwen", _model("normal")) as state:
        _online(monkeypatch, tmp_path, state)
        snapshot = await freeze([row(1, "March 100 minus refund 20 monthly net", "80")])
        reply = await _trace(monkeypatch, snapshot, positive=True)
        jobs = _queue(monkeypatch)
        state.answer = _creator
        with object_store():
            tid = await _open(reply)
            with get_db_session() as session:
                assert session.get(EvolutionTask, tid).status == "WAITING_CONFIRMATION"
            await online.handle(tid, "draft", USER, TENANT)
            await online.handle(tid, "draft", USER, TENANT)
            assert len(jobs) == 1
            run, args = jobs.pop()
            await run(*args)
            cid, status, signature = _candidate(tid)
            assert status == "DRAFT"
            with get_db_session() as session:
                assert len(session.scalars(select(SkillInfo)).all()) == 2
                assert len(session.scalars(select(AgentEvaluation)).all()) == 1
            created = views.get_candidate(cid, USER, TENANT)["delta"]["after"]
            assert created["content"] == MONTHLY and created["name"] == PLAN["proposed_name"]
            revised = dict(created, name="net-month")
            await mutations.mutate(cid, "revise", dict(value=revised, content_digest=signature), USER, TENANT)
            cases = [*snapshot["cases"], row(2, "April 180 minus refund 20 monthly net", "160"),
                     row(3, "BANK-HOURS", "09:00"), row(4, "CONTROL", "OK")]
            expected = await freeze(cases)
            groups = dict(positive=[1], varied_input=[2], negative=[3], regression=[4])
            expected["case_groups"] = groups
            _dataset(state.engine, expected)
            for mode, index, reason in [("copy", 1, "unchanged_variant_answer"),
                                        ("unrelated", 2, "unexpected_skill_read"),
                                        ("regress", 3, None)]:
                state.answer = _monthly(mode)
                report = await execute(expected, "FULL_EVAL", candidate_id=91, new_skill=revised, target_ids=[1, 2])
                assert report["status"] == "VALID"
                assert not report["cases"][index]["passed"]
                if reason:
                    assert report["cases"][index]["reason"] == reason

            state.answer = _monthly("normal")
            release = await _review(tid, jobs, state, groups=groups)
            detail = read_version(USER, TENANT, 42, release["agent_version_no"])
            mounted = next(skill for skill in detail["skills"] if skill["skill_id"] == release["skill_id"])
            assert mounted["name"] == "net-month" and mounted["content"] == MONTHLY
            assert not any(skill["name"] == "net-month" for skill in read_version(USER, TENANT, 42, 7)["skills"])
            await restore_version(state.engine, USER, TENANT, 42, 7)


def _dataset(engine, snapshot):
    Evaluator.__table__.create(engine, checkfirst=True)
    with get_db_session() as session:
        session.add(Evaluator(**snapshot["evaluators"][0], tenant_id=TENANT, created_by=USER, status="PUBLISHED"))
        session.add(EvaluationSet(evaluation_set_id=1, name="Private", tenant_id=TENANT, created_by=USER))
        session.add_all([EvaluationSetCase(**sample, tenant_id=TENANT, created_by=USER, evaluation_set_id=1)
                         for sample in snapshot["cases"]])


async def _review(tid, jobs, state, *, groups=None):
    cid, status, signature = _candidate(tid)
    assert status == "DRAFT"
    dest = dict(kind="agent_version", agent_id=42, base_version=7)
    if not groups:
        dest["binding_id"] = 8
    review = dict(content_digest=signature, target=dest)
    body = dict(**review, evaluation_set_id=1, primary_evaluator_id=1)
    if groups:
        body["case_groups"] = groups
    else:
        body["target_case_ids"] = [1]
    await mutations.mutate(cid, "validate", body, USER, TENANT)
    run, args = jobs.pop()
    await run(*args)
    candidate = views.get_candidate(cid, USER, TENANT)
    assert candidate["status"] == "VALIDATED", candidate
    if not groups:
        assert candidate["validation"]["stability"]["passed"] == 1
    report = candidate["validation"]["joint" if groups else "full"]
    assert report["passed"] == report["total"] and not report["regressions"]
    calls = len(state.requests)
    await mutations.mutate(cid, "validate", body, USER, TENANT)
    assert jobs == []
    assert (await mutations.mutate(cid, "approve", review, USER, TENANT))["status"] == "APPROVED"
    release = await mutations.mutate(cid, "publish", review, USER, TENANT)
    assert release["status"] == "PUBLISHED" and len(state.requests) == calls, release
    assert release["release"]["report_evaluation_id"] == report["report_evaluation_id"]
    return release["release"]


def _shadow():
    with get_db_session() as session:
        session.add(AgentInfo(
            agent_id=44, version_no=7, tenant_id=ASSET_OWNER_TENANT_ID, created_by=USER,
            agent_origin="SYSTEM", system_key="workbench_main", name="workbench", current_version_no=7,
            description="System workbench", enabled=True, model_ids=[7],
        ))
        session.add(SkillInfo(skill_id=11, skill_name="refund", skill_description=SUMMARY, skill_content=ORIGINAL,
                              created_by=USER, tenant_id=ASSET_OWNER_TENANT_ID, source="official"))
        session.add(SkillInstance(skill_instance_id=44, skill_id=11, agent_id=44, version_no=7, created_by=USER,
                                  tenant_id=ASSET_OWNER_TENANT_ID, user_id=USER))
    actor = ServicePrincipal(USER, TENANT)
    assert set(read_workbench_skill_rows(44, 7, actor, {})) == {11}
    assert set(read_workbench_skill_rows(44, 7, actor, {9: {}})) == {9}
    assert not read_workbench_skill_rows(44, 7, actor, {9: {}}, {11})
    with get_db_session() as session:
        assert session.get(SkillInfo, 9).skill_content == ORIGINAL


async def _missing_description(monkeypatch, snapshot, state):
    overlay = evolution.overlay_skill

    def hide_summary(*args, **kwargs):
        outputs = overlay(*args, **kwargs)
        return {**outputs, "SKILL.md": outputs["SKILL.md"].replace(REVISED.encode(), SUMMARY.encode())}

    start = len(state.requests)
    with monkeypatch.context() as drop:
        drop.setattr(evolution, "overlay_skill", hide_summary)
        report = await execute(snapshot, "TARGET_EVAL", case_ids=[1], target_ids=[1], candidate_id=2,
                               cumulative_diff=[DESCRIPTION])
    system = [m["content"] for request in state.requests[start:] for m in request["messages"] if m["role"] == "system"]
    assert system and REVISED not in str(system)
    assert report["status"] == "INCONCLUSIVE"
    assert report["cases"][0]["reason"] == "missing_effect:description"


async def _cumulative(state):
    cases = [*SAMPLES, row(3, "RETRY refund", "90")]
    snapshot = await freeze(cases)
    snapshot["config_digest"] = digest(snapshot["asset_digest"])
    stored = {k: snapshot[k] for k in ("core", "runtime_build", "asset_digest")}
    stored["dataset_ref"] = material.put(TENANT, "dataset_ref", {"cases": cases})
    with get_db_session() as session:
        task = repository.create(
            session, EvolutionTask, USER, TENANT, kind="offline", status="RUNNING", snapshot=stored,
            title="Refund improvements", agent_id=42, base_version=7, max_rounds=2, batch_size=1,
        )
        tid = task.task_id
        baseline = runner.add_attempt(session, task, [], USER, "BASELINE", None, target_ids=[])
        aid = baseline.attempt_id
    await runner.Experiment(tid, aid, snapshot, USER, TENANT).baseline()
    previous = None
    edits = []
    for edit, target in ((DESCRIPTION, 1), (CONTENT, 3)):
        with repository.locked(tid, TENANT) as (session, task):
            rows = repository.history(session, task)
            initial, parent = runner.choose_parent(rows, previous)
            attempt = runner.add_attempt(session, task, rows, USER, "VALIDATING", previous, target_ids=[target],
                                         decision={"component": edit["component"]})
            edits.append(edit)
            candidate = runner.save_candidate(session, attempt, edit, edits, USER, TENANT)
            previous, aid = candidate.candidate_id, attempt.attempt_id
        trial = runner.Experiment(tid, aid, snapshot, USER, TENANT)
        await trial.validate(material.read(TENANT, initial), material.read(TENANT, parent))
        candidate = views.get_candidate(previous, USER, TENANT)
        assert candidate["status"] == "VALIDATED", candidate
    with repository.locked(tid, TENANT) as (_, task):
        runner.finish(task, USER, "rounds")
    detail = views.get_task(tid, USER, TENANT)
    first, last = [a for a in detail["attempts"] if a.get("candidate_id")]
    assert candidate["validation"]["stability"]["passed"] == 1
    assert last["parent_id"] == first["candidate_id"] and detail["display_candidate_id"] == previous
    assert not views.get_candidate(first["candidate_id"], USER, TENANT)["actions"]
    assert all(change["binding_id"] == 8 for change in candidate["cumulative_diff"])
    review = dict(content_digest=candidate["content_digest"], target=candidate["target"])
    calls = len(state.requests)
    await mutations.mutate(previous, "approve", review, USER, TENANT)
    release = (await mutations.mutate(previous, "publish", review, USER, TENANT))["release"]
    assert calls == len(state.requests) and release["skill_ids"] == [release["skill_id"]]
    published = await execute(await freeze(cases, version=release["agent_version_no"]))
    assert _guide(published)["skill_id"] == release["skill_id"] != 9
    assert _guide(published)["description_digest"] == digest(REVISED)
    assert _guide(published)["content_digest"] == digest(CONTENT["after"])
    await restore_version(state.engine, USER, TENANT, 42, 7)
