# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Publication reads the approved cumulative changes and never edits the shared asset."""

from contextlib import nullcontext
from types import SimpleNamespace as Row
from unittest.mock import AsyncMock, Mock

import pytest

from contracts.errors.exceptions import AppException
from management.db.agent.version import draft_matches
from management.services.evolution import publication as release


@pytest.mark.parametrize("kind", ["skill", "tool"])
def test_resource_listing_keeps_catalog_identity_separate_from_binding(monkeypatch, kind):
    from management.services.agent import resource_versions as resources

    model, _, pin = resources.KINDS[kind]
    binding = model(**{kind + "_id": 37, kind + "_instance_id": 16, pin: 20})
    session = Mock()
    session.scalars.side_effect = [Mock(all=Mock(return_value=[])), []]
    monkeypatch.setattr(resources, "definition", lambda *_: {"name": "same-name"})
    monkeypatch.setattr(resources, "has_any_role", lambda *_: False)
    monkeypatch.setattr(resources, "can_view_skill", lambda **_: True)
    monkeypatch.setattr(resources, "_can_manage_skill_access", lambda *_: False)
    monkeypatch.setattr(resources, "_can_edit_skill", lambda *_: False)
    row = resources._review(session, 49, "tenant", "user", kind, binding, None, None, None, set())
    assert (row["kind"], row["resource_id"], row["binding_id"], row["draft_id"]) == (kind, 37, 16, 20)
    session.add.assert_not_called()


def test_draft_matches_the_entire_current_version_ignoring_only_audit_and_order():
    draft = (dict(prompt="one", current_version_no=8, version_no=0),
             [dict(tool_instance_id=7, description_override=None), dict(tool_instance_id=9)],
             [dict(relation_id=4, selected_agent_version_no=1)], [dict(skill_instance_id=4, skill_id=42)])
    snapshot = (dict(prompt="one", version_no=8, update_time="new"),
                list(reversed(draft[1])), draft[2], draft[3])
    assert draft_matches(draft, snapshot)
    assert not draft_matches(draft, (dict(prompt="other"), *snapshot[1:]))
    assert not draft_matches(draft, (*snapshot[:3], [dict(skill_instance_id=4, skill_id=43)]))
    assert not draft_matches(draft, (snapshot[0], [dict(tool_instance_id=7, description_override="edit"),
                                                   dict(tool_instance_id=9)], *snapshot[2:]))
    assert not draft_matches(draft, (*snapshot[:2], [], snapshot[3]))


def test_tool_fields_only_change_the_exact_binding_and_preset():
    row = Row(tool_id=5, tool_instance_id=2, enabled=True, params={"top_k": 2, "scope": "self"},
              description_override=None, parameter_description_overrides={"original": "ok"})
    tool = dict(name="query", tool_id=5, description="query", inputs=None)
    changes = [dict(binding_id=2, tool_id=5, component="tool_description", before="query",
                    after="currency", field_path="description"),
               dict(binding_id=2, tool_id=5, component="tool_config", before=2, after=6, field_path="params.top_k")]
    release.apply_tool(row, tool, changes)
    assert row.params == {"scope": "self", "top_k": 6}
    assert row.description_override == "currency"
    assert row.parameter_description_overrides == {"original": "ok"}
    assert tool["description"] == "query"
    for patch in ({"tool_id": 9}, {"binding_id": 5}, {"before": "changed"}):
        with pytest.raises(AppException):
            release.apply_tool(row, tool, [{**changes[0], "before": "currency", **patch}])


def test_workbench_mount_keeps_other_config_and_checks_source():
    base = {"mode": "generic_chat", "skill_mounts": [
        {"skill_id": 2, "config_values": {"unit": "fen"}}, {"skill_id": 9, "config_values": {}}]}
    updated = release.replace_mount(base, 2, 7)
    assert updated["skill_mounts"][0] == {"skill_id": 7, "config_values": {"unit": "fen"}}
    assert updated["skill_mounts"][1] == base["skill_mounts"][1]
    assert base["skill_mounts"][0]["skill_id"] == 2
    assert release.replace_mount(base, None, 5)["skill_mounts"][-1]["skill_id"] == 5
    with pytest.raises(AppException):
        release.replace_mount(base, 22, 7)


def test_only_the_approved_candidate_own_completed_full_report_is_eligible(monkeypatch):
    task = Row(task_id=51, selected_candidate_id=9)
    candidate = Row(candidate_id=5, attempt_id=41, validation={"full": {"report_evaluation_id": 80}})
    identity = dict(task_id=51, candidate_id=5, attempt_id=41, phase="FULL_EVAL")
    report = dict(status="COMPLETED", evaluator_config=dict(evolution=identity))
    read = Mock(return_value=report)
    monkeypatch.setattr(release, "get_agent_evaluation", read)
    assert release.checked_report(task, candidate, "t") == 80
    read.assert_called_once_with(80, "t")
    for key, value in (("phase","TARGET_EVAL"), ("candidate_id",9), ("attempt_id",33), ("task_id",83)):
        report["evaluator_config"]["evolution"] = {**identity, key:value}
        with pytest.raises(AppException):
            release.checked_report(task, candidate, "t")
    read.side_effect = AppException(release.ErrorCode.COMMON_RESOURCE_NOT_FOUND)
    with pytest.raises(AppException) as err:
        release.checked_report(task, candidate, "t")
    assert err.value.error_code == release.ErrorCode.AGENT_EVOLUTION_CONFLICT
    assert err.value.details["reason"] == "validation_changed"


def test_derives_one_new_skill_from_two_fields_preserving_scripts_and_binding(monkeypatch):
    source = dict(name="refund", tool_ids=[2], config_schemas={"a":{}}, created_by="u", skill_id=5)
    monkeypatch.setattr(release, "get_skill_by_id", lambda *_: source)
    monkeypatch.setattr(release, "_can_edit_skill", lambda *_: True)
    files = {"SKILL.md": b"---\nname: refund\ndescription: before\n---\nold", "scripts/test.py": b"test"}
    monkeypatch.setattr(release, "capture_skill_files", lambda *_: files)
    changes = [dict(component="skill_content", field_path="content", before="old", after="deduplicate",
                    name="refund", skill_id=5, binding_id=7),
               dict(component="skill_description", field_path="description", before="before", after="after",
                    name="refund", skill_id=5, binding_id=7)]
    data, extras = release.skill_copy(changes, 51, "u", "t")
    assert data["name"] != source["name"]
    assert (data["description"], data["content"]) == ("after","deduplicate")
    assert data["config_schemas"] == source["config_schemas"] and data["tool_ids"] == [2]
    assert extras == {"scripts/test.py": b"test"}
    assert files["SKILL.md"].endswith(b"old")
    from hashlib import sha256
    from management.services.evolution.preflight import digest

    files["notes.txt"] = b"keep"
    script = dict(component="skill_script", field_path="scripts/test.py", name="refund",
                  binding_id=7, skill_id=5, before="test", after="print(20)",
                  asset_digest=digest({k: sha256(v).hexdigest() for k, v in files.items()}))
    revised, bundle = release.skill_copy(changes + [script], 51, "u", "t")
    assert revised == data and bundle == {"scripts/test.py": b"print(20)", "notes.txt": b"keep"}
    assert files["scripts/test.py"] == b"test"
    files["notes.txt"] = b"drift"
    with pytest.raises(AppException):
        release.skill_copy(changes + [script], 51, "u", "t")
    changes[0]["before"] = "another revision"
    with pytest.raises(AppException):
        release.skill_copy(changes, 51, "u", "t")



def test_version_lookup_returns_only_permitted_fields_and_actual_published_candidate(monkeypatch):
    detail = {"tools": [dict(tool_id=3, tool_instance_id=7, params={"top_k": 4, "other": "hidden"},
                              description_override="override")],
              "skills": [dict(skill_id=12)]}
    monkeypatch.setattr(release, "get_skill_by_id", lambda *_: dict(name="refund-e11-9", description="summary",
                                                                  content="private"))
    monkeypatch.setattr(release, "_can_edit_skill", lambda *_: False)
    monkeypatch.setattr(release, "bound_tools", lambda _: {3: dict(tool_id=3, description="base", name="query")})
    source = Row(task_id=51, candidate_id=11, selected_candidate_id=14)
    lookup = Mock(return_value=source)
    monkeypatch.setattr(release, "published_source", lookup)
    monkeypatch.setattr(release, "authorized", lambda *_: True)
    release.enrich_version(detail, 3, 8, "u", "t")
    lookup.assert_called_once_with("t", 3, 8)
    assert detail["evolution_source"] == dict(task_id=51, candidate_id=11)
    assert detail["skills"] == [dict(skill_id=12, name="refund-e11-9", description="summary")]
    assert detail["tools"][0]["visible_params"] == {"top_k": 4}
    assert detail["tools"][0]["description"] == "override"
    monkeypatch.setattr(release, "authorized", Mock(side_effect=AppException(release.ErrorCode.COMMON_RESOURCE_NOT_FOUND)))
    hidden = {}
    release.enrich_version(hidden, 3, 8, "other", "t")
    assert "evolution_source" not in hidden


def test_approval_requires_current_version_and_edit_rights(monkeypatch):
    target = dict(kind="agent_version", agent_id=3, base_version=7)
    edit = Mock()
    monkeypatch.setattr(release, "require_edit", edit)
    monkeypatch.setattr(release, "search_version_by_version_no", lambda *_: {"status": "RELEASED"})
    monkeypatch.setattr(release, "query_current_version_no", lambda *_: 7)
    release.check_destination(Row(), target, "u", "t")
    edit.assert_called_once_with(3,"t","u")
    with pytest.raises(AppException) as exc:
        release.check_destination(Row(), {**target, "base_version": 6}, "u", "t")
    assert exc.value.details == {"reason": "agent_version_changed"}
    edit.side_effect = AppException(release.ErrorCode.COMMON_FORBIDDEN)
    with pytest.raises(AppException) as exc:
        release.check_destination(Row(), target, "u", "t")
    assert exc.value.error_code == release.ErrorCode.COMMON_FORBIDDEN


@pytest.mark.asyncio
async def test_partial_release_retains_skill_and_does_not_publish_or_rebind(monkeypatch):
    session = Mock()
    session.begin_nested.return_value = nullcontext()
    monkeypatch.setattr(release, "checked_report", lambda *_: 91)
    monkeypatch.setattr(release, "_check_environment", AsyncMock())
    monkeypatch.setattr(release, "require_unmodified_draft", lambda *_: Row(agent_id=3))
    monkeypatch.setattr(release, "draft_bindings", lambda *_: [])
    create = Mock(return_value=12)
    monkeypatch.setattr(release, "_create_skill", create)
    bind = Mock(side_effect=AppException(release.ErrorCode.AGENT_EVOLUTION_CONFLICT, details={"reason":"binding_changed"}))
    monkeypatch.setattr(release, "_bind_agent", bind)
    c = Row(candidate_id=11, approved_target=dict(kind="agent_version",agent_id=3,base_version=7), release_note="note")
    edit = dict(component="new_skill", after=dict(name="refund",description="summary",content="deduplicate"))
    result = await release.publish(session, Row(), c, [edit], "u", "t")
    assert result["skill_id"] == 12 and result["reason"] == "binding_changed"
    assert "agent_version_no" not in result and "published_at" not in result
    create.assert_called_once()
    assert create.call_args.args[0]["ingroup_permission"] == "PRIVATE"
    bind.assert_called_once()


@pytest.mark.asyncio
async def test_stale_validation_environment_stops_before_any_child_assets(monkeypatch):
    from management.services.evolution import execution

    monkeypatch.setattr(release.material, "read", lambda *_: {"cases": []})
    current = dict(asset_digest="changed", core="x", runtime_build="a")
    monkeypatch.setattr(execution, "freeze_execution", AsyncMock(return_value=current))
    task = Row(kind="offline", agent_id=3, base_version=7, snapshot={**current, "dataset_ref":"set", "asset_digest":"old"})
    with pytest.raises(AppException) as exc:
        await release._check_environment(task, Row(approved_target={}), "u", "t")
    assert exc.value.details == {"reason":"environment_changed"}


def test_version_rule_rejection_is_an_invalid_publication(monkeypatch):
    from management.services.agent import versions
    from nexent.core.agent_names import validate_agent_name

    draft = Row(agent_id=10, name="legacy-name")
    monkeypatch.setattr(versions, "publish_version_impl", lambda **_: validate_agent_name(draft.name))
    with pytest.raises(AppException) as exc:
        release._bind_agent(Mock(), draft, [], {}, {}, "", "u", "t")
    assert exc.value.error_code == release.ErrorCode.AGENT_EVOLUTION_INVALID
    assert exc.value.details["reason"] == "invalid_agent_version"


def test_tool_edits_do_not_replace_pending_skill_package(monkeypatch):
    from management.services.agent import versions

    tool = Row(tool_instance_id=7, tool_id=6, description_override="Old",
               parameter_description_overrides={}, params={"top_k": 3, "token": "private"})
    monkeypatch.setattr(release, "draft_bindings", lambda *_: [tool])
    monkeypatch.setattr(release, "bound_tools", lambda *_: {6: dict(tool_id=6, name="search")})
    writer = Mock(return_value={"version_no": 4, "resource_versions": [dict(version_id=9)]})
    monkeypatch.setattr(versions, "publish_version_impl", writer)
    package = {"files": {"SKILL.md": b"new"}, "validated": []}
    change = dict(component="tool_description", tool_id=6, binding_id=7, field_path="description",
                  before="Old", after="Search the archive")
    result = release._bind_agent(Mock(), Row(agent_id=2), [change], {}, {}, "", "user", "tenant",
                                 11, {("skill", 8): package})
    assert result == {"agent_version_no": 4, "resource_versions": [dict(version_id=9)]}
    assert writer.call_args.kwargs["resource_edits"] == {("skill", 8): package, ("tool", 7): True}
    assert tool.description_override == "Search the archive"
    assert tool.params == {"top_k": 3, "token": "private"}


def test_only_unedited_verification_defaults_match_a_legacy_draft():
    from management.db.agent.version import draft_matches
    from nexent.core.agents.contracts.config import AgentVerificationConfig

    def state(config):
        return ({"verification_config": config}, [], [], [])

    defaults = AgentVerificationConfig().model_dump(mode="json")
    assert draft_matches(state(None), state(defaults))
    assert draft_matches(state(defaults), state(None))
    defaults["guardrail_config"] = {"enabled": False, "rules": [], "default_action": "pass"}
    assert draft_matches(state(defaults), state(None))
    for change in ({"enabled": True}, {"pass_score": 0.6}, {"unknown": True},
                   {"guardrail_config": {"enabled": False, "rules": [{"name": "custom"}]}}):
        assert not draft_matches(state(dict(defaults, **change)), state(None))


def test_parameter_evolution_changes_agent_snapshot_only(monkeypatch):
    from management.services.agent import versions

    tool = Row(tool_instance_id=7, tool_id=6, description_override="Search",
               parameter_description_overrides={}, params={"top_k": 3, "threshold": 0.6})
    monkeypatch.setattr(release, "draft_bindings", lambda *_: [tool])
    monkeypatch.setattr(release, "bound_tools", lambda *_: {6: dict(tool_id=6, name="search")})
    writer = Mock(return_value={"version_no": 4, "resource_versions": []})
    monkeypatch.setattr(versions, "publish_version_impl", writer)
    changes = [dict(component="tool_config", tool_id=6, binding_id=7, field_path="params." + key,
                    before=tool.params[key], after=value) for key, value in (("top_k", 8), ("threshold", 0.5))]
    release._bind_agent(Mock(), Row(agent_id=2), changes, {}, {}, "", "user", "tenant", 11, {})
    assert tool.params == {"top_k": 8, "threshold": 0.5}
    assert not writer.call_args.kwargs["resource_edits"]


@pytest.mark.parametrize("tenant,owner,in_group,allowed", [
    ("other", "user", True, False),
    ("tenant", "user", False, True),
    ("tenant", "stranger", False, False),
    ("tenant", "stranger", True, True),
])
def test_tool_description_inherits_source_scope(monkeypatch, tenant, owner, in_group, allowed):
    from management.services.agent import resource_versions as rv

    monkeypatch.setattr(rv, "search_agent_info_by_agent_id", lambda *_: dict(tenant_id=tenant, created_by=owner, group_ids=[1]))
    monkeypatch.setattr(rv, "query_group_ids_by_user_in_tenant", lambda *_: [1] if in_group else [2])
    monkeypatch.setattr(rv, "has_any_role", lambda *_: False)
    assert rv._can_read_source(1, "tenant", "user", "USER") is allowed


@pytest.mark.asyncio
async def test_translation_is_display_only_and_bound_to_exact_field(monkeypatch):
    from management.services.agent import resource_versions as resources
    from management.services.evolution import tool_text

    ask = AsyncMock(return_value={"0": "搜索项目", "1": "项目编号"})
    monkeypatch.setattr(tool_text.trace_agent, "ask_json", ask)
    edits = [
        dict(binding_id=2, component="tool_description", field_path="description", after="Search project"),
        dict(binding_id=2, component="tool_parameter_description", field_path="inputs.query.description",
             after="Project ID"),
        dict(binding_id=2, component="tool_config", field_path="params.top_k", after=4),
    ]
    labels = await tool_text.display_labels(edits, [], "user", "tenant")
    assert ask.await_args.args[2] == {
        "0": {"text": "Search project", "target": "zh"}, "1": {"text": "Project ID", "target": "zh"}
    }
    first = resources._with_display(dict(description="Search project", parameters={"query": "Project ID"}),
                                    None, {"display_zh": labels["tool_display_zh"]["2"]})
    assert first["description"] == "Search project" and first["parameters"]["query"] == "Project ID"
    assert first["display_zh"] == {"description": "搜索项目", "inputs.query.description": "项目编号"}
    other = resources._with_display(dict(description="Search project", parameters={"query": "Project name"}),
                                    first, {})
    assert other["display_zh"] == {"description": "搜索项目"}
    ask.reset_mock()
    ask.side_effect = [TimeoutError(), ask.return_value]
    assert await tool_text.display_labels(edits, [], "user", "tenant") == labels
    assert ask.await_count == 2
    ask.reset_mock()
    ask.side_effect = TimeoutError()
    assert await tool_text.display_labels(edits, [], "user", "tenant") == {}
    assert ask.await_count == 2


def test_binding_summary_only_exposes_current_instructions(monkeypatch):
    from datetime import datetime
    from management.services.agent import resource_versions as resources

    model, _, pin = resources.KINDS["tool"]
    binding = model(tool_id=37, tool_instance_id=16, **{pin: 20})
    versions = []
    for i in (21, 20):
        manifest = dict(description=f"search {i}", parameters={"q": str(i)}, presets={"secret": "hidden"})
        versions.append(Row(id=i, manifest=manifest, digest=resources.fingerprint(manifest), agent_id=49,
                            shared=True, disabled=False, version_no=i, parent_id=None, create_time=datetime.now(),
                            candidate_id=12))
    session = Mock()
    session.scalars.side_effect = [Mock(all=Mock(return_value=versions)), []]
    monkeypatch.setattr(resources, "definition", lambda *_: {"name": "same-name"})
    monkeypatch.setattr(resources, "has_any_role", lambda *_: False)
    row = resources._review(session, 49, "tenant", "user", "tool", binding, None, None, None, set())
    assert row["tool_text"] == dict(description="search 20", parameters={"q": "20"}, display_zh={}, display_en={})


@pytest.mark.asyncio
async def test_bilingual_labels_include_unchanged_fields_of_edited_binding_only(monkeypatch):
    from management.services.evolution import tool_text
    from management.services.agent.resource_versions import _with_display

    ask = AsyncMock(return_value={"0": "Lookup", "1": "项目原名"})
    monkeypatch.setattr(tool_text.trace_agent, "ask_json", ask)
    fields = [
        dict(binding_id=2, component="tool_description", field_path="description", value="查询"),
        dict(binding_id=3, component="tool_description", field_path="description", value="Other tool"),
    ]
    edits = [dict(binding_id=2, component="tool_parameter_description", field_path="inputs.q.description",
                  after="Original project name")]
    labels = await tool_text.display_labels(edits, fields, "user", "tenant")
    assert labels == {"tool_display_en": {"2": {"description": "Lookup"}},
                      "tool_display_zh": {"2": {"inputs.q.description": "项目原名"}}}
    assert len(ask.await_args.args[2]) == 2
    manifest = _with_display(dict(description="查询", parameters={"q": "Original project name"}), None,
                             {key[5:]: by_id["2"] for key, by_id in labels.items()})
    assert manifest["display_en"]["description"] == "Lookup"
    assert manifest["display_zh"]["inputs.q.description"] == "项目原名"
    ask.return_value = {"0": "错误语言", "1": "Wrong language"}
    assert await tool_text.display_labels(edits, fields, "user", "tenant") == {}
