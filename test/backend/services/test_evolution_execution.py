# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for the frozen evaluation bridge."""
import json

import pytest


def case(number, session=None, turn=0):
    return {"evaluation_set_case_id": number, "inputs": {"query": str(number)}, "label": {"answer": "private"},
            "session_id": session, "turn_order": turn}


def test_prefix_is_shared_only_by_cases_in_one_session():
    from management.services.evolution.execution import session_plan

    turns = [case(8), case(1, "A", 1), case(5, "B", 1), case(3, "A", 3), case(2, "A", 2)]
    plan = session_plan(turns, [8, 2, 3])
    assert [[c["evaluation_set_case_id"] for c in group] for group in plan] == [[8], [1, 2, 3]]
    with pytest.raises(ValueError):
        session_plan(turns[:-1], [3])
    with pytest.raises(ValueError):
        session_plan(turns, [20])


@pytest.mark.parametrize("score", [None, "bad", True, -1, float("nan"), float("inf"), 101])
def test_invalid_evaluation_is_not_zero(score):
    from nexent.core.agents.evaluation.scoring import evaluation_measurement

    metric = evaluation_measurement({"evaluator_id": 1, "score_range_max": 100}, {"score": score})
    assert metric["status"] == "INVALID"
    assert metric["quality_score"] is None


@pytest.mark.parametrize(("score", "expected"), [(0, 0.0), (36, 0.36), (100, 1.0)])
def test_score_uses_frozen_range_and_accepts_zero(score, expected):
    from nexent.core.agents.evaluation.scoring import evaluation_measurement

    metric = evaluation_measurement({"evaluator_id": 1, "score_range_max": 100}, {"score": score})
    assert metric["status"] == "VALID"
    assert metric["quality_score"] == expected


def test_bound_description_and_schema_only_change_the_selected_instance():
    from nexent.core.agents.contracts.config import ToolConfig
    from runtime.agentos.evolution import overlay_tool

    inputs = {"amount": {"description": "money", "type": "integer", "nullable": False}}
    tool = ToolConfig(name="query", class_name="Query", params={"top_k": 3},
                      description="same", description_zh="原文", inputs=json.dumps(inputs))
    row = {"tool_id": 4, "tool_instance_id": 9, "description_override": "published"}
    changes = [
        {"binding_id": 9, "tool_id": 4, "component": "tool_description", "field_path": "description",
         "after": "candidate"},
        {"binding_id": 9, "tool_id": 4, "component": "tool_parameter_description",
         "field_path": "inputs.amount.description", "after": "cents"},
        {"binding_id": 9, "tool_id": 4, "component": "tool_config", "field_path": "params.top_k", "after": 8},
    ]
    candidate = overlay_tool(tool, row, changes)
    assert candidate.description_zh == candidate.description == "candidate"
    assert json.loads(candidate.inputs)["amount"] == dict(inputs["amount"], description="cents")
    assert candidate.params["top_k"] == 8
    assert overlay_tool(tool, row, []).description == "published"
    assert overlay_tool(tool, {"tool_id": 4, "tool_instance_id": 11}, changes) == tool
    assert tool.params["top_k"] == 3 and tool.description == "same"
    changes[2]["after"] = 21
    with pytest.raises(ValueError):
        overlay_tool(tool, row, changes)


def test_ordinary_evaluation_has_no_evolution_receipt():
    from agentos.protocol import EvaluationAgentResult

    result = EvaluationAgentResult(answer="root", events=[])
    assert result.model_dump() == {"answer": "root", "events": []}


def test_config_must_be_taken_from_call_not_declaration():
    from management.services.evolution.scoring import check_effects

    diff = [{"component": "tool_config", "field_path": "params.top_k", "after": 8, "binding_id": 1, "tool_id": 2}]
    rows = [{"case_id": 3, "status": "VALID", "passed": True, "receipt": {"tools": [
        {"binding_id": 1, "tool_id": 2, "calls": [{"params": {"top_k": 3}}]},
    ]}}, {"case_id": 9, "status": "VALID", "passed": True, "receipt": {}}]
    check_effects(rows, diff, {3})
    assert rows[0]["status"] == "INCONCLUSIVE" and not rows[0]["passed"]
    assert rows[1]["status"] == "VALID"


def test_cumulative_effects_are_verified_on_original_working_cases():
    from management.services.evolution.scoring import check_effects
    from runtime.agentos.evolution import digest

    first = {"component": "tool_config", "field_path": "params.top_k", "after": 8,
             "binding_id": 1, "tool_id": 2}
    delta = {"component": "skill_content", "field_path": "content", "after": "deduplicate",
             "binding_id": 4, "skill_id": 8}
    rows = [{"case_id": 3, "status": "VALID", "receipt": {"tools": [], "skills": [
        {"binding_id": 4, "skill_id": 8, "skill_read": True, "content_digest": digest("deduplicate")},
    ]}}, {"case_id": 9, "status": "VALID", "receipt": {"skills": [], "tools": [
        {"binding_id": 1, "tool_id": 2, "calls": [{"params": {"top_k": 8}}]},
    ]}}]
    check_effects(rows[:1], [first, delta], {3}, delta=[delta], full=False)
    check_effects(rows, [first, delta], {3}, delta=[delta], full=True)
    assert all(row["status"] == "VALID" for row in rows)


def _prepared():
    from agentos.protocol import PreparedEvaluationRun

    return PreparedEvaluationRun.model_validate({
        "mode": "nexent",
        "resource": {
            "agent_id": 7, "version_no": 2, "name": "assistant", "model_alias": "evaluation_llm",
            "description": "Test", "prompt_templates": {},
            "evaluation_options": {"context_items": [
                {"type": "system", "id": "system:duty", "content": {"text": "Duty: real instructions"}},
            ]},
        },
        "models": {"llm": {"model_id": 11, "alias": "evaluation_llm", "revision": "revision-1"}},
        "input": {"query": ""},
    })


@pytest.mark.asyncio
async def test_shared_aidp_replay_keeps_the_signed_binding_and_runtime_check(mocker):
    from unittest.mock import AsyncMock

    from agentos.protocol import ToolBinding
    from tools.local.execution import local_tool_binding_id
    from management.services.evolution import execution
    from nexent.core.agents.contracts.config import ToolConfig

    prepared = _prepared()
    local = ToolConfig(name="aidp_search", class_name="AidpSearchTool")
    binding = ToolBinding(tool_id=local_tool_binding_id(local), version="1",
                          parameters={"instance_id": 8, "revision": "pinned"})
    prepared.resource.tools = [binding]
    mocker.patch.object(execution, "prepare_evaluation_snapshot", return_value=prepared)
    client = mocker.patch.object(execution, "_agentos_client").return_value
    client.evaluation_profile = AsyncMock(return_value={
        "core": "smolagents", "runtime_build": "build", "replayable": True,
    })
    args = dict(agent_id=7, agent_version_no=2, cases=[case(1)], user_id="owner", tenant_id="tenant")
    frozen = await execution.freeze_execution(**args)
    assert frozen["prepared"]["resource"]["tools"] == [binding.model_dump(mode="json")]
    client.evaluation_profile.assert_awaited_once_with(prepared, "owner", "tenant")

    prepared.resource.tools.append(ToolBinding(tool_id="mcp", version="1"))
    client.evaluation_profile.return_value = {"replayable": False}
    with pytest.raises(ValueError, match="tool_not_replayable"):
        await execution.freeze_execution(**args)
    client.evaluation_profile.return_value = {"replayable": False, "reason": "tool_service_unavailable"}
    with pytest.raises(ValueError, match="tool_service_unavailable"):
        await execution.freeze_execution(**args)


@pytest.mark.parametrize("name", ["ind_aidp_search", "sdk_local:aidp_search", "send_email"])
def test_shared_aidp_replay_still_rejects_unapproved_child_tools(name):
    from agentos.protocol import ToolBinding
    from management.services.evolution.execution import _check_resources

    resource = _prepared().resource
    resource.tools = [ToolBinding(tool_id="aidp_search", version="1")]
    child = _prepared().resource
    child.tools = [ToolBinding(tool_id=name, version="1")]
    resource.subagents = [child]
    with pytest.raises(ValueError, match="tool_not_replayable"):
        _check_resources(resource)


@pytest.mark.asyncio
async def test_execution_reuses_prefix_and_never_sends_private_labels(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from agentos.protocol import EvaluationAgentResult
    from management.services.evolution import execution
    from runtime.agentos.evolution import EvaluationProbe, runtime_profile

    fail_at = None
    received = []
    report = MagicMock()
    report.create_agent_evaluation.return_value = {"agent_evaluation_id": 53}
    report.list_agent_evaluation_cases.return_value = {"items": [
        {"evaluation_set_case_id": cid, "agent_evaluation_case_id": 100 + cid} for cid in [2, 3]
    ]}
    monkeypatch.setattr(execution, "runs", report)
    monkeypatch.setattr("web.server.agent_attachment_input.validate_attachment_references", MagicMock())
    monkeypatch.setattr(execution, "_files_for", AsyncMock(return_value={
        "s3://tenant/first.txt": "first", "s3://tenant/second.txt": "second",
    }))
    monkeypatch.setattr(execution, "prepare_evaluation_snapshot", AsyncMock(return_value=_prepared()))
    client = MagicMock()
    client.evaluation_profile = AsyncMock(return_value=dict(runtime_profile(), replayable=True))

    async def run(payload, user_id, tenant_id):
        received.append(payload)
        probe = EvaluationProbe(payload.evolution_scope, payload.resource)
        probe.model_request([{"role": "system", "content": "Duty: real instructions"}])
        receipt = probe.receipt(str(len(received)), [])
        receipt["root_answer"] = "" if len(received) == fail_at else "root" + str(len(received))
        return EvaluationAgentResult(answer="child", events=[], receipt=receipt)

    client.run_prepared_evaluation = run
    monkeypatch.setattr(execution, "_agentos_client", lambda: client)
    turns = [case(i, "chat", i) for i in range(1, 4)]
    turns[0]["inputs"]["context"] = "earlier conversation"
    turns[0]["inputs"]["attachment_refs"] = ["s3://tenant/first.txt"]
    turns[1]["inputs"]["attachment_refs"] = ["s3://tenant/second.txt"]
    assets = await execution.freeze_execution(
        agent_id=7, agent_version_no=2, user_id="u", tenant_id="t", cases=turns,
    )
    snapshot = {
        **assets, "agent_id": 7, "agent_version_no": 2, "primary_evaluator_id": 6, "evaluation_set_id": 4,
        "cases": turns, "case_ids": [2, 3],
        "evaluators": [{"evaluator_type": "code", "evaluator_id": 6, "name": "business",
                        "code": "def evaluate(query, expected, actual, runtime_events):\n"
                                "    return {'score': int(actual == 'root' + query)}"}],
    }
    completed = {}
    result = await execution.execute_phase(
        checkpoint=lambda row, _: completed.update({str(row["case_id"]): row}),
        task_id=13, attempt_id=1, phase="BASELINE", user_id="u", tenant_id="t", snapshot=snapshot,
    )
    assert result["report_ref"] == 53
    assert result["agent_runs"] == 3
    assert [r["answer"] for r in result["cases"]] == ["root2", "root3"]
    assert all(row["passed"] for row in result["cases"])
    assert report.update_agent_evaluation_case_result.call_count == 2
    assert received[0].input.history[0].content == "earlier conversation"
    assert received[1].input.history[0].content == "earlier conversation"
    assert received[1].input.history[1].attachment_refs[0].name == "first.txt"
    assert received[1].input.attachment_refs[0].name == "second.txt"
    assert received[2].input.history[-1].content == "root2"
    assert len({r.conversation_id for r in received}) == 3
    assert set(completed) == {"1", "2", "3"}
    completed.pop("3")
    resumed = await execution.execute_phase(
        task_id=13, attempt_id=2, phase="BASELINE", user_id="u", tenant_id="t", snapshot=snapshot, completed=completed,
    )
    assert resumed["agent_runs"] == 1 and len(received) == 4
    assert received[-1].input.history == received[2].input.history
    assert [row["answer"] for row in resumed["cases"]] == ["root2", "root4"]
    assert all("private" not in r.model_dump_json() and "child" not in r.model_dump_json() for r in received)

    for fail_at in (3, 1):
        received.clear()
        report.reset_mock()
        with pytest.raises(ValueError, match="root_answer_missing") as caught:
            await execution.execute_phase(
                task_id=13, attempt_id=3, phase="BASELINE", user_id="u", tenant_id="t", snapshot=snapshot,
            )
        failure = caught.value.failure
        assert failure["step"] == "receipt" and failure["case_id"] == fail_at
        assert failure["execution_id"] == str(fail_at)
        assert failure["prefix"] is (fail_at == 1)
        assert failure["completed"] == int(fail_at == 3) and failure["total"] == 2
        calls = report.update_agent_evaluation_case_result.call_args_list
        if fail_at == 3:
            assert [c.args[0] for c in calls] == [102, 103]
            assert calls[0].args[2] == execution.EvalCaseStatus.COMPLETED
            assert calls[1].args[2] == execution.EvalCaseStatus.FAILED
            assert calls[1].kwargs["error_message"] == "root_answer_missing"
            assert not calls[1].kwargs.get("pass_status")
        else:
            assert not calls


def test_new_skill_is_staged_only_in_the_disposable_execution(monkeypatch, tmp_path):
    from agentos.protocol import EvolutionScope
    from agentos.identity import ServicePrincipal
    from runtime.agentos.evolution import EvaluationProbe, digest
    from runtime.agentos.prepared.skills import materialize_skill_tools
    from nexent.core.tools.read_skill_md_tool import ReadSkillMdTool

    candidate = {"name": "refund-guide", "description": "Refunds", "content": "Deduplicate IDs."}
    prepared = _prepared()
    scope = EvolutionScope(task_id=2, attempt_id=4, phase="FULL_EVAL", case_id=6, expected_core="jiuwen",
                           expected_runtime_build="1", asset_digest="snapshot", new_skill=candidate)
    probe = EvaluationProbe(scope, prepared.resource)
    monkeypatch.setattr("runtime.agentos.prepared.skills.skill_stage_path", lambda *a, **kw: tmp_path)
    configs, mounted = materialize_skill_tools(
        prepared.resource, ServicePrincipal("u", "t"), "workspace", evaluation_probe=probe,
    )
    assert not mounted
    assert not prepared.resource.skill_refs
    config = configs["read_skill_md"]
    tool = ReadSkillMdTool(tenant_id="t", **config.params)
    probe.observe_tool(tool, config)
    probe.model_request([{"role": "system", "content": "refund-guide: Refunds"}])
    tool.forward("refund-guide", ["unknown.md"])
    assert not probe.skills["refund-guide"]["skill_read"]
    assert tool.forward("refund-guide").strip() == candidate["content"]
    assert probe.skills["refund-guide"]["content_digest"] == digest(candidate["content"])
    assert probe.skills["refund-guide"]["description_digest"] == digest(candidate["description"])


def test_real_skill_derivation_preserves_metadata_and_original_files():
    from runtime.agentos.evolution import overlay_skill

    original = {"SKILL.md": b"---\nname: refund\ndescription: Old\nlicense: MIT\n---\nDo it.",
                "scripts/a.py": b"pass"}
    row = {"instance_id": 8, "skill_id": 3, "name": "refund"}
    changed = overlay_skill(row, original, [
        {"component": "skill_description", "binding_id": 8, "skill_id": 3, "field_path": "description",
         "after": "Handle refunds"},
        {"component": "skill_content", "binding_id": 8, "skill_id": 3, "field_path": "content",
         "after": "Deduplicate the refund ID."},
    ])
    assert b"license: MIT" in changed["SKILL.md"]
    assert b"Handle refunds" in changed["SKILL.md"] and b"Deduplicate" in changed["SKILL.md"]
    assert changed["scripts/a.py"] == original["scripts/a.py"]
    assert b"Do it." in original["SKILL.md"]


@pytest.mark.parametrize(("answer", "quality"), [
    ('{"score":0}', 0.0), ('{"score":1}', 1.0), ('{"score":NaN}', None), ('{}', None),
    ('{"score":2}', None), ("", None), ("not json", None),
])
@pytest.mark.asyncio
async def test_llm_measurements_keep_parse_errors_separate_from_wrong_answers(monkeypatch, answer, quality):
    from unittest.mock import AsyncMock

    from management.services.evolution import scoring

    judge = AsyncMock(return_value=answer)
    monkeypatch.setattr(scoring, "invoke_chat_prompt", judge)
    ev = {"evaluator_id": 3, "name": "judge", "evaluator_type": "llm", "prompt": "{{actual}} vs {{expected}}"}
    snapshot = {"judge_model_id": 8, "prepared": {"language": "en"}}
    receipt = {"execution_id": "execution", "root_answer": "root"}
    metric = await scoring._measure(ev, snapshot, case(9), receipt, [], [], "owner", "tenant")
    assert judge.await_args.kwargs["user_prompt"] == "root vs private"
    assert metric["status"] == ("INVALID" if quality is None else "VALID")
    assert metric["quality_score"] == quality
    assert metric["passed"] == (quality == 1.0)


@pytest.mark.parametrize(("wrong", "reason"), [
    ("unread", "missing_skill_read"), ("same", "unchanged_variant_answer"),
    ("negative", "unexpected_skill_read"), ("rename", "missing_skill_description"),
])
def test_joint_validation_checks_skill_selection_and_changed_inputs(wrong, reason):
    from management.services.evolution.scoring import check_joint_skill
    from runtime.agentos.evolution import digest

    skill = {"name": "refunds", "description": "Apply refunds", "content": "Deduplicate payments"}
    groups = {"positive": [1], "varied_input": [2], "negative": [3], "regression": [4]}
    rows = []
    for i in (1, 2, 3, 4):
        guide = dict(name=skill["name"], description_digest=digest(skill["description"]), skill_read=i < 3,
                     content_digest=digest(skill["content"]))
        rows.append(dict(case_id=i, status="VALID", passed=True, answer=str(i), receipt={"skills": [guide]}))
    if wrong == "unread":
        rows[0]["receipt"]["skills"][0]["skill_read"] = False
    elif wrong == "same":
        rows[1]["answer"] = rows[0]["answer"]
    elif wrong == "negative":
        rows[2]["receipt"]["skills"][0]["skill_read"] = True
    elif wrong == "rename":
        rows[0]["receipt"]["skills"][0]["name"] = "other"
    check_joint_skill(rows, skill, groups)
    assert [r["reason"] for r in rows if not r["passed"]] == [reason]


def test_same_named_subagent_tool_cannot_prove_the_root_binding():
    from types import SimpleNamespace

    from nexent.core.agents.contracts.config import ToolConfig
    from runtime.agentos.evolution import EvaluationProbe

    scope = SimpleNamespace(changes=[])
    probe = EvaluationProbe(scope, _prepared().resource)
    root = ToolConfig(name="query", class_name="Query", params={})
    child = root.model_copy()
    bound = probe.bind_tool(root, {"tool_instance_id": 41, "tool_id": 38})
    probe.record_call(child, {"amount": 3}, "child")
    assert not probe.tools["query"]["calls"]
    probe.record_call(bound, {"amount": 4}, "root")
    assert [row["arguments"]["amount"] for row in probe.tools["query"]["calls"]] == [4]


def test_missing_effect_on_second_target_and_unrelated_skill_read():
    from management.services.evolution.scoring import _text_digest, check_effects

    change = dict(component="skill_description", binding_id=8, skill_id=7, field_path="description", after="route")
    def row(cid, read):
        skill = dict(binding_id=8, skill_id=7, description_digest=_text_digest("route"), skill_read=read)
        return dict(case_id=cid, status="VALID", passed=True, receipt={"skills": [skill]})

    rows = [row(1, True), row(2, False), row(3, False)]
    check_effects(rows, [change], [1, 2])
    assert [r["status"] for r in rows] == ["VALID", "INCONCLUSIVE", "VALID"]
    rows = [row(1, True), row(2, True), row(3, True)]
    check_effects(rows, [change], [1, 2])
    assert rows[2]["status"] == "INCONCLUSIVE"
    assert rows[2]["reason"] == "missing_effect:skill_negative_control"
    rows = [row(1, True), row(2, True), row(3, False)]
    check_effects(rows, [change], [1, 2])
    assert all(r["status"] == "VALID" for r in rows)


def test_effect_summary_restricts_values_to_edited_numeric_fields():
    from management.services.evolution.scoring import case_evidence

    arg = dict(component="tool_parameter_description", tool_id=5, binding_id=3,
               field_path="inputs.amount.description", after="cents")
    preset = dict(component="tool_config", tool_id=5, binding_id=3, field_path="params.top_k", after=8)
    calls = [{"arguments": {"amount": 1234, "note": "private"}, "params": {"top_k": 8, "path": "private"}},
             {"arguments": {"amount": "private"}, "params": {}}]
    rows = [dict(case_id=1, receipt=dict(execution_id="run-1", tools=[
        dict(binding_id=3, tool_id=5, calls=calls, parameter_digests={}),
    ]))]
    entry = case_evidence(rows, [arg, preset])[0]
    assert entry["execution_id"] == "run-1" and "private" not in str(entry)
    assert [e["values"] for e in entry["effects"]] == [[1234], [8]]
    assert [e["observed"] for e in entry["effects"]] == [False, True]


def test_runtime_mismatch_is_specific_to_the_agentos_contract():
    from agentos.errors import RuntimeUpstreamError
    from management.services.evolution.execution import is_runtime_mismatch

    payload = b'{"message":{"code":"AGENTOS_RUNTIME_MISMATCH"}}'
    assert is_runtime_mismatch(RuntimeUpstreamError(409, payload, {}))
    assert is_runtime_mismatch(ValueError("runtime_mismatch"))
    assert not is_runtime_mismatch(RuntimeUpstreamError(500, payload, {}))
    for data in [b"busy", b"{}", b'{"message":{"code":"other"}}', b'{"message":"AGENTOS_RUNTIME_MISMATCH"}']:
        assert not is_runtime_mismatch(RuntimeUpstreamError(409, data, {}))


def test_old_candidate_can_be_opened_without_skill_evidence():
    from management.services.evolution.scoring import case_evidence

    row = {"case_id": 2, "receipt": {"execution_id": "legacy"}}
    change = dict(component="skill_content", binding_id=3, skill_id=7, after="corrected")
    effect = case_evidence([row], [change])[0]["effects"][0]
    assert not effect["skill_read"] and not effect["observed"]


def _process_template():
    from pathlib import Path

    return (Path(__file__).resolve().parents[3] / "frontend/const/process_evaluator.py").read_text("utf-8")


def _lookup(cid, term="item", page=1, content="same", kind="tool_result"):
    return [
        {"type": "tool", "tool_name": "aidp_search", "tool_arguments": {"query": term, "page": page},
         "tool_call_id": cid, "step_id": cid},
        {"type": kind, "step_id": cid, "content": content},
    ]


def test_process_template_handles_parallel_calls_denials_and_execution_exceptions():
    from nexent.core.agents.evaluation.scoring import evaluate_code
    from management.services.evaluation.rules import validate_code_evaluator

    code = _process_template()
    validate_code_evaluator(code)
    ev = {"code": code}
    events = [{"type": "tool", "tool_name": "parallel_executor"}]
    events += _lookup(1) * 2 + _lookup(2) + _lookup(3) + _lookup(4, page=2)
    events += _lookup(5, "other", content="HTTP 403", kind="warning")
    events += _lookup(6, "other", content="HTTP 403", kind="warning")
    events += _lookup(7, "retry", content="HTTP 503", kind="error") + _lookup(8, "retry")
    error = "ModuleNotFoundError: No module named 'aidp_search'"
    events += [{"type": "model_output_code", "content": error}]
    events += [{"type": "error", "step_id": 9, "content": error}] * 2
    result = evaluate_code(ev, "", "", "", events)
    assert result["score"] == 0
    assert result["process_metrics"] == dict(calls=8, repeats=1, failures=3, retries=1, import_errors=1, missing_steps=0)
    assert evaluate_code(ev, "", "", "", [])["score"] is None
    assert evaluate_code(ev, "", "", "", events[-7:-2])["score"] == 1


@pytest.mark.asyncio
async def test_process_evidence_pairs_only_matching_cases_and_does_not_reward_skipping():
    from management.services.evolution.scoring import assess_case, process_summary

    code = _process_template().replace('required = [""]', 'required = ["old", "new"]')
    snapshot = {"primary_evaluator_id": 1, "required_evaluator_ids": [2], "evaluators": [
        {"evaluator_type": "code", "evaluator_id": 1, "name": "efficiency", "code": code},
        {"evaluator_type": "code", "evaluator_id": 2, "name": "steps",
         "code": code.replace('mode = "efficiency"', 'mode = "steps"')},
    ]}

    async def judge(events):
        return await assess_case(snapshot, case(1), {"root_answer": "correct", "execution_id": "run"},
                                 events, [], "u", "t")

    start = await judge(_lookup(1, "old") + _lookup(2, "old") + _lookup(3, "old") + _lookup(4, "new"))
    end = await judge(_lookup(1, "old") + _lookup(2, "new"))
    skipped = await judge(_lookup(1, "old"))
    assert start["required_passed"] and not start["passed"] and end["passed"]
    assert not skipped["required_passed"] and not skipped["passed"]
    metrics = process_summary({"cases": [start, {"case_id": 2}]}, {"cases": [end]})["process"]
    assert metrics[0]["counts"]["calls"] == [4, 2]
    assert metrics[1]["counts"]["repeats"] == [1, 0]
    assert process_summary({"cases": [{"case_id": 1}]}, {"cases": [end]}) == {}


def test_script_grants_follow_the_frozen_binding_and_exact_version():
    from management.services.evolution.execution import script_grants
    from management.services.evolution.scoring import _observed

    target = dict(component="skill_script", binding_id=10, skill_id=1, field_path="scripts/fee.py", value="print(30)")
    edit = dict(target, after="print(50)")
    original, = script_grants([target], [], None, None)
    current, = script_grants([target], [edit], None, 8)
    assert original.sha256 != current.sha256
    assert not script_grants([], [edit], None, 8)
    call = dict(path=current.path, sha256=current.sha256, success=True)
    receipt = {"skills": [dict(binding_id=10, skill_id=1, skill_read=True, script_calls=[call])]}
    assert not _observed(edit, receipt)
    call.update(arguments_digest="a" * 64, result_digest="b" * 64)
    assert _observed(edit, receipt)
    for wrong in [dict(arguments_digest=""), dict(result_digest=None), dict(sha256=original.sha256), dict(path="scripts/other.py"), dict(success=False)]:
        receipt["skills"][0]["script_calls"] = [{**call, **wrong}]
        assert not _observed(edit, receipt)


@pytest.mark.parametrize("scenario", ["valid", "workspace", "no_sandbox", "upload", "changed", "wrong_path", "failed"])
def test_script_probe_checks_staged_identity_on_aliased_tool(tmp_path, scenario):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from contracts.evolution_skill import ScriptGrant, script_digest
    from nexent.core.tools.run_skill_script_tool import RunSkillScriptTool
    from runtime.agentos.evolution import EvaluationProbe

    path = "scripts/fee.py"
    code = "print(30)"
    grant = ScriptGrant(skill_id=3, binding_id=8, path=path, sha256=script_digest(code))
    scope = SimpleNamespace(changes=[], candidate_id=None, script_grants=[grant])
    probe = EvaluationProbe(scope, _prepared().resource)
    files = {"SKILL.md": b"---\nname: refund\ndescription: Test\n---\nDo it.", path: code.encode()}
    probe.stage_skill(dict(skill_id=3, instance_id=8, name="refund"), files)
    target = tmp_path / "tenant" / "refund" / path
    target.parent.mkdir(parents=True)
    target.write_text("print(20)" if scenario == "changed" else code)
    execute = Mock(return_value='{"exit_code":1}' if scenario == "failed" else '{"output":"secret"}')
    tool = RunSkillScriptTool(local_skills_dir=str(tmp_path), tenant_id="tenant", agent_id=4,
                              isolated_skills_root=True, authorized_skill_names=["refund"],
                              execution_backend=None if scenario == "no_sandbox" else execute,
                              artifact_uploader=Mock() if scenario == "upload" else None)
    probe.observe_tool(tool, SimpleNamespace(name="alias", class_name="RunSkillScriptTool"))
    if scenario not in ("valid", "failed"):
        with pytest.raises(PermissionError):
            tool.forward("refund", "scripts/../scripts/fee.py" if scenario == "wrong_path" else path,
                         source="workspace" if scenario == "workspace" else "skill")
        assert probe.blocked
        execute.assert_not_called()
        return
    tool.forward("refund", path, params="secret")
    execute.assert_called_once()
    call, = probe.skills["refund"]["script_calls"]
    assert call["success"] == (scenario == "valid") and call["sha256"] == grant.sha256
    assert "secret" not in str(call) and call["result_digest"]


@pytest.mark.parametrize("original", ["missing", "wrong_binding", "wrong_hash", "valid"])
def test_script_promotion_requires_original_per_case(original):
    from contracts.evolution_skill import script_digest
    from management.services.evolution.decisions import screen, decide_full
    from management.services.evolution.scoring import check_effects

    edit = dict(component="skill_script", skill_id=2, binding_id=3, field_path="scripts/fee.py",
                before="print(30)", after="print(50)")

    def report(candidate):
        call = dict(path=edit["field_path"], success=True, arguments_digest="a" * 64,
                    result_digest="b" * 64, sha256=script_digest(edit["after" if candidate else "before"]))
        guide = dict(binding_id=3, skill_id=2, skill_read=True, script_calls=[call])
        if not candidate:
            if original == "wrong_binding":
                guide.update(binding_id=4)
            if original == "missing":
                guide.update(script_calls=[])
            if original == "wrong_hash":
                call.update(sha256=script_digest(edit["after"]))
        row = dict(case_id=1, status="VALID", required_passed=True, quality_score=int(candidate),
                   receipt={"skills": [guide]})
        return dict(status="VALID", cases=[row])

    base, target, full = report(False), report(True), report(True)
    for r in (target, full):
        check_effects(r["cases"], [edit], {1}, delta=[edit], full=r is full)
    proof = screen(base, target, [1], "id")
    assert proof["qualified"] == (original == "valid")
    if proof["qualified"]:
        assert decide_full(base, base, full, proof, "id")["accepted"]
    else:
        assert proof["reason"] == "missing_script_baseline"


@pytest.mark.parametrize("variant", ["same", "missing", "same_input", "same_result", "changed"])
def test_joint_script_requires_observed_variation(variant):
    from contracts.evolution_skill import script_digest
    from management.services.evolution.scoring import check_joint_skill
    from runtime.agentos.evolution import digest

    path, code = "scripts/fee.py", "print(50)"
    skill = dict(name="fee", description="calculate", content="run", files={path: code})
    groups = dict(positive=[1], varied_input=[2], negative=[3], regression=[4])
    rows = []
    for i in (2, 1, 3, 4):
        call = dict(path=path, success=True, sha256=script_digest(code),
                    arguments_digest=digest(i if variant in ("changed", "same_result") else 1),
                    result_digest=digest(i if variant in ("changed", "same_input") else 1))
        if variant == "missing":
            del call["arguments_digest"]
        guide = dict(name="fee", description_digest=digest("calculate"), skill_read=i <= 2,
                     content_digest=digest("run"), script_calls=[call] if i <= 2 else [])
        rows.append(dict(case_id=i, status="VALID", passed=True, answer=str(i), receipt={"skills": [guide]}))
    check_joint_skill(rows, skill, groups)
    assert all(row["passed"] for row in rows) == (variant == "changed")


def test_evaluation_tool_result_is_correlated_and_has_no_raw_body():
    from nexent.core.agents.cores.smolagents import core_agent as core_agent_module
    from nexent.core.utils.observer import MessageObserver

    observer = MessageObserver()
    observer.capture_tool_results = True

    def run(number):
        if number == 0:
            raise ValueError("private")
        return {"success": number > 0, "data": "private"}

    tool = type("Lookup", (), {"name": "lookup", "inputs": {"number": {}}})()
    tool.forward = run
    core_agent_module._wrap_tool_for_observer(tool, observer, "agent")
    for number in (1, -1, 0):
        if number:
            assert tool.forward(number) == run(number)
        else:
            with pytest.raises(ValueError, match="private"):
                tool.forward(number)
        call, result = [json.loads(msg) for msg in observer.get_cached_message()]
        assert result["type"] == "tool_result" and result["tool_call_id"] == call["tool_call_id"]
        assert result["is_error"] == (number <= 0)
        assert result["result"] and "private" not in str(result)


def test_tool_discovery_errors_are_distinct_from_unsafe_replay(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from nexent.core.agents.resources import mcp
    from runtime.agentos.prepared import mcp as prepared_mcp
    from runtime.agentos.evolution import ToolDiscoveryError, verify_replay

    payload = SimpleNamespace(resource=SimpleNamespace(tools=[], subagents=[]))
    monkeypatch.setattr(prepared_mcp, "PreparedMCP", lambda actor: SimpleNamespace(hosts={"a": {}}))
    probe = AsyncMock(side_effect=[False, TimeoutError("private address"), True])
    monkeypatch.setattr(mcp, "supports_read_only_replay", probe)
    assert asyncio.run(verify_replay(payload, None)) is False
    with pytest.raises(ToolDiscoveryError) as error:
        asyncio.run(verify_replay(payload, None))
    assert "private" not in str(error.value)
    assert asyncio.run(verify_replay(payload, None)) is True


@pytest.mark.asyncio
async def test_runtime_profile_reports_discovery_failure_without_transport_details(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from runtime.agentos import evolution
    from runtime.agentos.evaluation import router as evaluation

    route = next(r for r in evaluation.create_evaluation_router().routes
                 if r.path == evaluation.AgentOperation.EVALUATION_PROFILE.value)
    monkeypatch.setattr(evolution, "runtime_profile", lambda: {"core": "jiuwen"})
    monkeypatch.setattr(evolution, "verify_replay", AsyncMock(side_effect=evolution.ToolDiscoveryError("private")))
    request = SimpleNamespace(scope={evaluation.PRINCIPAL_KEY: object(),
                                     evaluation.BODY_KEY: _prepared().model_dump_json()})
    assert await route.endpoint(request) == {
        "core": "jiuwen", "replayable": False, "reason": "tool_service_unavailable",
    }


def test_mixed_selection_rechecks_references_and_shared_answers(monkeypatch):
    from contracts.errors.exceptions import AppException
    from management.services.evolution import validation

    original = dict(evaluation_set_case_id=4, inputs={"query": "cold"}, label={"answer": "50"})
    chosen = dict(original, set_ref={"evaluation_set_id": 34, "evaluation_set_case_id": 4})
    monkeypatch.setattr(validation.context, "get_evaluation_set", lambda *_: {"name": "fees"})
    monkeypatch.setattr(validation.context, "get_evaluation_set_cases_all", lambda *_: [original])
    validation.check_material([chosen], [], "u", "t")
    validation.check_match([original], [4], [original], [], "u", "t")
    stale = dict(chosen, label={"answer": "30"})
    with pytest.raises(AppException) as error:
        validation.check_material([stale], [], "u", "t")
    assert error.value.details["reason"] == "validation_changed"
    with pytest.raises(AppException) as error:
        validation.check_match([original], [4], [dict(original, inputs={"query": "other"})], [], "u", "t")
    assert error.value.details["reason"] == "validation_changed"
    with pytest.raises(AppException) as error:
        validation.check_material([chosen], [{"conversation_id": 7}], "u", "t")
    assert error.value.details["reason"] == "source_not_covered"
