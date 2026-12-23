# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import shutil

import pytest

from management.services.evolution.jiuwen import write_bundle, export_batch, import_edit, propose


def fields():
    return [
        dict(component="prompt", name="agent", field_path="agent_info.prompt", value="abc"),
        dict(
            component="skill_content", binding_id=3, name="sort", field_path="content", value="sort numbers"
        ),
        dict(
            component="skill_description", binding_id=3, name="sort", field_path="description", value="sort"
        ),
        dict(
            component="tool_description", binding_id=7, name="tool", field_path="description", value="search"
        ),
        dict(
            component="tool_parameter_description",
            binding_id=7,
            name="tool",
            field_path="inputs.q.description",
            value="keyword",
        ),
        dict(
            component="tool_config",
            binding_id=7,
            name="tool",
            field_path="params.top_k",
            value=5,
            type="integer",
            min=1,
            max=10,
        ),
    ]


def test_roundtrip_six_and_reject_extra_edits(tmp_path):
    from openjiuwen.harness.resources.extension_loader import _load_plugin_manifest_json

    files = write_bundle(tmp_path, fields(), [])
    primary = tmp_path / "agent"
    spec = _load_plugin_manifest_json(primary / "manifest.json")
    assert len(spec.skills) == 1 and len(spec.prompt_sections) == 5
    assert import_edit(files, primary, primary) is None
    new = tmp_path / "new"
    shutil.copytree(primary, new)
    tool = next(name for name, x in files.items() if x["component"] == "tool_description")
    (new / tool).write_text("search by number", encoding="utf8")
    target, value = import_edit(files, primary, new)
    assert target["binding_id"] == 7 and value == "search by number"
    (new / "side.py").write_text("extra", encoding="utf8")
    with pytest.raises(ValueError):
        import_edit(files, primary, new)


@pytest.mark.parametrize("objective", [None, "按类别分别计价，例外条件仅对指定类别生效。"])
def test_real_reader_no_label_or_hidden_code(tmp_path, objective):
    from openjiuwen.rsi.harness_rsi.evaluation_result_analyzer.case_reader import CaseReader
    from openjiuwen.rsi.harness_rsi.member_optimizer.loader import load_eval_ref, resolve_candidate_roles

    snapshot = dict(
        objective=objective,
        cases=[dict(evaluation_set_case_id=2, inputs={"query": "task"}, label={"answer": "hidden"})],
        evaluators=[dict(evaluator_type="code", code="hidden")],
        targets=fields(),
    )
    rows = [
        dict(
            status="VALID",
            case_id=2,
            passed=False,
            quality_score=0.2,
            answer="response",
            reason="wrong unit",
            receipt={"tools": []},
        )
    ]
    public = export_batch(tmp_path, snapshot, rows, [])
    assert public[0]["case_id"] == "2"
    inputs = CaseReader.read_case_inputs(str(tmp_path / "cases"))
    assert inputs[0].response == "response" and inputs[0].input == "task" and inputs[0].score == 0.2
    reason = inputs[0].evaluation_reason
    if objective:
        assert objective in reason and "wrong unit" in reason
        assert "Simplified Chinese" in reason
    else:
        assert reason == "wrong unit"
    assert rows[0]["reason"] == "wrong unit"
    ref = load_eval_ref(tmp_path / "eval_ref.yaml")
    assert resolve_candidate_roles(str(tmp_path / "harness_refs.yaml"), ref)[0].role == "agent"
    assert not any("hidden" in p.read_text("utf8") for p in tmp_path.rglob("*") if p.is_file())


@pytest.mark.asyncio
async def test_perfect_does_not_call_analyzer():
    result = await propose(
        {},
        {"status": "VALID", "cases": [dict(case_id=1, status="VALID", passed=True, quality_score=1)]},
        [],
        "tenant",
        lambda _: False,
        user="u",
    )
    assert result["reason"] == "no_issue"


@pytest.mark.asyncio
async def test_authority_and_actual_skill_read_are_checked_before_planning(monkeypatch):
    from types import SimpleNamespace
    from management.services.evolution import jiuwen
    from unittest.mock import AsyncMock

    monkeypatch.setattr(jiuwen, "model_config", lambda *_: "model")
    target = dict(fields()[1], skill_id=3)
    prompt = fields()[0]
    snapshot = dict(focus_case_ids=[], batch_size=3, targets=[prompt, target], model_ref={})
    skill = dict(binding_id=3, skill_id=3, skill_read=False, description_digest="visible")
    parent = dict(
        status="VALID",
        cases=[
            dict(case_id=1, status="VALID", passed=False, quality_score=0.2, receipt=dict(skills=[skill])),
            dict(case_id=2, status="VALID", passed=False, quality_score=0.95, receipt={}),
        ],
    )

    def pair(i, case_id, action):
        issue = SimpleNamespace(
            issue_id=str(i), evidence=[{"case_id": str(case_id)}], summary="control", recommendation=action
        )
        return issue, dict(
            target_case_ids=[str(case_id)],
            required_behavior=action,
            decision_contract=dict(required_action=action, acceptance_observable="Checked"),
            lever_policy={"recommended_lever": "control"},
        )

    options = [
        pair(1, 1, "Must enforce access control on the server"),
        pair(2, 2, "Check duplicates"),
        pair(3, 1, "Check duplicates"),
    ]

    async def diagnosis(*args):
        return None, None, [{"issue_id": i.issue_id} for i, _ in options], None, options

    monkeypatch.setattr(jiuwen, "diagnose", diagnosis)
    generator = AsyncMock(return_value=(prompt, "deduplicate", "why", "member_optimizer"))
    monkeypatch.setattr(jiuwen, "optimize", generator)
    seen = []
    result = await propose(snapshot, parent, [], "t", lambda ids: seen.extend(ids) or True, user="u")
    assert result["issue_id"] == "3" and seen == [1]
    assert generator.await_args.args[6]["targets"] == [prompt]
    assert len(result["analysis"]) == 3 and result["diagnosis_category"] == "control"
    snapshot["targets"] = [target]
    result = await propose(snapshot, parent, [], "t", lambda ids: True, user="u")
    assert result["reason"] == "no_supported_issue"
    assert result["gaps"][0]["reason"] == "runtime_enforcement_required"
    generator.assert_awaited_once()
    skill["skill_read"] = True
    generator.return_value = (target, "deduplicate", "why", "member_optimizer")
    result = await propose(snapshot, parent, [], "t", lambda ids: True, user="u")
    assert result["target"] == target
    assert generator.await_args.args[6]["targets"] == [target]


def test_registered_metadata_is_generated_as_a_typed_value():
    from management.services.evolution.jiuwen import field_context

    prompt, guide, summary, tool, param, preset = fields()
    snapshot = {"objective": "Help users find sorting", "diagnosis_fields": [guide, summary]}
    evidence = field_context(summary, snapshot, [])
    assert evidence["objective"] == snapshot["objective"]
    assert evidence["skill_guide"] == guide["value"]
    assert "skill_guide" not in field_context(tool, snapshot, [])
    assert "skill_guide" not in field_context(dict(summary, binding_id=98), snapshot, [])
    assert field_context(summary, snapshot, [dict(guide, after="revised")])["skill_guide"] == "revised"


def test_body_only_bundle_preserves_read_only_summary_without_granting_a_summary_edit(tmp_path):
    _, guide, summary, *_ = fields()
    summary = dict(summary, value="sort evidence")
    context = [dict(summary, binding_id=18, value="other binding"), summary]
    files = write_bundle(tmp_path, [guide], [], context=context)
    assert list(files) == ["skills/sort/SKILL.md"]
    src, dst = tmp_path / "agent", tmp_path / "candidate"
    shutil.copytree(src, dst)
    path = dst / "skills/sort/SKILL.md"
    text = path.read_text(encoding="utf8")
    assert "description: sort evidence" in text and "other binding" not in text
    path.write_text(text + " in ascending order", encoding="utf8")
    assert import_edit(files, src, dst) == (guide, "sort numbers in ascending order")
    path.write_text(text.replace("description: sort evidence", "description: changed") + " now", encoding="utf8")
    with pytest.raises(ValueError, match="skill_header_changed"):
        import_edit(files, src, dst)


def test_native_skill_editor_only_writes_the_body():
    from management.services.evolution.jiuwen import restore_skill_body
    from management.services.evolution.decisions import validate_value

    header = "---\nname: sorting\ndescription: sort evidence\n---\n"
    original = header + "Use sort."
    assert restore_skill_body(original, "Use numeric order.") == header + "Use numeric order."
    assert restore_skill_body(original, header + "New") == header + "New"
    with pytest.raises(ValueError, match="skill_header_changed"):
        restore_skill_body(original, original.replace("sorting", "other"))
    with pytest.raises(ValueError, match="skill_header_changed"):
        validate_value(fields()[1], header + "Injected")


def test_native_skill_identity_normalization_is_local_and_unambiguous(tmp_path):
    from openjiuwen.rsi.harness_rsi.member_optimizer.action_executor import _normalize_skill_frontmatter_name

    guide = dict(fields()[1], name="Receipt-Recon-v29")
    second = dict(guide, binding_id=8, name="receipt_recon_v29")
    files = write_bundle(tmp_path, [guide, second], [])
    assert len(files) == 2
    src, dst = tmp_path / "agent", tmp_path / "updated"
    shutil.copytree(src, dst)
    key = next(k for k, v in files.items() if v["binding_id"] == 3)
    assert key == "skills/receipt_recon_v29/SKILL.md"
    path = dst / key
    text = path.read_text(encoding="utf8") + " by ID"
    text = _normalize_skill_frontmatter_name(text, skill_name=path.parent.name, fallback_description="")
    path.write_text(text, encoding="utf8")
    field, value = import_edit(files, src, dst)
    assert field["name"] == "Receipt-Recon-v29" and value == "sort numbers by ID"
    path.write_text(text.replace("description: Receipt-Recon-v29", "description: bad"), encoding="utf8")
    with pytest.raises(ValueError, match="skill_header_changed"):
        import_edit(files, src, dst)


def test_native_editor_receives_same_objective_without_scope_expansion():
    from management.services.evolution.jiuwen import editor_request

    objective = "冷链逐仓计价。"
    prompt = editor_request("plan", "prompt", objective)
    assert prompt.startswith("plan") and objective in prompt and "reusable" in prompt
    assert "test answers" in prompt and "does not authorize" in prompt
    assert "existing guidance" in prompt and "unaffected" in prompt
    assert "without YAML" not in prompt
    assert "without YAML" in editor_request("plan", "skill", None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "constraints", [{"section_name": "SearchAssistant", "priority": 30}, {"priority": 10}, {}]
)
async def test_prompt_edit_preserves_registered_section(tmp_path, monkeypatch, constraints):
    from types import SimpleNamespace

    from management.services.evolution.jiuwen import single_field_executor
    from openjiuwen.rsi.harness_rsi.member_optimizer import action_executor as native
    from openjiuwen.rsi.harness_rsi.member_optimizer.plugin_manifest import (
        prepare_plugin_registries,
        synchronize_plugin_manifest,
    )
    from openjiuwen.rsi.harness_rsi.member_optimizer.schema import (
        MemberOptimizationAction,
    )

    prompt = fields()[0]
    files = write_bundle(tmp_path, [prompt], [])
    source, work = tmp_path / "agent", tmp_path / "edited"
    shutil.copytree(source, work)
    prepare_plugin_registries(work)
    path, registry = "prompt_sections/files/duty.md", "prompt_sections/sections.yaml"
    before = (work / registry).read_bytes()
    action = MemberOptimizationAction(
        action_id="a1",
        role="agent",
        action_group="prompt",
        operation="modify",
        action_type="duty",
        target_path=path,
        constraints=constraints,
        declared_write_paths=[path, registry],
    )

    async def invoke(**kwargs):
        (work / path).write_text("Stop after an explicit denial.", encoding="utf8")
        return '{"status":"succeeded"}'

    agent = SimpleNamespace(card=None, invoke=invoke)
    monkeypatch.setattr(native, "create_action_execution_agent", lambda **kwargs: agent)
    editor = single_field_executor("fixture")._get_executor_agent("fixture")
    result = await editor.execute_action(work, action, "Edit the instructions.", [], [])
    assert result["status"] == "succeeded"
    assert (work / registry).read_bytes() == before
    assert result["changed_files"] == [path]
    synchronize_plugin_manifest(work)
    assert import_edit(files, source, work) == (prompt, "Stop after an explicit denial.")


@pytest.mark.asyncio
async def test_empty_diagnosis_does_not_hide_a_failed_case(monkeypatch):
    from unittest.mock import AsyncMock
    from management.services.evolution import jiuwen

    monkeypatch.setattr(jiuwen, "model_config", lambda *args: "config")
    monkeypatch.setattr(jiuwen, "diagnose", AsyncMock(return_value=(None, None, [], None, [])))
    snapshot = dict(focus_case_ids=[], batch_size=2, model_ref={})
    parent = dict(status="VALID", cases=[
        dict(case_id=45, status="VALID", passed=False, quality_score=0.0),
        dict(case_id=46, status="VALID", passed=True, quality_score=1.0),
    ])
    result = await propose(snapshot, parent, [], "tenant", lambda _: pytest.fail("no issue"), user="u")
    assert result["reason"] == "no_supported_issue"
    assert not result["analysis"]


@pytest.mark.asyncio
@pytest.mark.parametrize("index", range(6))
async def test_trace_single_field_without_scores(monkeypatch, index):
    from types import SimpleNamespace
    from management.services.evolution import jiuwen
    from openjiuwen.rsi.harness_rsi.member_optimizer import action_executor as native

    field = fields()[index]
    value = 6 if index == 5 else "Reconcile before reporting."
    if index == 5:
        field.update(type="integer", min=1, max=10)

    def create(workspace, declared_write_paths, **kwargs):
        async def invoke(**params):
            target = workspace / declared_write_paths[0]
            target.write_text(value, encoding="utf8")
            return '{"status":"succeeded"}'
        return SimpleNamespace(card=None, invoke=invoke)

    async def edit(**kwargs):
        import json
        return json.dumps({"value": value} if index in (2, 3, 4) else value)

    monkeypatch.setattr(native, "create_action_execution_agent", create)
    monkeypatch.setattr(jiuwen, "model_config", lambda *args: "config")
    monkeypatch.setattr("management.services.model.runtime_api.invoke_chat_prompt", edit)
    snapshot = dict(targets=[field], diagnosis_fields=fields(), model_ref={"model_id": 3},
                    issues=[dict(cause="order", expected="reconcile", verification="compare")], evidence=[])
    result = await jiuwen.trace_proposal(snapshot, "user", "tenant")
    assert result["target"] == field and result["value"] == value and result["operation"] == "trace_first"


@pytest.mark.asyncio
@pytest.mark.parametrize("response", ['"plain"', '{"field":{"value":"a"}}', '{"value":1}', '{"value":" "}',
                                      '{"value":"a","other":1}', '{"value":null}'])
async def test_description_requires_single_value(monkeypatch, response):
    from types import SimpleNamespace
    from management.services.evolution.jiuwen import generate_field

    async def edit(**kwargs):
        return response

    monkeypatch.setattr("management.services.model.runtime_api.invoke_chat_prompt", edit)
    for field in fields()[2:5]:
        with pytest.raises(ValueError, match="invalid_replacement"):
            await generate_field(field, [], {"model_ref": {"model_id": 3}},
                                 SimpleNamespace(description="clarify", rationale="reason"), "expected", "u", "t")


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,raw", [("integer", "4"), ("number", "0.6")])
async def test_preset_requires_bare_number(monkeypatch, kind, raw):
    from types import SimpleNamespace
    from management.services.evolution.jiuwen import generate_field

    field = fields()[5]
    if kind == "number":
        field.update(field_path="params.threshold", type=kind, min=0.0, max=1.0, value=0.2)
    action = SimpleNamespace(description="adjust retrieval", rationale="coverage")
    response = raw

    async def edit(**kwargs):
        assert "bare JSON number" in kwargs["system_prompt"]
        assert ("without a decimal point" in kwargs["system_prompt"]) == (kind == "integer")
        return response

    monkeypatch.setattr("management.services.model.runtime_api.invoke_chat_prompt", edit)
    args = (field, [], {"model_ref": {"model_id": 3}}, action, "expected", "u", "t")
    _, value, _ = await generate_field(*args)
    assert str(value) == raw
    invalid = ["11", "0.7"] if kind == "integer" else ["1.1", "1"]
    for response in [f'{{"value":{raw}}}', f'"{raw}"', "true", *invalid]:
        with pytest.raises(ValueError, match="invalid_replacement"):
            await generate_field(*args)


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["jiuwen_rsi", "nexent_trace"])
@pytest.mark.parametrize("index", range(7))
async def test_dispatch_by_actual_planned_action(monkeypatch, tmp_path, index, source):
    from types import SimpleNamespace as Row
    from unittest.mock import AsyncMock, Mock
    from management.services.evolution import jiuwen

    options = fields() + [dict(component="skill_script", name="sort", binding_id=3, skill_id=9,
                               field_path="scripts/main.py", value="print(1)")]
    options[1]["skill_id"] = 9
    selected = options[index]
    snapshot = dict(diagnosis_fields=options, model_ref={"model_id": 3}, evidence=[],
                    issues=[dict(cause="order", expected="sort", verification="check")])
    monkeypatch.setattr(jiuwen, "model_config", lambda *a: "ref")
    for n, scope in enumerate([options, options[::-1], [selected]]):
        root = tmp_path / str(n)
        files = write_bundle(root / "index", scope, [], context=options)
        path = next(k for k, v in files.items() if v is selected)
        action = Row(role="agent", action_group=jiuwen.group(selected), operation="modify",
                     target_path=path.removesuffix("/SKILL.md"), description="sort", rationale="why")
        planner = AsyncMock(return_value=[action])
        monkeypatch.setattr(jiuwen, "plan_field", planner)
        choose = AsyncMock(return_value=str(scope.index(selected)))
        monkeypatch.setattr("management.services.model.runtime_api.invoke_chat_prompt", choose)
        call = Mock()
        field = AsyncMock(return_value=(selected, "new", "why"))
        async def script_edit(*args):
            args[-1]()
            return selected, "print(2)", "why"
        script = AsyncMock(side_effect=script_edit)
        editor = AsyncMock(return_value={"status": "succeeded"})
        monkeypatch.setattr(jiuwen, "generate_field", field)
        monkeypatch.setattr(jiuwen, "edit_script", script)
        monkeypatch.setattr(jiuwen, "single_field_executor", lambda *a, **kw: Row(execute_action=editor))
        monkeypatch.setattr(jiuwen, "import_edit", lambda *a: (selected, "new"))
        snap = dict(snapshot, targets=scope)
        if source == "jiuwen_rsi":
            hyp = dict(required_behavior="sort", lever_policy={"recommended_lever": "control"})
            await jiuwen.optimize(root, None, None, None, None, hyp, snap, [], "ref", "u", "t", record=call)
            policy = planner.await_args.args[-1]["improver_policy"]["generation_directives"]
            for item in policy["editable_fields"]:
                if item["component"].startswith("tool_"):
                    assert item["declared_write_paths"] == [item["path"], "prompt_sections/sections.yaml"]
                    assert item["path"] == f"prompt_sections/files/{item['section_name']}.md"
        else:
            await jiuwen.trace_proposal(snap, "u", "t", record=call)
        assert planner.await_count == (source == "jiuwen_rsi")
        assert choose.await_count == (source == "nexent_trace" and len(scope) > 1)
        assert (editor.await_count, script.await_count, field.await_count) == (index < 2, index == 6, 2 <= index <= 5)
        assert call.call_args.kwargs["generator"] == ("nexent_field" if 2 <= index <= 5 else "jiuwen_editor")
        assert call.call_args.kwargs["component"] == selected["component"]


def test_planner_refuses_unregistered_or_ambiguous_targets():
    from types import SimpleNamespace as Row
    from management.services.evolution.jiuwen import resolve_action

    guide = dict(fields()[1], skill_id=2)
    script = dict(guide, component="skill_script", field_path="scripts/main.py")
    files = {"skills/sort/SKILL.md": guide, "skills/sort/scripts/main.py": script}
    action = Row(role="agent", operation="modify", action_group="skill", target_path="skills/sort")
    assert resolve_action([], files, [guide, script]) is None
    assert resolve_action([action], files, [guide, script]) == guide
    for actions, scope in (([action] * 2, [guide]), ([action], [guide, guide]),
                           ([action], [dict(guide, skill_id=3)]), ([action], [script])):
        with pytest.raises(ValueError, match="invalid_plan"):
            resolve_action(actions, files, scope)
    for bad in (dict(role="other"), dict(operation="create"), dict(action_group="prompt"),
                dict(target_path="skills/sort/scripts"), dict(target_path="../scripts/main.py")):
        with pytest.raises(ValueError, match="invalid_plan"):
            resolve_action([Row(**{**vars(action), **bad})], files, [guide, script])


@pytest.mark.asyncio
@pytest.mark.parametrize("extra", [False, True])
async def test_native_script_action_uses_parent_and_only_imports_authorized_file(monkeypatch, tmp_path, extra):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from openjiuwen.rsi.harness_rsi.member_optimizer import action_executor as native
    from management.services.evolution.jiuwen import edit_script

    guide = dict(fields()[1], skill_id=2)
    script = dict(guide, component="skill_script", field_path="scripts/main.py", value="print(1)")
    called = []

    def factory(workspace, declared_write_paths, extra_rails, **kwargs):
        assert declared_write_paths == ["skills/sort/scripts/main.py"]
        path = workspace / declared_write_paths[0]

        async def invoke(inputs, **kwargs):
            assert inputs["_host_max_iterations"] <= 12
            assert path.read_text() == "print(2)"
            body = path.parents[1] / "SKILL.md"
            assert "parent body" in body.read_text()
            path.write_text("print(3)")
            if extra:
                body.write_text("unauthorized")
            ctx = SimpleNamespace(inputs=SimpleNamespace(tools=["read"]), extra={},
                                  context=SimpleNamespace(add_messages=AsyncMock()))
            await extra_rails[0].before_model_call(ctx)
            assert not ctx.inputs.tools and ctx.extra["_finalizing_max_iterations"]
            return '{"status":"succeeded","errors":[]}'

        return SimpleNamespace(card=None, invoke=invoke)

    monkeypatch.setattr(native, "create_action_execution_agent", factory)
    edit = edit_script(tmp_path, script, [dict(script, after="print(2)"), dict(guide, after="parent body")],
                       {"diagnosis_fields": [guide, script]}, "config", "edit", "behavior", lambda: called.append(1))
    if extra:
        with pytest.raises(ValueError, match="multiple_fields_changed"):
            await edit
    else:
        assert await edit == (script, "print(3)", "edit")
    assert called == [1] and script["value"] == "print(1)"


@pytest.mark.asyncio
@pytest.mark.parametrize("idx,original,wrong,correct,expected", [
    (3, "Find records for “春杏” using query", "查找记录", "Find active records", "English"),
    (4, "用 project_id 查询，返回 ID", "Use original name", "使用中文项目原名", "Simplified Chinese"),
])
async def test_field_language_is_locked_before_evaluation(monkeypatch, idx, original, wrong, correct, expected):
    import json
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from management.services.evolution.jiuwen import generate_field

    generate = AsyncMock(side_effect=[json.dumps({"value": v}) for v in (wrong, correct, wrong, wrong)])
    monkeypatch.setattr("management.services.model.runtime_api.invoke_chat_prompt", generate)
    args = (dict(fields()[idx], value=original), [], {"model_ref": {"model_id": 3}},
            SimpleNamespace(description=wrong, rationale="reason"), wrong, "user", "tenant")
    assert (await generate_field(*args))[1] == correct
    assert expected in generate.await_args_list[0].kwargs["system_prompt"]
    with pytest.raises(ValueError, match="invalid_replacement"):
        await generate_field(*args)
    assert generate.await_count == 4
