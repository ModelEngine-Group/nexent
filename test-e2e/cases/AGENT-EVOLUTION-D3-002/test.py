# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Real OpenJiuwen protocol, hypothesis, optimizer and Nexent execution contracts."""

import asyncio
import json
import re
from types import SimpleNamespace

import pytest
from d3.evolution_runtime import (
    BASE,
    POLICY,
    TENANT,
    USER,
    _respond,
    deployment_fixture,
    execute,
    freeze,
    row,
)
from jiuwen_bridge_runtime import stop_infrastructure
from management.services.evolution import decisions, jiuwen


pytestmark = [pytest.mark.case_id("AGENT-EVOLUTION-D3-002"), pytest.mark.stage("D3")]
DUTY = dict(component="prompt", name="billing", field_path="agent_info.prompt", value=BASE)
FILE = "prompt_sections/files/duty.md"


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    stop_infrastructure()


def diagnosis():
    return dict(
        issue_category="member_harness",
        severity="high",
        summary="No check for distinct currencies",
        failure_layer="harness",
        observed_failure="Added independent currencies to one total",
        candidate_explanations=["Mixed units", "No grouping instruction"],
        discriminating_evidence=["The answer aggregates every invoice, but the duty omits currency grouping"],
        failure_mode="cross_currency_aggregation",
        root_cause="The duty does not require separate subtotals",
        critical_mistake="The root reply reports one overall total",
        general_mechanism=POLICY,
        target_ref="member_harness.agent.control",
        evidence_refs=[dict(trace_id="root", role="agent", message_index=0, step_pointer="step_1")],
        affected_components=["agent"],
        recommendation=POLICY,
        confidence="high",
        decision_contract=dict(
            wrong_decision="Total all invoices",
            causal_distinction="Values have different units",
            required_action=POLICY,
            acceptance_observable="One subtotal per currency and no global sum",
            scope_boundary=["Keep single currency arithmetic"],
            activation_phase="pre_submission",
        ),
    )


SKILL = dict(
    component="skill_content", name="billing", skill_id=4, binding_id=7, field_path="content", value=BASE
)
GUIDE = "skills/billing/SKILL.md"


def respond(request, *, skill=False):
    target = GUIDE if skill else FILE
    updated = "---\nname: billing\ndescription: billing\n---\n" + POLICY if skill else POLICY
    text = json.dumps(request["messages"], ensure_ascii=False)
    if "RSI enforces" in text:
        return json.dumps({"diagnoses": [diagnosis()]}), []
    if "Current Declared File Contents" in text:
        count = sum(m["role"] == "tool" for m in request["messages"])
        if not count:
            return "", [("read_file", {"file_path": target})]
        if count == 1:
            return "", [("write_file", {"file_path": target, "content": updated})]
        return json.dumps(dict(action_id="a1", status="succeeded", changed_files=[FILE], errors=[])), []
    if "Member Action Planner" in text and request.get("tools"):
        if sum(m["role"] == "tool" for m in request["messages"]) < 3:
            return "", [("read_file", {"file_path": "evidence/index.json"})]
    found = re.search(r"\bissue_\d+", text)
    iid = found.group() if found else "issue_001"
    return json.dumps(
        {
            "actions": [
                dict(
                    action_id="a1",
                    role="agent",
                    operation="modify",
                    action_group="skill" if skill else "prompt",
                    action_type="skill" if skill else "duty",
                    target_path=target,
                    description=POLICY,
                    rationale="Duty omits unit separation",
                    attributed_issue_ids=[iid],
                    constraints={} if skill else {"section_name": "duty"},
                    declared_write_paths=[
                        target,
                        "skills/skills.yaml" if skill else "prompt_sections/sections.yaml",
                    ],
                )
            ]
        }
    ), []


@pytest.mark.asyncio
@pytest.mark.parametrize("skill", [False, True], ids=["prompt", "skill"])
async def test_evolution_algorithm_native(monkeypatch, skill):
    state = SimpleNamespace(requests=[], core="native", answer=lambda req: respond(req, skill=skill))
    server = await asyncio.start_server(lambda r, w: _respond(r, w, state), "127.0.0.1", 0)
    async with server:
        endpoint = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1"
        monkeypatch.setattr(
            jiuwen,
            "get_model_by_model_id",
            lambda *_: dict(base_url=endpoint, model_name="fixture", api_key="fixture"),
        )
        snapshot = dict(
            cases=[row(1, "Group 5 USD and 7 CNY by currency", "5 USD, 7 CNY")],
            targets=[SKILL if skill else DUTY],
            diagnosis_fields=[DUTY, SKILL],
            evaluators=[{"evaluator_type": "code"}],
            batch_size=2,
            focus_case_ids=[],
            model_ref={"model_id": 1},
        )
        parent = {
            "status": "VALID",
            "cases": [
                dict(
                    case_id=1,
                    answer="12 USD",
                    quality_score=0.2,
                    passed=False,
                    status="VALID",
                    receipt={"tools": [], "skills": [dict(skill_id=4, binding_id=7, skill_read=True)]},
                    reason="Must not sum incompatible currencies",
                )
            ],
        }
        seen = []
        calls = []
        result = await asyncio.wait_for(
            jiuwen.propose(snapshot, parent, [], TENANT, lambda ids: seen.extend(ids) or True, user=USER,
                           record=lambda **facts: calls.append(facts)),
            65,
        )
        edits = [r for r in state.requests if "Current Declared File Contents" in str(r["messages"])]
        assert edits and all("one successful edit" in str(r["messages"]) for r in edits)
        planning = [r for r in state.requests if "Member Action Planner" in str(r["messages"][0])]
        assert not edits[-1].get("tools") and len(edits) == 3
        assert planning and len(planning) <= 3 and not planning[-1].get("tools")
        assert [item.get("generator") for item in calls] == [None, "jiuwen_editor"]
        assert calls[0]["planner"] == "jiuwen_rsi"
        assert result["hypothesis_id"] and result["issue_id"]
        assert seen == [1]
        assert result["target"] == (SKILL if skill else DUTY) and result["value"].strip() == POLICY
        assert result["diagnosis_category"] == "control" and result["source"] == "member_planner"
        assert any("editable_fields" in str(req["messages"]) for req in state.requests)


@pytest.mark.asyncio
async def test_evolution_algorithm_script(tmp_path, monkeypatch):
    target = "skills/billing/scripts/total.py"
    field = dict(SKILL, component="skill_script", field_path="scripts/total.py", value="print(1)")
    updated = "print(2)"

    def answer(request):
        if not request.get("tools"):
            return json.dumps(dict(status="succeeded", changed_files=[target], errors=[])), []
        if sum(m["role"] == "tool" for m in request["messages"]) == 1:
            return "", [("write_file", {"file_path": target, "content": updated})]
        return "", [("read_file", {"file_path": target})]

    state = SimpleNamespace(requests=[], core="native", answer=answer)
    server = await asyncio.start_server(lambda r, w: _respond(r, w, state), "127.0.0.1", 0)
    async with server:
        endpoint = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1"
        monkeypatch.setattr(jiuwen, "get_model_by_model_id",
                            lambda *_: dict(base_url=endpoint, model_name="fixture", api_key="fixture"))
        ref = jiuwen.model_config(tmp_path / "model.json", {"model_id": 1}, TENANT)
        result = await asyncio.wait_for(jiuwen.edit_script(
            tmp_path, field, [], {"diagnosis_fields": [SKILL, field]}, ref, "Change the total",
            "Recalculate the fee", lambda: None,
        ), timeout=30)
        assert result[:2] == (field, updated)
        edits = [r for r in state.requests if "Current Declared File Contents" in str(r["messages"])]
        assert [bool(req.get("tools")) for req in edits] == [True, True, False]


def report(*vector, required=True):
    return {
        "status": "VALID",
        "cases": [
            dict(
                case_id=i + 1,
                quality_score=score,
                passed=score >= 0.7,
                required_passed=required,
                status="VALID",
            )
            for i, score in enumerate(vector)
        ],
    }


def test_evolution_algorithm_thresholds():
    from openjiuwen.rsi.harness_rsi.single_harness import promotion_policy

    for before, after, ok in [(0.95, 1.0, False), (0.2, 0.25, False), (0.2, 0.250000002, True)]:
        proof = decisions.screen(report(before, 0.9), report(after), [1], {"task_id": 7})
        assert proof["qualified"] is ok
        assert proof["qualified"] == promotion_policy.targets_improved(
            {"1": after}, {"1": before}, {"1"}, 0.05
        )


def test_evolution_algorithm_comparison():
    from openjiuwen.rsi.harness_rsi.single_harness import promotion_policy

    start = report(0.2, 0.90)
    identity = {"task": 7, "attempt": 2}
    proof = decisions.screen(start, report(0.4), [1], identity)
    for a, b, expected in [(0.20, 1.0, False), (0.4, 0.84, False), (0.22, 0.88, False), (0.4, 0.85, True)]:
        result = decisions.decide_full(start, start, report(a, b), proof, identity)
        upstream = promotion_policy.full_evaluation_decision(
            {"1": a, "2": b}, {"1": 0.2, "2": 0.9}, {"1"}, max_regression=0.05, proof=proof, identity=identity
        )
        assert result["accepted"] is expected
        assert result["reason"] == upstream["reason"]
    assert (
        decisions.decide_full(start, start, report(0.4, 0.85, required=False), proof, identity)["reason"]
        == "required_check_failed"
    )
    with pytest.raises(ValueError, match="invalid_target_proof"):
        decisions.decide_full(start, start, report(0.4, 0.85), proof, {"attempt": 3})


async def test_evolution_algorithm_quality(monkeypatch, tmp_path):
    from management.services.evolution import scoring

    async with deployment_fixture(monkeypatch, tmp_path, "smolagents", lambda _: ("unrelated", [])):
        snapshot = await freeze([row(1, "Requested amount", "10 USD")])
        valid = await execute(snapshot)
        assert valid["status"] == "VALID" and valid["cases"][0]["quality_score"] == 0
        ev = snapshot["evaluators"][0]
        ev["code"] = "def evaluate(**kw): return 1 / 0"
        invalid = await execute(snapshot)
        assert invalid["status"] == "INVALID" and invalid["cases"][0]["quality_score"] is None
        with pytest.raises(ValueError):
            decisions.screen(valid, invalid, [1], {})
        ev["evaluator_type"] = "llm"
        from unittest.mock import AsyncMock

        for response in ("", "invalid", '{"score":"0.6"}', '{"score":2}'):
            monkeypatch.setattr(scoring, "invoke_chat_prompt", AsyncMock(return_value=response))
            invalid = await execute(snapshot)
            assert invalid["status"] == "INVALID" and invalid["cases"][0]["quality_score"] is None


async def test_evolution_algorithm_parent(monkeypatch, tmp_path):
    from d3.evolution_publication import schema, object_store
    from infrastructure.rdb.client import get_db_session
    from management.db.evolution import repository as db
    from management.db.evolution.models import EvolutionTask
    from management.services.evolution import runner, mutations, material

    from unittest.mock import AsyncMock

    from management.services.evolution import trace_agent

    monkeypatch.setattr(trace_agent, "ask_json", AsyncMock(return_value={"unresolved": [], "unsupported": [], "conflicts": []}))
    def answer(request):
        messages = json.dumps(request["messages"])
        slot = 1 if "PROTECT" in messages else 0
        scores = (
            (0.60, 0.82) if "second rule" in messages else (0.4, 0.86) if POLICY in messages else (0.2, 0.9)
        )
        return str(scores[slot]), []

    async with deployment_fixture(monkeypatch, tmp_path, "smolagents", answer) as state:
        schema(state.engine)
        snapshot = await freeze([row(1, "CURRENCY", "amount"), row(2, "PROTECT", "total")])
        snapshot.update(targets=[DUTY], diagnosis_fields=[DUTY], config_digest="input-bundle")
        snapshot["evaluators"][0]["code"] = (
            "def evaluate(query, expected, actual, runtime_events):\n"
            "    return {'score':float(actual),'reason':'invoice score'}"
        )
        with object_store():
            with get_db_session() as session:
                task = db.create(
                    session,
                    EvolutionTask,
                    USER,
                    TENANT,
                    title="Parent",
                    kind="offline",
                    status="RUNNING",
                    max_rounds=2,
                    batch_size=1,
                    snapshot=material.persist_snapshot(TENANT, snapshot),
                    agent_id=42,
                    base_version=7,
                )
                tid = task.task_id
                attempt = runner.add_attempt(session, task, [], USER, "BASELINE", None, target_ids=[1, 2])
                aid = attempt.attempt_id
            await runner.Experiment(tid, aid, snapshot, USER, TENANT).baseline()
            changes = []
            parent_id = None
            execution_ids = set()
            for index, value in enumerate([POLICY, POLICY + " second rule"]):
                with db.locked(tid, TENANT) as (session, task):
                    history = db.history(session, task)
                    initial, parent = runner.choose_parent(history, parent_id)
                    attempt = runner.add_attempt(
                        session, task, history, USER, "VALIDATING", parent_id, target_ids=[1], decision={}
                    )
                    delta, changes = decisions.apply_edit(changes, DUTY, value)
                    c = runner.save_candidate(session, attempt, delta, changes, USER, TENANT)
                    aid, cid = attempt.attempt_id, c.candidate_id
                    if not index:
                        first_digest = c.content_digest
                await runner.Experiment(tid, aid, snapshot, USER, TENANT).validate(
                    material.read(TENANT, initial), material.read(TENANT, parent)
                )
                with db.locked(tid, TENANT) as (session, task):
                    attempt, c = db.history(session, task)[-1]
                    assert attempt.run_count == 3 and len(set(attempt.report_refs.values())) == 2
                    comparison = material.read(TENANT, attempt.decision["comparison_ref"])
                    full = material.read(TENANT, attempt.decision["result_ref"])
                    ids = {
                        r["receipt"]["execution_id"] for r in comparison["target"]["cases"] + full["cases"]
                    }
                    assert len(ids) == 3 and ids.isdisjoint(execution_ids)
                    execution_ids.update(ids)
                    if not index:
                        assert task.selected_candidate_id == cid and attempt.result == "ACCEPTED"
                        parent_id = cid
                    else:
                        assert attempt.parent_id == parent_id and task.selected_candidate_id == parent_id
                        assert (
                            attempt.result == "REJECTED"
                            and attempt.decision["reason"] == "initial_regression"
                        )
                        assert task.consumed_runs == 8
                        runner.finish(task, USER, "round_limit")
            calls = len(state.requests)
            result = await mutations.mutate(
                parent_id,
                "approve",
                {
                    "target": {"kind": "agent_version", "agent_id": 42, "base_version": 7},
                    "content_digest": first_digest,
                },
                USER,
                TENANT,
            )
            assert result["status"] == "APPROVED" and len(state.requests) == calls
