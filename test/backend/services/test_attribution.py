# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from contracts.errors.exceptions import AppException
from management.services.evolution import attribution as service
from management.services.evolution import trace_agent as agent


SOURCE = dict(conversation_id=1, assistant_message_id=7, reply_revision=1, feedback_revision=0)


def trace():
    return dict(source=SOURCE, question="help", answer="done", segments=[dict(trajectory_id="a", complete=True)],
                nodes=[dict(node_id="n", trajectory_id="a", trace_id="t", span_id="s", name="lookup",
                            agent_id="4", agent_version_no=0, agent_node_id="n", dispatched=True, executor=False,
                            rejection=None, kind="tool", business_status="failed", input={"query": "private details"},
                            output="error", duration_ms=10)])


def finding(ref="E1"):
    return dict(status="findings", findings=[dict(phenomenon="Failure", impact="No data", cause="timeout",
                alternative="permission", expected="a result", verification="check results", evidence=[ref])])


@pytest.mark.asyncio
async def test_zero_one_and_two_model_calls(monkeypatch):
    ask = AsyncMock(side_effect=[finding(), {"inspect": ["E1"]}, finding()])
    monkeypatch.setattr(agent, "_ask", ask)
    record = trace()
    stats = await agent.analyze_trace(record, "u", "t", "统计工具调用次数", "auto")
    assert not ask.called and stats["statistics"]["tool_calls"] == 1
    once = await agent.analyze_trace(record, "u", "t", "", "auto")
    assert once["model_calls"] == 1 and once["findings"][0]["evidence"][0]["span_id"] == "s"
    twice = await agent.analyze_trace(record, "u", "t", "", "deep")
    assert twice["model_calls"] == 2 and ask.await_count == 3
    assert "private details" not in json.dumps(ask.await_args_list[1].args)
    assert "private details" in json.dumps(ask.await_args_list[2].args)


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [finding("E99"), {"inspect": ["E99"]}, {"inspect": ["E1"]}])
async def test_invalid_reference_or_further_read_fails_closed(monkeypatch, answer):
    ask = AsyncMock(return_value=answer)
    monkeypatch.setattr(agent, "_ask", ask)
    with pytest.raises(ValueError):
        await agent.analyze_trace(trace(), "u", "t", "", "auto")
    assert ask.await_count <= (3 if "inspect" in answer else 2)


@pytest.mark.asyncio
async def test_batch_isolation_and_version_attribution(monkeypatch):
    other = dict(SOURCE, assistant_message_id=9)
    original = trace()
    original["nodes"].append(dict(original["nodes"][0], node_id="z", span_id="z", agent_version_no=2))
    answer = finding()
    answer["findings"][0]["evidence"].append("E2")
    monkeypatch.setattr(agent, "_ask", AsyncMock(return_value=answer))
    monkeypatch.setattr(service, "_load", AsyncMock(side_effect=[original, ValueError("secret")]))
    result = await service.analyze(service.Analysis(sources=[SOURCE, SOURCE, other]), "u", "t")
    assert result["counts"]["replies"] == 2 and result["counts"]["failed"] == 1
    assert [g["agent_version_no"] for g in result["groups"] if g["cause"] == "timeout"] == [0, 2]
    assert "secret" not in json.dumps(result)


@pytest.mark.asyncio
async def test_execution_only_does_not_send_other_turns_and_preserves_uncertainty(monkeypatch):
    source = {"conversation_id": 1, "trajectory_id": "65871abb-0feb-44cf-8abe-1ed9a0a02aee"}
    record = trace()
    node = record["nodes"][0]
    node.update(trajectory_id=source["trajectory_id"], business_status="completed", output="revised policy")
    record.update(source=source, run_id="linked", segments=[{"complete": True, "trajectory_id": source["trajectory_id"]}])
    monkeypatch.setattr(service, "_load", AsyncMock(return_value=record))
    prior = AsyncMock(return_value=[{"question": "unselected", "answer": "hidden answer"}])
    monkeypatch.setattr(service, "run_blocking", prior)
    provider = AsyncMock(side_effect=[json.dumps({"inspect": ["E1"]}), json.dumps(finding())])
    monkeypatch.setattr(agent, "run_blocking", AsyncMock(return_value=42))
    monkeypatch.setattr(agent, "invoke_chat_prompt", provider)
    report = await service.analyze(service.Analysis(sources=[source]), "ops", "tenant")
    prior.assert_not_called()
    assert provider.await_count == 2
    sent = provider.await_args.kwargs
    payload, prompt = json.loads(sent["user_prompt"]), sent["system_prompt"]
    assert "prior_turns" not in payload and "hidden answer" not in json.dumps(payload)
    assert set(payload["inspected"]) == {"E1"} and payload["inspected"]["E1"]["output"] == "revised policy"
    assert "model input" in prompt and "tool result" in prompt
    item, = report["items"]
    assert item["source"] == source and item["findings"][0]["missing"] == ["model_input_unverified"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("change", "reason"), [
    ("forged", "unknown_evidence"), ("old_root", "invalid_root_agent"),
    ("child", "invalid_root_agent"), ("unknown_version", "invalid_root_agent"),
    ("current", None),
])
async def test_trace_plan_rechecks_exact_root_version_and_step_owner(mocker, change, reason):
    from management.services.evolution import context
    from management.services.evolution.preflight import Evidence, Issue

    root = {"trajectory_id": "run", "node_id": "a", "trace_id": "trace", "span_id": "root", "root": True,
            "agent_id": "42", "agent_node_id": "a", "agent_version_no": 7, "name": "main"}
    if change in ("old_root", "unknown_version"):
        root["agent_version_no"] = 5 if change == "old_root" else None
    step = {**root, "root": False, "name": "lookup", "dispatched": True,
            "node_id": "b", "span_id": "step", "kind": "tool"}
    if change == "child":
        step["agent_node_id"] = "also-42"
    ref = Evidence(trajectory_id="run", node_id="b", trace_id="trace", span_id="other" if change == "forged" else "step")
    issue = Issue(cause="wrong policy", expected="updated", verification="compare", evidence=[ref])
    request = SimpleNamespace(agent_id=42, agent_version_no=7, trace_sources=[SimpleNamespace(conversation_id=1)],
                              issues=[issue], scope_mode="auto", primary_evaluator_id=None, evaluation_set_id=None,
                              matched_cases=None, cases=None)
    mocker.patch.object(context, "query_current_version_no", return_value=7)
    mocker.patch.object(service, "_load", AsyncMock(return_value={"source": SOURCE, "nodes": [root, step]}))
    prepare = mocker.patch("management.services.agent.preparation.evaluation_snapshot.prepare_evaluation_snapshot",
                           new_callable=AsyncMock)
    prepare.return_value.model_dump = lambda **_: {"resource": {}}
    prepare.return_value.models = SimpleNamespace(llm=SimpleNamespace(model_id=1))
    mocker.patch.object(context, "matching_rule", return_value=None)
    tool = {"component": "tool_description", "binding_id": 4, "name": "lookup"}
    mocker.patch.object(context, "root_targets", return_value=[tool])
    compile_plan = mocker.patch.object(context, "compile_plan")
    if reason:
        with pytest.raises(AppException) as error:
            await context.trace_plan(request, {"name": "agent"}, [], "ops", "tenant")
        assert error.value.details["reason"] == reason
        prepare.assert_not_called()
        compile_plan.assert_not_called()
    else:
        await context.trace_plan(request, {"name": "agent"}, [], "ops", "tenant")
        assert compile_plan.call_args.args[2] == [tool]


@pytest.mark.asyncio
async def test_deep_across_segments_rejected_before_model(monkeypatch):
    data = trace()
    data["segments"] *= 2
    monkeypatch.setattr(service, "_load", AsyncMock(return_value=data))
    ask = AsyncMock()
    monkeypatch.setattr(agent, "_ask", ask)
    with pytest.raises(AppException) as e:
        await service.analyze(service.Analysis(sources=[SOURCE], mode="deep"), "u", "t")
    assert e.value.http_status == 422 and not ask.called


@pytest.mark.asyncio
async def test_overlapping_sources_keep_selection_and_share_evidence(monkeypatch):
    execution = dict(conversation_id=1, trajectory_id="65871abb-0feb-44cf-8abe-1ed9a0a02aee")
    original = trace()
    original["nodes"][0]["trajectory_id"] = original["segments"][0]["trajectory_id"] = execution["trajectory_id"]
    monkeypatch.setattr(service, "_load", AsyncMock(side_effect=[original, dict(original, source=execution)]))
    monkeypatch.setattr(agent, "_ask", AsyncMock(return_value=finding()))
    result = await service.analyze(service.Analysis(sources=[SOURCE, execution]), "u", "t")
    group, = result["groups"]
    assert group["affected"] == 1 and group["items"] == [0, 1]
    assert len(group["evidence"]) == 1 and group["evidence"][0]["items"] == [0, 1]
    assert result["model_calls"] == sum(item["model_calls"] for item in result["items"])


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [0, 1])
async def test_suggestion_requires_inspected_effective_tool(monkeypatch, version):
    record = trace()
    config = dict(agent_id=4, version_no=version, tools=[dict(name="lookup", description="Read only")])
    record["nodes"].append(dict(record["nodes"][0], node_id="root", kind="agent", dispatched=False,
                                _agent_config=config))
    record["nodes"][0]["agent_node_id"] = "root"
    response = finding()
    response["findings"][0].update(configuration="E1", suggestion="Clarify read-only access")
    monkeypatch.setattr(agent, "_ask", AsyncMock(side_effect=[{"inspect": ["E1"]}, response]))
    issue, = (await agent.analyze_trace(record, "u", "t", "", "auto"))["findings"]
    assert ("suggestion" in issue) == (version == 0)
    assert ("effective_configuration" in issue["missing"]) == (version != 0)


def test_passed_case_without_shared_set_uses_actual_score(monkeypatch):
    from management.services.evolution import evaluation_diagnosis as evaluation

    monkeypatch.setattr(evaluation, "get_agent_evaluation", lambda *_: dict(agent_id=3, agent_version_no=0))
    monkeypatch.setattr(evaluation, "get_agent_evaluation_case", lambda cid, _: dict(
        agent_evaluation_id=2, inputs={"query": "q"}, predict={"answer": "a"}, pass_status="pass",
        score={"accuracy": 0.8} if cid == 8 else None))
    body = service.Analysis(sources=[dict(agent_evaluation_id=2, agent_evaluation_case_id=i) for i in (8, 9)])
    items, _, rows = evaluation._prepare(body, "tenant")
    assert items["9"]["status"] == "insufficient_evidence"
    assert len(rows) == 1 and rows[0]["quality_score"] == 0.8 and rows[0]["passed"]


@pytest.mark.asyncio
async def test_invalid_model_reference_still_counts_usage(monkeypatch):
    monkeypatch.setattr(service, "_load", AsyncMock(return_value=trace()))
    monkeypatch.setattr(agent, "_ask", AsyncMock(side_effect=[{"inspect": ["E1"]}, finding("E2"), finding("E3")]))
    report = await service.analyze(service.Analysis(sources=[SOURCE]), "u", "t")
    assert report["model_calls"] == 3 and report["counts"]["failed"] == 1
    assert report["items"][0]["missing"] == ["unknown_evidence"]
    assert not report["groups"]


@pytest.mark.asyncio
async def test_repair_keeps_inspection_and_history_but_discards_invalid_findings(monkeypatch):
    record = trace()
    record["prior_turns"] = [{"question": "7 units 80 each", "answer": "noted"}]
    invalid = finding("E999")
    invalid["findings"].insert(0, finding()["findings"][0])
    ask = AsyncMock(side_effect=[{"inspect": ["E1"]}, invalid, finding()])
    monkeypatch.setattr(agent, "_ask", ask)
    result = await agent.analyze_trace(record, "u", "t", "order", "deep")
    assert result["model_calls"] == 3 and len(result["findings"]) == 1
    assert ask.call_args.args[2]["prior_turns"] == record["prior_turns"]
    assert ask.call_args.args[2]["inspected"] == ask.await_args_list[1].args[2]["inspected"]
    assert "E999" not in str(ask.call_args.args[2])


@pytest.mark.asyncio
async def test_invalid_conclusion_retry_is_bounded_and_retains_statistics(monkeypatch):
    ask = AsyncMock(return_value=dict(status="findings", findings=[]))
    monkeypatch.setattr(agent, "_ask", ask)
    monkeypatch.setattr(service, "_load", AsyncMock(return_value=trace()))
    item, = (await service.analyze(service.Analysis(sources=[SOURCE]), "u", "t"))["items"]
    assert ask.await_count == item["model_calls"] == 2
    assert item["status"] == "failed" and item["missing"] == ["inconsistent_conclusion"]
    assert item["statistics"]["tool_calls"] == 1 and not item["findings"]
