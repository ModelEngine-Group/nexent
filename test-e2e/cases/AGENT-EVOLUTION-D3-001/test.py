# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Freeze, execute, measure and replay through the production AgentOS routes."""

import json
import re

import pytest
from d3.evolution_runtime import BASE, POLICY, TENANT, USER, deployment, deployment_fixture, execute, freeze, row
from jiuwen_bridge_runtime import stop_infrastructure
from sqlalchemy import select

from contracts.agentos import PreparedEvaluationRun
from contracts.constants import environment
from contracts.errors.exceptions import RuntimeUpstreamError
from infrastructure.object_storage.client import minio_client
from infrastructure.rdb.agent_record import AgentInfo, AgentRelation
from infrastructure.rdb.client import get_db_session
from management.db.evaluation import runs
from management.services.evolution import decisions

pytestmark = [pytest.mark.case_id("AGENT-EVOLUTION-D3-001"), pytest.mark.stage("D3")]
CHANGE = {"component": "prompt", "field_path": "agent_info.prompt", "before": BASE, "after": POLICY}
SUBTOTALS = "USD 120 CNY 200"


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    stop_infrastructure()


def _snapshot():
    with get_db_session() as session:
        return session.execute(select(AgentInfo.agent_id, AgentInfo.version_no, AgentInfo.prompt).order_by(
            AgentInfo.agent_id, AgentInfo.version_no,
        )).all()


def _answer(request):
    messages = json.dumps(request["messages"], ensure_ascii=False)
    if "currency subtotals" in messages:
        pairs = re.findall(r"(USD|CNY),(\d+)", messages)
        if not pairs:
            return "not read", []
        total = {key: sum(int(v) for name, v in pairs if name == key) for key in ("USD", "CNY")}
        return f"USD {total['USD']} CNY {total['CNY']}", []
    current = max((messages.rfind(key), key) for key in ("TURN1", "TURN2", "TURN3", "CONTROL"))[1]
    if current == "TURN1":
        return "Ready", []
    if current == "CONTROL":
        return "OK", []
    return (SUBTOTALS if POLICY in messages else "320"), []


def _stable(request):
    value = json.dumps(request, ensure_ascii=False)
    value = re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", "<timestamp>", value)
    return re.sub(r"\b[0-9a-f]{32}\b", "<run>", value)


@pytest.mark.parametrize("core", ["jiuwen", "smolagents"])
async def test_evolution_runtime_matrix(monkeypatch, tmp_path, core):
    async with deployment_fixture(monkeypatch, tmp_path, core, _answer) as state:
        original = _snapshot()
        cases = [row(1, "TURN1", "Ready", turn=1), row(2, "TURN2", SUBTOTALS, turn=2),
                 row(3, "TURN3", SUBTOTALS, turn=3), *[row(i, f"CONTROL {i}", "OK") for i in range(4, 7)]]
        snapshot = await freeze(cases)
        normal = PreparedEvaluationRun.model_validate_json(json.dumps(snapshot["prepared"]))
        normal.input.query = "TURN1"
        ordinary = await state.client.run_prepared_evaluation(normal, USER, TENANT)
        assert ordinary.receipt is None and ordinary.answer == "Ready"
        before = state.requests.pop()
        baseline = await execute(snapshot)
        assert len(state.requests) == 6 and baseline["agent_runs"] == 6
        assert _stable(state.requests[0]) == _stable(before)
        assert all(r["receipt"]["prompt_section_digest"] for r in baseline["cases"])
        assert baseline["cases"][1]["quality_score"] == 0 and baseline["cases"][1]["status"] == "VALID"
        assert "320" in str(state.requests[2]["messages"]) and SUBTOTALS not in str(state.requests[2]["messages"])

        targets = [2, 3]
        rejected = await execute(snapshot, "TARGET_EVAL", case_ids=targets, target_ids=targets, candidate_id=8,
                                 cumulative_diff=[dict(CHANGE, after="Count totals.")])
        proof = decisions.screen(baseline, rejected, targets, "rejected")
        assert not proof["qualified"] and len(state.requests) == 9
        assert [r["case_id"] for r in rejected["cases"]] == targets
        trial = dict(candidate_id=9, cumulative_diff=[CHANGE], target_ids=targets)
        screen = await execute(snapshot, "TARGET_EVAL", case_ids=targets, **trial)
        assert screen["status"] == "VALID" and screen["agent_runs"] == 3
        assert _stable(before).replace(BASE, POLICY) == _stable(state.requests[9])
        proof = decisions.screen(baseline, screen, targets, "candidate")
        assert proof["qualified"], screen
        full = await execute(snapshot, "FULL_EVAL", **trial)
        assert decisions.decide_full(baseline, baseline, full, proof, "candidate")["accepted"]
        assert sum(r["agent_runs"] for r in (baseline, screen, full)) == 15
        assert len(state.requests) == 18
        for i in (11, 14):
            assert SUBTOTALS in str(state.requests[i]["messages"]) and "320" not in str(state.requests[i]["messages"])
        assert "def evaluate" not in str(state.requests)
        assert _snapshot() == original
        assert len({r["receipt"]["execution_id"] for report in (baseline, screen, full)
                    for r in report["cases"]}) == 14
        total = len(state.requests)
        detail = runs.list_agent_evaluation_cases(full["report_ref"], TENANT)
        assert len(detail["items"]) == 6
        assert all(r["predict"]["evolution"]["status"] == "VALID" for r in detail["items"])
        assert len(state.requests) == total
        other = "jiuwen" if core == "smolagents" else "smolagents"
        deployment(monkeypatch, state, other)
        with pytest.raises(RuntimeUpstreamError) as error:
            await execute(snapshot, "TARGET_EVAL", candidate_id=8, case_ids=targets, target_ids=targets)
        assert error.value.status_code == 409
        assert runs.list_agent_evaluation_cases(full["report_ref"], TENANT)["total"] == 6
        fresh = await freeze(cases)
        assert fresh["core"] == other
        assert (await execute(fresh))["agent_runs"] == 6


@pytest.mark.parametrize("core", ["jiuwen", "smolagents"])
async def test_evolution_runtime_files(monkeypatch, tmp_path, core):
    async with deployment_fixture(monkeypatch, tmp_path, core, _answer) as state:
        bucket = environment.MINIO_DEFAULT_BUCKET or "nexent"
        refs = []
        for i, usd in enumerate((20, 50)):
            f = tmp_path / f"file{i}.csv"
            f.write_text(f"USD,100\nCNY,200\nUSD,{usd}\n", encoding="utf8")
            refs.append(f"s3://{bucket}/attachments/owner/{f.name}")
        def download(name, path, bucket):
            from pathlib import Path

            Path(path).write_bytes((tmp_path / name.split("/")[-1]).read_bytes())
            return True, path

        monkeypatch.setattr(minio_client, "download_file", download)
        monkeypatch.setattr(minio_client, "get_file_size", lambda name, bucket: (tmp_path / name.split("/")[-1]).stat().st_size)
        monkeypatch.setattr(minio_client, "get_file_stream", lambda name, bucket: (
            True, (tmp_path / name.split("/")[-1]).open("rb"),
        ))
        cases = [row(i, "currency subtotals", expected)
                 for i, expected in enumerate((SUBTOTALS, "USD 150 CNY 200"), 1)]
        for c, ref in zip(cases, refs):
            c["inputs"]["attachment_refs"] = [ref]
        snapshot = await freeze(cases)
        baseline = await execute(snapshot)
        assert [r["answer"] for r in baseline["cases"]] == [SUBTOTALS, "USD 150 CNY 200"]
        for i, usd in enumerate((20, 50)):
            assert f"USD,{usd}" in str(state.requests[i])
        for fixed in (SUBTOTALS, SUBTOTALS + " total 320", "not read"):
            state.answer = lambda request: (fixed, [])
            wrong = await execute(snapshot, case_ids=[2])
            assert not wrong["cases"][0]["passed"]
        (tmp_path / "file0.csv").write_text("USD,999", encoding="utf-8")
        with pytest.raises(RuntimeUpstreamError) as error:
            await execute(snapshot)
        assert error.value.status_code == 409


@pytest.mark.parametrize("core", ["jiuwen", "smolagents"])
async def test_evolution_runtime_delegation(monkeypatch, tmp_path, core):
    def answer(request):
        messages = str(request["messages"])
        if "RECALL_PREVIOUS" in messages:
            return "Confirmed", []
        if "PARENT_ASK" in messages and "compute subtotals" not in messages and SUBTOTALS not in messages:
            if core == "jiuwen":
                return "", [("finance_43", {"task": "compute subtotals"})]
            return '<code>\nprint(finance_43(task="compute subtotals"))\n</code>', []
        return ("320" if "PARENT_ASK" in messages else SUBTOTALS), []

    async with deployment_fixture(monkeypatch, tmp_path, core, answer) as state:
        with get_db_session() as session:
            session.add(AgentRelation(parent_agent_id=42, selected_agent_id=43, version_no=7,
                                      selected_agent_version_no=7, tenant_id=TENANT))
        snapshot = await freeze([
            row(1, "PARENT_ASK", SUBTOTALS, turn=1), row(2, "RECALL_PREVIOUS", "Confirmed", turn=2),
        ])
        report = await execute(snapshot)
        first = report["cases"][0]
        assert first["answer"] == "320", [(r.get("tools", []), r["messages"][-1]) for r in state.requests]
        assert first["quality_score"] == 0 and first["status"] == "VALID"
        assert any(e.get("invocation_id") and SUBTOTALS in str(e) for e in first["events"])
        final = str(state.requests[-1]["messages"])
        assert "320" in final and SUBTOTALS not in final
        normal = PreparedEvaluationRun.model_validate_json(json.dumps(snapshot["prepared"]))
        normal.input.query = "PARENT_ASK"
        legacy = await state.client.run_prepared_evaluation(normal, USER, TENANT)
        assert SUBTOTALS in legacy.answer and "320" in legacy.answer


async def test_evolution_runtime_alias(monkeypatch, tmp_path):
    prompt = "Reply with the word BLUE. No punctuation."

    def answer(request):
        return ("BLUE" if prompt in str(request["messages"]) else "NO"), []

    async with deployment_fixture(monkeypatch, tmp_path, "smolagents", answer) as state:
        with get_db_session() as session:
            for agent in session.scalars(select(AgentInfo).where(AgentInfo.agent_id == 42)):
                agent.name = "finance-42"
                agent.prompt = prompt
        snapshot = await freeze([row(1, "What color?", "BLUE")])
        resource = snapshot["prepared"]["resource"]
        assert resource["invocation_name"] != resource["name"]
        baseline = await execute(snapshot)
        case = baseline["cases"][0]
        assert case["passed"] and case["answer"] == "BLUE"
        assert len(state.requests) == len(case["receipt"]["requests"]) == 1
