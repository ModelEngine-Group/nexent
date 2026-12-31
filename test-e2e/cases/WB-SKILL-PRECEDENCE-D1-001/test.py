# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Component proof across Skill selection, snapshots, tool records and SDK reading."""

from permission.authorization import workbench_plan
from copy import deepcopy
from pathlib import Path
from shutil import copytree, rmtree
from types import SimpleNamespace

import pytest

from agentos.protocol import EvaluationSkillTool, ToolBinding, WorkbenchSkillBinding
from contracts.constants import environment
from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from agentos.identity import ServicePrincipal
from tools.snapshot.compiler import _workbench_skill_row
from tools.skill.execution import skill_execution_revision
from management.services.agent.preparation import resource_resolver
from management.services.agent import workbench
from management.services.skill import permission as skill_policy
from nexent.core.agents.cores.smolagents.agent import NexentAgent
from permission.authorization import rbac
from runtime.agentos.prepared import evaluation as prepared_evaluation, skills as prepared_skills


@pytest.mark.case_id("WB-SKILL-PRECEDENCE-D1-001")
@pytest.mark.stage("D1")
def test_effective_skill_identity_survives_component_chain(monkeypatch, tmp_path):
    rows = {
        1: dict(skill_id=1, name="analyze-image", tool_ids=[10], config_values={"region": "platform"}),
        2: dict(skill_id=2, name="analyze-image", tool_ids=[20], config_values={"region": "tenant"}),
    }
    for row in rows.values():
        row["config_schemas"] = [{"name": "region", "type": "string"}]
        row["created_by"] = "viewer"
    before = deepcopy(rows)
    tools = {
        tool_id: dict(tool_id=tool_id, name="analyze_image", class_name="AnalyzeImageTool",
                      author=owner, is_available=True, params=[{"name": "region", "default": "tool"}])
        for tool_id, owner in ((10, ASSET_OWNER_TENANT_ID), (20, "tenant"))
    }
    captured = []
    sources = tmp_path / "sources"

    def source_directory(service, name):
        directory = tmp_path / f"skill_{name}_{len(captured)}"
        copytree(sources / service.tenant_id / name, directory)
        captured.append(directory)
        return {"directory": str(directory)}

    for owner, label in ((ASSET_OWNER_TENANT_ID, "platform"), ("tenant", "tenant")):
        directory = sources / owner / "analyze-image"
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text(
            f"---\nname: analyze-image\ndescription: Fixture\n---\n{label} guide", encoding="utf8",
        )
        (directory / f"{label}-only.md").write_text(f"{label} reference", encoding="utf8")

    monkeypatch.setattr(environment, "CONTAINER_SKILLS_PATH", str(sources))
    monkeypatch.setattr(environment, "JWT_SECRET", "workbench-precedence-fixture-key")
    monkeypatch.setattr(workbench.skill_db, "get_skill_by_id", lambda skill_id, owner: deepcopy(rows[skill_id]))
    monkeypatch.setattr(workbench, "query_tools_by_ids", lambda ids: [deepcopy(tools[i]) for i in ids])
    monkeypatch.setattr(workbench.SkillService, "load_skill_directory", source_directory)
    monkeypatch.setattr(workbench.tempfile, "gettempdir", lambda: str(tmp_path))
    # Both fixture rows belong to the caller, so the mount needs no grant. The
    # role and the permission catalog behind that decision are read from metadata.
    monkeypatch.setattr(skill_policy, "get_user_role_by_tenant", lambda user_id, tenant_id: "USER")
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset())
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    monkeypatch.setattr(resource_resolver, "search_tools_for_sub_agent", lambda *args, **kwargs: [])
    monkeypatch.setattr(prepared_skills, "fetch_workbench_skill_mounts", lambda *_: {})

    def execute(mounts, run, label, skill_id, tool_id, region):
        resolved = workbench._resolve_skill_mounts(
            mounts, "tenant", ({"skill_id": 1},), user_id="viewer", published_tenant_id=ASSET_OWNER_TENANT_ID,
        )
        assert [skill.skill_id for skill in resolved] == [skill_id]
        snapshot = workbench_plan.runtime_skill_snapshot(SimpleNamespace(root_skills=resolved))
        records = resource_resolver._resolve_runtime_tool_records(7, "tenant", runtime_skill_snapshot=snapshot)
        assert [(tool["tool_id"], tool["name"]) for tool in records] == [(tool_id, "analyze_image")]
        assert records[0]["params"] == [{"name": "region", "default": region}]
        assert snapshot[0]["config_values"] == {"region": region}
        row = _workbench_skill_row(resolved[0])
        owner = tools[tool_id]["author"]
        monkeypatch.setattr(prepared_skills, "read_workbench_skill_rows",
                            lambda *_: {skill_id: {**row, "owner_tenant_id": owner}})
        revision = skill_execution_revision("tenant", 7, 3, row, dict(snapshot[0]["files"]))
        resource = SimpleNamespace(
            agent_id=7, version_no=3, origin="SYSTEM", evaluation_options=None, skill_refs=[],
            workbench_skill_refs=[WorkbenchSkillBinding(skill_id=skill_id, revision=revision)],
            tools=[ToolBinding(tool_id=tool.value, version="1") for tool in EvaluationSkillTool],
        )
        workspace = str(tmp_path / "runs" / "viewer" / run)
        materialized, _ = prepared_skills.materialize_skill_tools(
            resource, ServicePrincipal("viewer", "tenant"), workspace, debug_run_id="a" * 32,
        )
        guide = materialized["read_skill_md"]
        root = Path(guide.params["local_skills_dir"])
        reader = NexentAgent.create_builtin_tool(None, guide)
        assert f"{label} guide" in reader.forward("analyze-image", [])
        assert f"{label} reference" in reader.forward("analyze-image", [f"{label}-only.md"])
        assert reader.forward("not-authorized", []) == "Skill access is not authorized"
        assert sorted(p.name for p in (root / "tenant" / "analyze-image").iterdir()) == ["SKILL.md", f"{label}-only.md"]
        assert all(not source.exists() for source in captured)
        return root

    try:
        first = execute(
            ({"skill_id": 2, "config_values": {"region": "selected"}},), "selected-run", "tenant", 2, 20, "selected",
        )
        execute((), "default-run", "platform", 1, 10, "platform")
        assert "tenant guide" in (first / "tenant" / "analyze-image" / "SKILL.md").read_text(encoding="utf8")
        assert rows == before
        assert len(captured) == 2
    finally:
        for run in ("selected-run", "default-run"):
            prepared_evaluation._remove_skill_files(str(tmp_path / "runs" / "viewer" / run))
        rmtree(sources)


@pytest.mark.case_id("WB-SKILL-PRECEDENCE-D1-001")
@pytest.mark.stage("D1")
def test_official_tool_override_survives_prepared_binding(monkeypatch, tmp_path):
    import json

    from fastapi import HTTPException
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from agentos.protocol import WorkbenchDebugSkillLookup
    from contracts.errors.exceptions import ValidationError
    from tools.snapshot.portable import compile_portable_tool_records
    from tools.snapshot.local_tool import export_local_tool
    from tools.skill.execution import model_readable_skill_files
    from infrastructure.rdb import workbench_skill_records
    from runtime.agentos.prepared.local_tool import materialize_local_tools

    monkeypatch.setattr(environment, "JWT_SECRET", "workbench-official-component-fixture")
    original = {
        "tool_id": 10, "name": "tavily_search", "source": "local", "class_name": "TavilySearchTool",
        "is_available": True, "description": "Controlled search", "output_type": "string",
        "usage": None, "inputs": '{"query":"str"}',
        "params": [{"name": "tavily_api_key", "optional": False},
                   {"name": "max_results", "default": 3, "type": "integer", "constraints": {"ge": 1}},
                   {"name": "image_filter", "default": True, "type": "boolean"}],
    }
    base = {"max_results": 8, "tavily_api_key": "fixture-provider-credential"}
    resolved = workbench.ResolvedSkillMount(
        skill_id=2, name="search-web-tavily_1", description="Fixture", tool_ids=(10,),
        config_values={}, tool_definitions=(original,),
        shared_tool={"tool_id": 10, "overrides": {"image_filter": False, "max_results": 5}, "requires_binding": True},
    )
    snapshot = workbench_plan.runtime_skill_snapshot(SimpleNamespace(root_skills=(resolved,)))
    explicit = {**original, "tool_instance_id": 19,
                "params": [{**p, "default": base.get(p["name"], p.get("default"))} for p in original["params"]]}
    before = deepcopy(explicit)
    monkeypatch.setattr(resource_resolver, "search_tools_for_sub_agent", lambda *args, **kwargs: [explicit])
    records = resource_resolver._resolve_runtime_tool_records(7, "tenant", 3, snapshot)
    assert [row["tool_id"] for row in records] == [10]
    assert explicit == before
    tool, = compile_portable_tool_records(
        records, agent_id=7, version_no=3, tenant_id="tenant", user_id="viewer", agent_name="root", language="en",
    )
    assert tool.params == {**base, "max_results": 5, "image_filter": False}
    with pytest.raises(ValidationError, match="Conflicting Workbench overrides"):
        compile_portable_tool_records(
            records, agent_id=7, version_no=3, tenant_id="tenant", user_id="viewer", agent_name="root", language="en",
            tool_params={"agents": {"root": {"tools": {"tavily_search": {"max_results": 6}}}}},
        )

    row = _workbench_skill_row(resolved)
    raw_files = {"SKILL.md": b"# Guide", "config/config.yaml": b"tavily_api_key: fixture-legacy"}
    files = model_readable_skill_files(raw_files, shared=True)
    skill_revision = skill_execution_revision("tenant", 7, 3, row, files)
    skill_ref = WorkbenchSkillBinding(skill_id=2, revision=skill_revision)
    skill_resource = SimpleNamespace(
        agent_id=7, version_no=3, origin="SYSTEM", evaluation_options=None, skill_refs=[],
        workbench_skill_refs=[skill_ref],
        tools=[ToolBinding(tool_id=tool.value, version="1") for tool in EvaluationSkillTool],
    )
    monkeypatch.setattr(prepared_skills, "fetch_workbench_skill_mounts", lambda *_: {2: row["shared_tool"]["overrides"]})
    monkeypatch.setattr(prepared_skills, "read_workbench_skill_rows", lambda *_: {2: {**row, "owner_tenant_id": "tenant"}})
    monkeypatch.setattr(prepared_skills, "capture_skill_files", lambda *_: raw_files)
    workspace = str(tmp_path / "runs" / "viewer" / "shared-run")
    try:
        skill_tools, _ = prepared_skills.materialize_skill_tools(
            skill_resource, ServicePrincipal("viewer", "tenant"), workspace, debug_run_id="b" * 32,
        )
        guide, config = (NexentAgent.create_builtin_tool(None, skill_tools[name])
                         for name in ("read_skill_md", "read_skill_config"))
        assert config.forward(resolved.name) == "{}"
        assert "fixture-legacy" not in guide.forward(resolved.name, ["config/config.yaml"])
        assert b"fixture-legacy" in raw_files["config/config.yaml"]
    finally:
        prepared_evaluation._remove_skill_files(workspace)

    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS nexent")
            connection.exec_driver_sql(
                "CREATE TABLE nexent.ag_tool_info_t (tool_id INT, name TEXT, class_name TEXT, source TEXT, usage TEXT, "
                "origin_name TEXT, params JSON, description TEXT, inputs TEXT, output_type TEXT, "
                "delete_flag TEXT, is_available BOOLEAN, author TEXT, description_zh TEXT, description_en TEXT)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE nexent.ag_tool_instance_t (tool_instance_id INT, tool_id INT, agent_id INT, "
                "version_no INT, tenant_id TEXT, enabled BOOLEAN, delete_flag TEXT, params JSON)"
            )
            connection.execute(text(
                "INSERT INTO nexent.ag_tool_info_t VALUES (:tool_id, :name, :class_name, :source, :usage, "
                "NULL, :params, :description, :inputs, :output_type, 'N', true, 'tenant', NULL, NULL)"
            ), {**original, "params": json.dumps(original["params"])})
            connection.execute(text(
                "INSERT INTO nexent.ag_tool_instance_t VALUES (19, 10, 7, 3, 'tenant', true, 'N', :params), "
                "(20, 10, 7, 8, 'tenant', true, 'N', :unused)"
            ), {"params": json.dumps(base), "unused": json.dumps({"max_results": 44})})
        monkeypatch.setattr(workbench_skill_records, "get_db_session", sessionmaker(engine))
        mounted = workbench_skill_records.read_workbench_derived_tools(7, 3, "tenant", [row])
        binding = export_local_tool(tool, mounted, 7, 3, "tenant", "en", user_id="viewer")
        assert binding.tool_id == "tavily_search" and binding.version == "4"
        assert "fixture-provider-credential" not in binding.model_dump_json()
        resource = SimpleNamespace(
            agent_id=7, version_no=3, origin="SYSTEM", tools=[binding],
            workbench_skill_refs=[skill_ref], skill_refs=[],
        )
        actor = ServicePrincipal("viewer", "tenant")
        lookup = WorkbenchDebugSkillLookup(run_id="b" * 32, agent_id=7, agent_version=3)
        rebuilt = materialize_local_tools(resource, actor, "en", workbench_tools=mounted, workbench_lookup=lookup)
        from runtime.media.filters import WebImageFilter

        actual = rebuilt["tavily_search"]
        assert set(actual.metadata) == {"image_filterer"}
        assert isinstance(actual.metadata["image_filterer"], WebImageFilter)
        assert actual == tool.model_copy(update={"metadata": actual.metadata})
        with pytest.raises(ValueError, match="requires a scoped Workbench run"):
            materialize_local_tools(resource, actor, "en", workbench_tools=mounted)
        replaced = [{**mounted[0], "tool_instance_id": 20}]
        with pytest.raises(HTTPException, match="AGENTOS_LOCAL_TOOL_REVISION_MISMATCH"):
            materialize_local_tools(resource, actor, "en", workbench_tools=replaced, workbench_lookup=lookup)
        changed = {**row, "shared_tool": {**row["shared_tool"], "overrides": {"max_results": 6}}}
        stale = workbench_skill_records.read_workbench_derived_tools(7, 3, "tenant", [changed])
        with pytest.raises(HTTPException, match="AGENTOS_LOCAL_TOOL_REVISION_MISMATCH"):
            materialize_local_tools(resource, actor, "en", workbench_tools=stale, workbench_lookup=lookup)
        with engine.connect() as connection:
            persisted = connection.execute(text(
                "SELECT params FROM nexent.ag_tool_instance_t WHERE version_no = 3"
            )).scalar_one()
        assert json.loads(persisted) == base and explicit == before
    finally:
        engine.dispose()
