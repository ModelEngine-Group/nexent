# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import asyncio
import json
from tools.snapshot import compiler as agent_snapshot

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentos.protocol import AgentRunReference, PreparedEvaluationRun
from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from contracts.errors.exceptions import SnapshotCompilationError
from tools.snapshot.model_bindings import create_model_config_from_record
from agentos.identity import ServicePrincipal
from management.services.agent.preparation import evaluation_snapshot
from nexent.core.agents.contracts.config import AgentConfig
from nexent.core.agents.cores.smolagents.agent import NexentAgent
from runtime.agentos.prepared import evaluation as prepared_evaluation

from test.backend.app.test_agentos_prepared_evaluation import model_record
from test.backend.services.model_profile_helpers import stub_resolved_model_catalog


@pytest.fixture(autouse=True)
def _prepared_evaluation_config_snapshot(prepared_evaluation_config_snapshot):
    return prepared_evaluation_config_snapshot


@pytest.fixture
def skill_snapshot(mocker, tmp_path):
    from tools.skill import execution as skill_execution
    from runtime.agentos.prepared import skills as prepared_skills

    skills = tmp_path / "skills"
    directory = skills / "tenant-a" / "summarize"
    (directory / "config").mkdir(parents=True)
    (directory / "scripts").mkdir()
    (directory / "scripts" / "demo.py").write_text('print("skill-script-output")', encoding="utf-8")
    (directory / "SKILL.md").write_text("---\nname: summarize\ndescription: Summarize\n---\nskill guide", encoding="utf-8")
    (directory / "config" / "config.yaml").write_text("keep: true\nvalue: default", encoding="utf-8")
    mocker.patch.object(skill_execution.environment, "CONTAINER_SKILLS_PATH", str(skills))
    mocker.patch.object(skill_execution.environment, "JWT_SECRET", "evaluation-skill-signing-key")
    mocker.patch.object(prepared_evaluation, "AGENT_WORKSPACE_ROOT", str(tmp_path / "runs"))
    mocker.patch("contracts.constants.environment.NEXENT_SANDBOX_DEFAULT_LEVEL", "local")

    row = {"instance_id": 23, "name": "summarize", "description": "Summarize",
           "config": {"value": "tenant-secret-value"}}
    mocker.patch("tools.snapshot.compiler.read_bound_skills", return_value=[row])
    runtime_read = mocker.patch.object(prepared_skills, "read_bound_skills", return_value=[row])
    model = model_record(model_id=11)
    mocker.patch("tools.snapshot.models.get_model_records", return_value=[model])
    stub_resolved_model_catalog(mocker, model)
    mocker.patch.object(prepared_evaluation, "get_model_by_model_id", return_value=model)
    binding = create_model_config_from_record(model)
    from management.services.agent.preparation.tools import _get_skill_script_tools

    tools = _get_skill_script_tools(
        7, "tenant-a", 2,
        runtime_skill_snapshot=[{"name": row["name"], "config_values": row["config"]}],
    )
    agent = AgentConfig(
        agent_id=7, version_no=2, name="evaluation", description="", model_name=binding.cite_name,
        context_items=[{"id": "skill:summarize", "type": "skill",
                        "content": {"name": "summarize", "description": "Summarize"}}],
        tools=[tool for tool in tools if tool.name in {"run_skill_script", "read_skill_md", "read_skill_config"}],
    )
    return agent, binding, directory, row, runtime_read


@pytest.mark.parametrize(("change", "status"), [
    ("none", None), ("unbound", 404), ("other_tenant", 404), ("config", 409), ("file", 409),
])
def test_evaluation_skill_snapshot_authorizes_and_pins_local_files(skill_snapshot, change, status):
    agent, binding, directory, row, runtime_read = skill_snapshot
    snapshot = evaluation_snapshot.compile_snapshot(
        agent, [binding], "hello", None, tenant_id="tenant-a", conversation_id=-42, language="en",
    )
    assert snapshot is not None
    encoded = snapshot.model_dump_json()
    assert snapshot.resource.skill_refs[0].instance_id == 23
    assert "tenant-secret-value" not in encoded
    assert "skill guide" not in encoded
    assert str(directory.parent.parent) not in encoded

    actor = ServicePrincipal("user-a", "tenant-a")
    if change == "unbound":
        runtime_read.return_value = []
    elif change == "other_tenant":
        actor = ServicePrincipal("user-b", "tenant-b")
        runtime_read.return_value = []
    elif change == "config":
        row["config"] = {"value": "changed"}
    elif change == "file":
        (directory / "SKILL.md").write_text("changed", encoding="utf-8")

    payload = PreparedEvaluationRun.model_validate_json(encoded)
    if status is not None:
        with pytest.raises(HTTPException) as error:
            prepared_evaluation.prepare_evaluation_run(payload, actor)
        assert error.value.status_code == status
    else:
        info = prepared_evaluation.prepare_evaluation_run(payload, actor)
        run_script, guide, config = info.agent_config.tools
        assert run_script.params["workspace_path"] == info.workspace_path
        assert run_script.params["authorized_skill_names"] == ["summarize"]
        Path(info.workspace_path).mkdir(parents=True)
        sdk_agent = SimpleNamespace(observer=None, _push_file_workspace_to_sandbox=lambda: None)
        script = NexentAgent.create_builtin_tool(sdk_agent, run_script)
        assert "skill-script-output" in script.forward("summarize", "scripts/demo.py")
        assert "not enabled" in script.forward("another-skill", "scripts/demo.py").lower()
        assert not Path(guide.params["local_skills_dir"]).is_relative_to(Path(info.workspace_path).parent.parent)
        (directory / "SKILL.md").write_text("changed after validation", encoding="utf-8")
        guide_tool = NexentAgent.create_builtin_tool(None, guide)
        config_tool = NexentAgent.create_builtin_tool(None, config)
        assert "skill guide" in guide_tool.forward("summarize")
        assert "not authorized" in guide_tool.forward("another-skill").lower()
        assert json.loads(config_tool.forward("summarize")) == {"keep": True, "value": "tenant-secret-value"}
        assert "not authorized" in config_tool.forward("another-skill").lower()
        prepared_evaluation._remove_skill_files(info.workspace_path)
    runtime_read.assert_called_once_with(7, 2, actor.tenant_id)


def test_evaluation_skill_snapshot_uses_bound_skill_id_for_regular_agent(skill_snapshot, mocker):
    agent, binding, _, row, _ = skill_snapshot
    bound = {**row, "skill_id": 53}
    mocker.patch("tools.snapshot.compiler.read_bound_skills", return_value=[bound])
    for tool in agent.tools:
        if tool.name in {"run_skill_script", "read_skill_md"}:
            tool.params["skill_name_to_id"] = {"summarize": 53}

    snapshot = evaluation_snapshot.compile_snapshot(
        agent, [binding], "hello", None, tenant_id="tenant-a", conversation_id=-42, language="en",
    )
    assert snapshot is not None


@pytest.mark.parametrize(("tool_index", "key", "value"), [
    (1, "local_skills_dir", "/wrong-source"),
    (1, "authorized_skill_names", ["other"]),
    (2, "authorized_skill_names", ["summarize", "other"]),
])
def test_export_refuses_unrecognized_skill_tool_parameters(skill_snapshot, tool_index, key, value):
    agent, binding, *_ = skill_snapshot
    agent.tools[tool_index].params[key] = value
    with pytest.raises(SnapshotCompilationError):
        evaluation_snapshot.compile_snapshot(
            agent, [binding], "hello", None, tenant_id="tenant-a", conversation_id=-42, language="en",
        )


@pytest.mark.parametrize("tool_name", ["run_skill_script", "read_skill_md", "read_skill_config"])
@pytest.mark.parametrize("names", [None, [], ["another-skill"], ["summarize", "another-skill"],
                                  ["summarize", "summarize"]])
def test_published_skill_export_rejects_missing_or_unbound_authorization(skill_snapshot, tool_name, names):
    agent, binding, *_ = skill_snapshot
    tool = next(tool for tool in agent.tools if tool.name == tool_name)
    if names is None:
        tool.params.pop("authorized_skill_names")
    else:
        tool.params["authorized_skill_names"] = names
    with pytest.raises(SnapshotCompilationError) as error:
        evaluation_snapshot.compile_snapshot(
            agent, [binding], "hello", None, tenant_id="tenant-a", conversation_id=-42, language="en",
        )
    assert str(error.value.__cause__) == "Unsupported evaluation skill tool configuration"


@pytest.mark.parametrize("tool_name", ["run_skill_script", "read_skill_md", "read_skill_config"])
def test_published_skill_export_rejects_extra_parameters_with_valid_authorization(skill_snapshot, tool_name):
    agent, binding, *_ = skill_snapshot
    next(tool for tool in agent.tools if tool.name == tool_name).params["unexpected"] = True
    with pytest.raises(SnapshotCompilationError) as error:
        evaluation_snapshot.compile_snapshot(
            agent, [binding], "hello", None, tenant_id="tenant-a", conversation_id=-42, language="en",
        )
    assert str(error.value.__cause__) == "Unsupported evaluation skill tool configuration"


@pytest.mark.parametrize("tool_name", ["run_skill_script", "read_skill_md", "read_skill_config"])
def test_published_skill_export_rejects_reordered_authorization(skill_snapshot, mocker, tool_name):
    agent, binding, _, row, _ = skill_snapshot
    other = {"instance_id": 24, "name": "another-skill", "description": "Another", "config": {}}
    mocker.patch("tools.snapshot.compiler.read_bound_skills", return_value=[row, other])
    agent.context_items.append({"id": "skill:another-skill", "type": "skill",
                                "content": {"name": "another-skill", "description": "Another"}})
    for tool in agent.tools:
        tool.params["authorized_skill_names"] = ["another-skill", "summarize"]
        if tool.name == "read_skill_config":
            tool.params["config_overrides"]["another-skill"] = {}
    next(tool for tool in agent.tools if tool.name == tool_name).params["authorized_skill_names"].reverse()
    with pytest.raises(SnapshotCompilationError) as error:
        evaluation_snapshot.compile_snapshot(
            agent, [binding], "hello", None, tenant_id="tenant-a", conversation_id=-42, language="en",
        )
    assert str(error.value.__cause__) == "Unsupported evaluation skill tool configuration"



@pytest.mark.parametrize("segment", ["../escape", "a/b", "a\\b", "C:drive", "NUL.txt"])
def test_skill_path_component_cannot_escape_tenant(segment):
    from tools.skill.execution import skill_path_segment

    with pytest.raises(ValueError, match="Invalid skill path"):
        skill_path_segment(segment)


def test_skill_capture_rejects_over_budget_bundle(skill_snapshot, mocker):
    from tools.skill import execution as skill_execution

    mocker.patch.object(skill_execution, "MAX_SKILL_BYTES", 4)
    with pytest.raises(ValueError, match="size limit"):
        skill_execution.capture_skill_files("tenant-a", "summarize")


def test_skill_capture_keeps_nested_file_bytes_and_enforces_file_count(tmp_path, monkeypatch):
    from tools.skill import execution as skill_execution

    skill = tmp_path.resolve() / "skill"
    (skill / "scripts").mkdir(parents=True)
    (skill / "SKILL.md").write_bytes(b"guide")
    (skill / "scripts" / "data.bin").write_bytes(b"\x00\xff")
    monkeypatch.setattr(skill_execution, "MAX_SKILL_FILES", 2)

    assert skill_execution.read_skill_directory(skill) == {
        "SKILL.md": b"guide", "scripts/data.bin": b"\x00\xff",
    }

    monkeypatch.setattr(skill_execution, "MAX_SKILL_FILES", 1)
    with pytest.raises(ValueError, match="Unsupported skill bundle"):
        skill_execution.read_skill_directory(skill)


@pytest.mark.parametrize("directory", [False, True])
def test_skill_capture_refuses_links_inside_bundle(tmp_path, directory):
    from tools.skill.execution import read_skill_directory

    skill = tmp_path.resolve() / "skill"
    skill.mkdir()
    guide = skill / "SKILL.md"
    guide.write_bytes(b"guide")
    try:
        (skill / "link").symlink_to(skill if directory else guide, target_is_directory=directory)
    except OSError as exc:
        pytest.skip(f"Host cannot create symlinks: {exc}")

    with pytest.raises(ValueError, match="contains a link"):
        read_skill_directory(skill)


@pytest.mark.asyncio
async def test_cancellation_during_preparation_removes_staged_skill_files(skill_snapshot, mocker):
    agent, binding, *_ = skill_snapshot
    payload = evaluation_snapshot.compile_snapshot(
        agent, [binding], "hello", None, tenant_id="tenant-a", conversation_id=-42, language="en",
    )
    staged = asyncio.Event()
    finish = asyncio.Event()
    removed = asyncio.Event()
    remove = prepared_evaluation._remove_skill_files
    workspaces = []

    async def blocking(_name, prepare, *args, **_kwargs):
        info = prepare(*args)
        workspaces.append(prepared_evaluation.skill_stage_path(info.workspace_path))
        staged.set()
        await finish.wait()
        return info

    def clean(path):
        remove(path)
        removed.set()

    mocker.patch.object(prepared_evaluation, "run_blocking", blocking)
    mocker.patch.object(prepared_evaluation, "_remove_skill_files", clean)
    registry = mocker.patch.object(prepared_evaluation, "agent_run_manager")
    call = asyncio.create_task(prepared_evaluation.execute_prepared_evaluation(
        payload, ServicePrincipal("user-a", "tenant-a"),
    ))
    await asyncio.wait_for(staged.wait(), timeout=2)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    assert workspaces[0].is_dir()
    finish.set()
    await asyncio.wait_for(removed.wait(), timeout=2)
    assert not workspaces[0].exists()
    registry.register_agent_run.assert_not_called()


@pytest.mark.parametrize(("change", "status"), [
    ("none", None), ("unbound", 404), ("new_source", 409), ("config", 409),
])
def test_skill_derived_mcp_binding(skill_snapshot, mocker, change, status):
    from tools.snapshot.mcp import build_mcp_tool
    from runtime.agentos.prepared import mcp as prepared_mcp

    agent, model, *_ = skill_snapshot
    row = {
        "tool_id": 77, "skill_instance_ids": [23], "name": "derived_lookup",
        "class_name": "derived_lookup", "origin_name": "lookup", "usage": "registry",
        "params": [{"name": "value", "default": "private-tool-config"}],
        "instance_params": {}, "description": "Derived lookup", "inputs": None, "output_type": "object",
    }
    server = {
        "mcp_id": 29, "mcp_name": "registry", "mcp_server": "https://registry.example/private",
        "authorization_token": "private-mcp-token", "custom_headers": None, "enabled": True,
    }
    agent.tools.append(build_mcp_tool(row))
    mocker.patch("tools.snapshot.compiler.read_bound_mcp_tools", return_value=[])
    mocker.patch("tools.snapshot.compiler.read_skill_derived_mcp_tools", return_value=[row])
    mocker.patch("tools.snapshot.compiler.read_mcp_execution_servers", return_value=[server])
    direct = mocker.patch.object(prepared_mcp, "read_bound_mcp_tools", return_value=[])
    derived = mocker.patch.object(prepared_mcp, "read_skill_derived_mcp_tools", return_value=[row])
    mocker.patch.object(prepared_mcp, "read_mcp_execution_servers", return_value=[server])

    snapshot = evaluation_snapshot.compile_snapshot(
        agent, [model], "hello", None, tenant_id="tenant-a", conversation_id=-42, language="en",
    )
    assert snapshot is not None
    binding = snapshot.resource.tools[-1]
    assert (binding.tool_id, binding.version, binding.parameters["tool_id"]) == ("mcp", "2", 77)
    encoded = snapshot.model_dump_json()
    assert "private-tool-config" not in encoded
    assert "private-mcp-token" not in encoded
    if change == "unbound":
        derived.return_value = []
    elif change == "new_source":
        row["skill_instance_ids"] = [23, 24]
    elif change == "config":
        row["params"] = [{"name": "value", "default": "changed"}]

    payload = PreparedEvaluationRun.model_validate_json(encoded)
    actor = ServicePrincipal("user-a", "tenant-a")
    if status:
        with pytest.raises(HTTPException) as error:
            prepared_evaluation.prepare_evaluation_run(payload, actor)
        assert error.value.status_code == status
    else:
        info = prepared_evaluation.prepare_evaluation_run(payload, actor)
        assert info.agent_config.tools[-1].params == {"value": "private-tool-config"}
        assert info.mcp_host[0]["allowed_tools"] == {"lookup": "derived_lookup"}
        prepared_evaluation._remove_skill_files(info.workspace_path)
    derived.assert_called_once_with(7, 2, "tenant-a", ["derived_lookup"])
    direct.assert_not_called()


def test_skill_parameter_merge_preserves_falsey_and_rejects_conflicts():
    from contracts.errors.exceptions import ValidationError
    from tools.skill.execution import merge_skill_tool_parameters

    values = [("first", {"flag": False, "number": 0}), ("second", {"flag": False, "path": None})]
    assert merge_skill_tool_parameters(77, values) == {"flag": False, "number": 0, "path": None}
    with pytest.raises(ValidationError, match=r"first.*second.*77.*flag"):
        merge_skill_tool_parameters(77, [values[0], ("second", {"flag": True})])


def test_skill_staging_rejects_a_temp_root_inside_the_mounted_workspace(mocker, tmp_path):
    from runtime.agentos.prepared import skills as prepared_skills

    mocker.patch.object(prepared_skills, "_stage_directory", SimpleNamespace(name=str(tmp_path / "temp")))
    workspace = str(tmp_path / "user-a" / "run")
    with pytest.raises(ValueError, match="outside the run workspace root"):
        prepared_skills.skill_stage_path(workspace, create=True)
    assert prepared_skills.skill_stage_path(workspace) is None


def test_prepared_skill_tools_only_enable_artifact_publication_for_conversations(monkeypatch):
    from runtime.agentos.prepared import evaluation as prepared_evaluation

    calls = []

    def materialize_skills(resource, actor, path, *, publish_artifacts, public_reference, workbench_version, debug_run_id,
                           workbench_skills):
        assert workbench_skills == ()
        calls.append(publish_artifacts)
        return {}, []

    monkeypatch.setattr(prepared_evaluation, "materialize_skill_tools", materialize_skills)
    actor = ServicePrincipal("actor", "tenant")
    from agentos.protocol import AgentResource
    from runtime.agentos.prepared.mcp import PreparedMCP

    resource = AgentResource(agent_id=1, version_no=1, name="agent", description="", prompt_templates={})
    for publish in (False, True):
        prepared_evaluation._materialize_agent(
            resource, actor, "/workspace", "run", {"llm"}, set(), PreparedMCP(actor),
            language="en", sandbox_enabled=False, root_alias="llm", publish_skill_artifacts=publish,
        )
    assert calls == [False, True]


@pytest.mark.parametrize(("change", "status"), [
    ("none", None), ("revoked", 404), ("config", 409), ("file", 409),
])
@pytest.mark.parametrize("debug", [False, True])
@pytest.mark.parametrize("owner", ["tenant-a", ASSET_OWNER_TENANT_ID])
def test_workbench_skills_pin_the_owned_configuration(skill_snapshot, mocker, tmp_path, change, status, debug, owner):
    from tools.skill.execution import capture_skill_files
    from permission.authorization.workbench_plan import ResolvedSkillMount
    from runtime.agentos.prepared import skills as prepared_skills

    agent, _, directory, row, ordinary = skill_snapshot
    if owner != "tenant-a":
        directory = directory.parent.parent / owner / row["name"]
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text("platform guide", encoding="utf-8")
    agent.origin = "SYSTEM"
    for tool in agent.tools:
        tool.params["authorized_skill_names"] = ["summarize"]
    catalog = {"skill_id": 53, "name": row["name"], "description": row["description"],
               "config": row["config"], "tool_ids": [], "owner_tenant_id": owner}
    skill = ResolvedSkillMount(
        53, row["name"], row["description"], (), row["config"],
        files=tuple(capture_skill_files(owner, row["name"]).items()),
    )
    resource = agent_snapshot._export_resource(
        agent, {}, "tenant-a", "en", None, {}, workbench_skills=(skill,),
    )
    assert resource.workbench_skill_refs[0].skill_id == 53
    assert not resource.skill_refs and "tenant-secret-value" not in resource.model_dump_json()
    actor = ServicePrincipal("user-a", "tenant-a")
    reference = AgentRunReference(conversation_id=42, run_id="a" * 32)
    lookup_options = {"debug_run_id": reference.run_id} if debug else {
        "public_reference": reference, "workbench_version": 3,
    }
    mounts = {53: {"value": "tenant-secret-value"}}
    fetch = mocker.patch.object(prepared_skills, "fetch_workbench_skill_mounts", return_value=mounts)
    read = mocker.patch.object(prepared_skills, "read_workbench_skill_rows", return_value={53: catalog})
    workspace = str(tmp_path / "runs" / actor.user_id / reference.run_id)
    with pytest.raises(ValueError, match="Workbench root"):
        prepared_skills.materialize_skill_tools(resource, actor, workspace)
    if change == "revoked":
        read.return_value = {}
    if change == "config":
        catalog["config"] = {"value": "changed"}
    if change == "file":
        (directory / "SKILL.md").write_text("tampered", encoding="utf-8")
    try:
        if status is None:
            tools, verified = prepared_skills.materialize_skill_tools(
                resource, actor, workspace, **lookup_options,
            )
            assert tools["read_skill_config"].params["config_overrides"] == {"summarize": row["config"]}
            assert tools["read_skill_md"].params["authorized_skill_names"] == ["summarize"]
            staged = Path(tools["read_skill_md"].params["local_skills_dir"]) / actor.tenant_id / "summarize"
            assert (staged / "SKILL.md").read_bytes() == (directory / "SKILL.md").read_bytes()
            assert verified == [catalog]
        else:
            with pytest.raises(HTTPException) as error:
                prepared_skills.materialize_skill_tools(
                    resource, actor, workspace, **lookup_options,
                )
            assert error.value.status_code == status
        scope, principal = fetch.call_args.args
        expected = {"run_id": reference.run_id, "agent_id": 7, "agent_version": 2}
        if not debug:
            expected.update(conversation_id=42, workbench_version=3)
        assert scope.model_dump() == expected
        assert principal == actor
        read.assert_called_once_with(7, 2, actor, mounts, {53})
        ordinary.assert_not_called()
    finally:
        prepared_evaluation._remove_skill_files(workspace)


def test_runtime_materialization_rebuilds_skill_id_mapping_and_emits_usage(skill_snapshot, mocker, tmp_path):
    from nexent.monitor.facts import set_fact_sink
    from nexent.monitor.monitoring import AgentRunMetadata, agent_monitoring_context
    from runtime.agentos.prepared import skills as prepared_skills

    agent, binding, _, row, _ = skill_snapshot
    bound = {**row, "skill_id": 53}
    for tool in agent.tools:
        if tool.name in {"run_skill_script", "read_skill_md"}:
            tool.params["skill_name_to_id"] = {"summarize": 53}
    mocker.patch("tools.snapshot.compiler.read_bound_skills", return_value=[bound])
    snapshot = evaluation_snapshot.compile_snapshot(
        agent, [binding], "hello", None, tenant_id="tenant-a", conversation_id=-42, language="en",
    )
    mocker.patch.object(prepared_skills, "read_bound_skills", return_value=[bound])
    resource = snapshot.resource
    actor = ServicePrincipal("user-a", "tenant-a")
    workspace = str(tmp_path / "runs" / actor.user_id / "evaluation")
    events = []
    set_fact_sink(events.append)
    try:
        tools, _ = prepared_skills.materialize_skill_tools(resource, actor, workspace)
        assert tools["read_skill_md"].params["skill_name_to_id"] == {"summarize": 53}
        sdk_tool = NexentAgent.create_builtin_tool(None, tools["read_skill_md"])
        with agent_monitoring_context(AgentRunMetadata(
            tenant_id="tenant-a", monitoring_run_id="run-1", agent_id=7,
        )):
            assert "skill guide" in sdk_tool.forward("summarize")
        assert events and events[0]["skill_id"] == "53"
    finally:
        set_fact_sink(None)
        prepared_evaluation._remove_skill_files(workspace)


@pytest.mark.parametrize(("class_name", "selected", "allowed"), [
    ("AidpSearchTool", None, False),
    ("AidpSearchTool", [], True),
    ("AidpSearchTool", [{"source": "local", "name": "catalog_search", "class_name": "AidpSearchTool"}], False),
    ("OtherTool", [], False),
])
def test_workbench_snapshot_allows_only_knowledge_tools_omitted_by_authorized_scope(
    skill_snapshot, mocker, class_name, selected, allowed,
):
    from tools.skill.execution import capture_skill_files
    from permission.authorization.workbench_plan import ResolvedSkillMount

    agent, _, _, row, _ = skill_snapshot
    for tool in agent.tools:
        tool.params["authorized_skill_names"] = ["summarize"]
    skill = ResolvedSkillMount(
        53, row["name"], row["description"], (91,), row["config"],
        files=tuple(capture_skill_files("tenant-a", row["name"]).items()),
    )
    mocker.patch("tools.snapshot.compiler.read_workbench_derived_tools", return_value=[
        {"source": "local", "name": "catalog_search", "class_name": class_name},
    ])
    options = {"workbench_skills": (skill,), "workbench_knowledge_tools": selected}
    if not allowed:
        with pytest.raises(ValueError, match="omitted by the compiled scope"):
            agent_snapshot._export_resource(agent, {}, "tenant-a", "en", None, {}, **options)
        return

    resource = agent_snapshot._export_resource(agent, {}, "tenant-a", "en", None, {}, **options)
    assert [ref.skill_id for ref in resource.workbench_skill_refs] == [53]
    assert all(tool.tool_id != "catalog_search" for tool in resource.tools)


@pytest.mark.parametrize("component", ["skill_description", "skill_content"])
def test_evolution_candidate_prepares_only_exact_binding(component):
    from tools.skill.execution import derived_skill_name
    from nexent.skills.skill_loader import SkillLoader
    from runtime.agentos.evolution import overlay_skill

    source = {"SKILL.md": b"---\nname: refunds\ndescription: refunds by number\n---\nRead payments",
              "scripts/example.py": b"print(1)"}
    row = {"name": "refunds", "skill_id": 3, "instance_id": 17}
    change = {"component": component, "binding_id": 17, "skill_id": 3,
              "field_path": component.removeprefix("skill_"), "after": "Deduplicate refunds"}
    assert overlay_skill(dict(row, instance_id=18), source, [change]) is source
    with pytest.raises(ValueError, match="skill_binding_changed"):
        overlay_skill(dict(row, skill_id=4), source, [change])
    with pytest.raises(ValueError, match="skill_name_changed"):
        overlay_skill(dict(row, name="changed"), source, [change])
    authorized = overlay_skill(row, source, [change], candidate_id=4)
    result = SkillLoader.parse(authorized["SKILL.md"].decode())
    assert result["name"] == derived_skill_name("refunds", 4, 17)
    assert result["content"] == (change["after"] if component == "skill_content" else "Read payments")
    assert result["description"] == (change["after"] if component == "skill_description" else "refunds by number")
    assert authorized["scripts/example.py"] == source["scripts/example.py"]
    assert b"Deduplicate" not in source["SKILL.md"]


def test_evolution_first_skill_is_available_only_in_run_directory(tmp_path):
    from agentos.protocol import EvaluationSkillTool
    from contracts.evolution_skill import SkillDraft
    from runtime.agentos.evolution import EvaluationProbe
    from runtime.agentos.prepared.skills import materialize_skill_tools

    resource = SimpleNamespace(
        agent_id=7, version_no=2, skill_refs=[], workbench_skill_refs=[], subagents=[], external_a2a=[],
        tools=[], evaluation_options=SimpleNamespace(context_items=[]),
    )
    draft = {"name": "refunds", "description": "Apply refunds by reference", "content": "Use the order number"}
    scope = SimpleNamespace(new_skill=SkillDraft(**draft), candidate_id=4, changes=[], script_grants=[])
    probe = EvaluationProbe(scope, resource)
    tools, _ = materialize_skill_tools(
        resource, SimpleNamespace(tenant_id="example"), str(tmp_path / "runs" / "tmp" / "evolution-test"),
        evaluation_probe=probe,
    )
    assert set(tools) == set(EvaluationSkillTool)
    settings = next(iter(tools.values())).params
    assert settings["authorized_skill_names"] == ["refunds"]
    guide = Path(settings["local_skills_dir"]) / "example" / "refunds" / "SKILL.md"
    assert draft["content"] in guide.read_text(encoding="utf-8")
    assert not guide.is_relative_to(tmp_path / "runs")
    assert probe.guides["refunds"] == draft["content"] and not probe.skills["refunds"]["skill_read"]
    card = next(item for item in probe.items if item["type"] == "skill")
    assert card["content"]["description"] == draft["description"]


def test_shared_tool_revalidation_uses_prepared_agent_version_and_tenant(skill_snapshot, mocker, tmp_path):
    from contracts.errors.exceptions import ValidationError
    from runtime.agentos.prepared import skills as prepared_skills

    agent, binding, _, row, runtime_read = skill_snapshot
    row.update(config={}, uses_shared_tool_config=True)
    for tool in agent.tools:
        if tool.name == "read_skill_config":
            tool.params["config_overrides"] = {"summarize": {}}
        if tool.name == "read_skill_md":
            tool.params["shared_config_skill_names"] = ["summarize"]
    snapshot = evaluation_snapshot.compile_snapshot(
        agent, [binding], "hello", None, tenant_id="tenant-a", conversation_id=-42, language="en",
    )
    runtime_read.return_value = [row]
    revalidate = mocker.patch.object(
        prepared_skills, "read_runtime_tool_records", side_effect=ValidationError("Shared Tool was revoked"),
    )

    with pytest.raises(HTTPException) as error:
        prepared_skills.materialize_skill_tools(
            snapshot.resource, ServicePrincipal("user-a", "tenant-a"), str(tmp_path / "runs" / "user-a" / "evaluation"),
        )

    revalidate.assert_called_once_with(7, "tenant-a", version_no=2)
    assert error.value.status_code == 409
    assert error.value.detail == {"code": "AGENTOS_SKILL_TOOL_REVISION_MISMATCH"}
