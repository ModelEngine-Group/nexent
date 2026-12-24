# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise Management export, Runtime lookup and SDK skill access against one catalog."""

import json
from pathlib import Path
from shutil import rmtree

import pytest
from fastapi import HTTPException
from sqlalchemy import JSON, MetaData, create_engine, insert, select, text, update
from sqlalchemy.orm import Session

from agentos.protocol import AgentRunReference, EvaluationSkillTool
from contracts.agent.requests import WorkbenchSessionConfig
from contracts.constants import environment
from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from infrastructure import skill_access
from agentos.identity import ServicePrincipal
from infrastructure.rdb import workbench_skill_records
from infrastructure.rdb import client as rdb_client
from infrastructure.rdb.account_record import TenantGroupInfo
from infrastructure.rdb.resource_grants import ResourceGrant
from infrastructure.rdb.skill_execution_records import SkillInfo, SkillInstance, SkillToolRelation
from tools.skill.execution import capture_skill_files
from tools.skill import versions as skill_versions
from management.services.agent import workbench
from management.services.skill import permission as skill_policy
from tools.snapshot.compiler import _export_resource
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from nexent.core.agents.cores.smolagents.agent import NexentAgent
from permission.authorization import grant_storage, rbac, workbench_plan
from permission.authorization.grants import GrantAction, GrantScope, ResourceType
from runtime.agentos.prepared import evaluation as prepared_evaluation, skills as prepared_skills


pytestmark = [pytest.mark.case_id("WB-CONTROLS-D3-001"), pytest.mark.stage("D3")]
ROOT_ID, ROOT_VERSION = 7, 3
NAME = "report"
ACTOR = ServicePrincipal("viewer", "business")
DEFAULT_ID, OVERRIDE_ID = 11, 22
REFERENCE = AgentRunReference(conversation_id=42, run_id="a" * 32)


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    engine = create_engine("sqlite://")
    sources = tmp_path / "sources"
    sources.mkdir()
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS nexent")
            connection.exec_driver_sql(
                "CREATE TABLE nexent.ag_tenant_agent_t (agent_id INT, version_no INT, tenant_id TEXT, "
                "system_key TEXT, agent_origin TEXT, delete_flag TEXT, enabled BOOLEAN)"
            )
            connection.execute(text(
                "INSERT INTO nexent.ag_tenant_agent_t VALUES (7, 3, :owner, 'workbench_main', 'SYSTEM', 'N', true)"
            ), {"owner": ASSET_OWNER_TENANT_ID})
            # PostgreSQL's partial uniqueness indexes are outside this read-path fixture.
            skill_table = SkillInfo.__table__.to_metadata(MetaData())
            skill_table.indexes.clear()
            # Keep PostgreSQL JSONB mappings intact outside this SQLite fixture.
            instance_table = SkillInstance.__table__.to_metadata(MetaData())
            instance_table.c.selected_tool_ids.type = JSON()
            for table in (skill_table, instance_table, SkillToolRelation.__table__,
                          TenantGroupInfo.__table__, ResourceGrant.__table__):
                table.create(connection)
            for skill_id, owner, label in (
                (DEFAULT_ID, ASSET_OWNER_TENANT_ID, "platform"), (OVERRIDE_ID, ACTOR.tenant_id, "tenant"),
            ):
                connection.execute(insert(SkillInfo).values(
                    skill_id=skill_id, tenant_id=owner, skill_name=NAME, skill_description=f"{label} description",
                    source="custom", created_by="other-owner", group_ids="4", ingroup_permission="READ_ONLY",
                    config_schemas=[{"name": "label", "type": "string"}], config_values={"label": f"{label} default"},
                ))
                directory = sources / owner / NAME
                directory.mkdir(parents=True)
                (directory / "SKILL.md").write_text(
                    f"---\nname: {NAME}\ndescription: Fixture\n---\n{label} guide", encoding="utf-8",
                )
                (directory / f"{label}-only.md").write_text(f"{label} reference", encoding="utf-8")
                (directory / "config").mkdir()
                (directory / "config" / "config.yaml").write_text(f"label: {label} default\n", encoding="utf-8")
            # Mount access is a grant of the caller's tenant. The group columns on the skill rows
            # only summarise it for older clients and grant nothing by themselves.
            connection.execute(insert(TenantGroupInfo).values(
                group_id=4, tenant_id=ACTOR.tenant_id, group_name="Report readers", group_path="/4/", delete_flag="N",
            ))
            connection.execute(insert(ResourceGrant).values(
                tenant_id=ACTOR.tenant_id, resource_type=ResourceType.SKILL, resource_id=str(OVERRIDE_ID),
                scope=GrantScope.GROUPS, group_id=4, action=GrantAction.VIEW, delete_flag="N",
            ))
            connection.execute(insert(SkillInstance).values(
                skill_instance_id=1, skill_id=DEFAULT_ID, agent_id=ROOT_ID, version_no=ROOT_VERSION,
                tenant_id=ASSET_OWNER_TENANT_ID, enabled=True, config_values={"label": "published"},
            ))
            connection.commit()

            def read_management_skill(skill_id, owner):
                with Session(connection) as session:
                    skill = session.scalar(select(SkillInfo).where(
                        SkillInfo.skill_id == skill_id, SkillInfo.tenant_id == owner, SkillInfo.delete_flag == "N",
                    ))
                    return {
                        "skill_id": skill.skill_id, "tenant_id": skill.tenant_id,
                        "name": skill.skill_name, "description": skill.skill_description, "source": skill.source,
                        "created_by": skill.created_by, "group_ids": skill.group_ids,
                        "ingroup_permission": skill.ingroup_permission, "config_schemas": skill.config_schemas,
                        "config_values": skill.config_values,
                    } if skill else None

            monkeypatch.setattr(workbench_skill_records, "get_db_session", lambda: Session(connection))
            # The Management mount check opens its own session for the same catalog.
            monkeypatch.setattr(skill_access, "get_db_session", lambda session=None: Session(connection))
            monkeypatch.setattr(workbench_skill_records, "tenant_membership_matches",
                                lambda _, user, tenant: (user, tenant) == (ACTOR.user_id, ACTOR.tenant_id))
            # The caller is an ordinary member of one tenant group; no role holds a full-scope permission.
            monkeypatch.setattr(workbench_skill_records, "get_user_role_by_tenant", lambda *args, **kwargs: ("USER",))
            monkeypatch.setattr(skill_policy, "get_user_role_by_tenant", lambda user_id, tenant_id: "USER")
            monkeypatch.setattr(grant_storage, "query_group_ids_by_user_in_tenant",
                                lambda user_id, tenant_id, **_: [4] if (user_id, tenant_id) == (ACTOR.user_id, ACTOR.tenant_id) else [])
            monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset())
            monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
            monkeypatch.setattr(workbench.skill_db, "get_skill_by_id", read_management_skill)
            monkeypatch.setattr(workbench, "_capture_skill_file_snapshot",
                                lambda name, owner: tuple(capture_skill_files(owner, name).items()))
            monkeypatch.setattr(environment, "CONTAINER_SKILLS_PATH", str(sources))
            monkeypatch.setattr(environment, "JWT_SECRET", "workbench-local-fixture-key")
            yield connection
    finally:
        engine.dispose()
        rmtree(sources)


def _revoke_override_grant(catalog):
    # Only the grant controls access; leave the legacy skill summary unchanged.
    catalog.execute(update(ResourceGrant).where(
        ResourceGrant.tenant_id == ACTOR.tenant_id, ResourceGrant.resource_type == ResourceType.SKILL,
        ResourceGrant.resource_id == str(OVERRIDE_ID),
    ).values(delete_flag="Y"))


def _snapshot(mounts, *, local=False, local_skill_files=None):
    requested_mounts = tuple({"skill_id": skill_id, "config_values": values} for skill_id, values in mounts.items())
    if local:
        config = WorkbenchSessionConfig(mode="generic_chat", skill_mounts=requested_mounts)
        _, plan = workbench_plan.resolve_runtime_workbench_plan(
            config, ACTOR, **({"capture_files": skill_versions.capture_cached_skill_files} if local_skill_files is not None else {}),
        )
        skills = plan.root_skills
    else:
        skills = workbench._resolve_skill_mounts(
            requested_mounts, ACTOR.tenant_id, ({"skill_id": DEFAULT_ID, "config_values": {"label": "published"}},),
            user_id=ACTOR.user_id, published_tenant_id=ASSET_OWNER_TENANT_ID,
        )
    return _export_resource(
        _skill_agent(dict(skills[0].config_values), origin="SYSTEM"), {}, ACTOR.tenant_id, "en", None, {},
        workbench_skills=skills, local_skill_files=local_skill_files,
    ), skills


def _skill_agent(config, *, origin="PERSISTED"):
    metadata = {"agent_id": ROOT_ID, "version_no": ROOT_VERSION, "tenant_id": ACTOR.tenant_id}
    file_params = {"local_skills_dir": environment.CONTAINER_SKILLS_PATH, "authorized_skill_names": [NAME]}
    params = {
        EvaluationSkillTool.SCRIPT: {**file_params, "isolated_skills_root": False},
        EvaluationSkillTool.GUIDE: {**file_params, "isolated_skills_root": False},
        EvaluationSkillTool.CONFIG: {**file_params, "config_overrides": {NAME: config}},
    }
    return AgentConfig(
        agent_id=ROOT_ID, version_no=ROOT_VERSION, origin=origin, name="agent", description="", model_name="fixture",
        tools=[ToolConfig(name=tool.value, class_name=tool.class_name, params=tool_params, source="builtin",
                          usage="builtin", metadata=metadata) for tool, tool_params in params.items()],
    )


def _materialize(snapshot, workspace, **options):
    return prepared_skills.materialize_skill_tools(
        snapshot, ACTOR, workspace, public_reference=REFERENCE, workbench_version=1, **options,
    )


@pytest.fixture
def local_root(monkeypatch):
    monkeypatch.setattr(workbench_plan, "read_published_workbench_main", lambda: {
        "agent_id": ROOT_ID, "version_no": ROOT_VERSION,
    })


@pytest.mark.parametrize(("mounted", "expected_id", "owner", "label", "config"), [
    (False, DEFAULT_ID, ASSET_OWNER_TENANT_ID, "platform", "published"),
    (True, OVERRIDE_ID, ACTOR.tenant_id, "tenant", "runtime"),
])
def test_workbench_skill_snapshot(catalog, monkeypatch, tmp_path, mounted, expected_id, owner, label, config):
    mounts = {OVERRIDE_ID: {"label": "runtime"}} if mounted else {}
    monkeypatch.setattr(prepared_skills, "fetch_workbench_skill_mounts", lambda *_: mounts)
    snapshot, _ = _snapshot(mounts)
    assert [ref.skill_id for ref in snapshot.workbench_skill_refs] == [expected_id]
    workspace = str(tmp_path / "runs" / ACTOR.user_id / REFERENCE.run_id)
    before = {tenant: capture_skill_files(tenant, NAME) for tenant in (ACTOR.tenant_id, ASSET_OWNER_TENANT_ID)}
    try:
        tools, rows = _materialize(snapshot, workspace)
        assert [(row["skill_id"], row["owner_tenant_id"]) for row in rows] == [(expected_id, owner)]
        guide = NexentAgent.create_builtin_tool(None, tools["read_skill_md"])
        assert f"{label} guide" in guide.forward(NAME)
        shadowed = "platform" if mounted else "tenant"
        assert f"{shadowed} guide" not in guide.forward(NAME)
        stage = prepared_skills.skill_stage_path(workspace)
        assert not list(stage.rglob(f"{shadowed}-only.md"))
        reader = NexentAgent.create_builtin_tool(None, tools["read_skill_config"])
        assert json.loads(reader.forward(NAME)) == {"label": config}
    finally:
        prepared_evaluation._remove_skill_files(workspace)
    assert not stage.exists()
    assert before == {tenant: capture_skill_files(tenant, NAME) for tenant in before}


@pytest.mark.parametrize(("local", "change", "status", "code"), [
    (False, "file", 409, "AGENTOS_SKILL_REVISION_MISMATCH"),
    (False, "visibility", 404, "AGENTOS_SKILL_NOT_FOUND"),
    (False, "root", 404, "AGENTOS_SKILL_NOT_FOUND"),
    (False, "unbound_platform", 404, "AGENTOS_SKILL_NOT_FOUND"),
    (True, "config", 409, "AGENTOS_SKILL_REVISION_MISMATCH"),
    (True, "visibility", 404, "AGENTOS_SKILL_NOT_FOUND"),
    (True, "root", 404, "AGENTOS_SKILL_NOT_FOUND"),
    (True, "unbound_platform", 404, "AGENTOS_SKILL_NOT_FOUND"),
])
def test_workbench_skill_snapshot_rejects_changes(catalog, local_root, monkeypatch, tmp_path, local, change, status, code):
    mounts = {OVERRIDE_ID: {}} if change in {"visibility", "config"} else {}
    monkeypatch.setattr(prepared_skills, "fetch_workbench_skill_mounts", lambda *_: mounts)
    snapshot, skills = _snapshot(mounts, local=local)
    if change == "file":
        (tmp_path / "sources" / ASSET_OWNER_TENANT_ID / NAME / "SKILL.md").write_text("drift", encoding="utf-8")
    if change == "config":
        mounts[OVERRIDE_ID] = {"label": "changed"}
    if change == "visibility":
        _revoke_override_grant(catalog)
    if change == "root":
        catalog.execute(text("UPDATE nexent.ag_tenant_agent_t SET delete_flag = 'Y'"))
    if change == "unbound_platform":
        catalog.execute(insert(SkillInfo).values(
            skill_id=33, tenant_id=ASSET_OWNER_TENANT_ID, skill_name="unbound", source="official",
        ))
        mounts[33] = {}
    catalog.commit()
    if change == "unbound_platform":
        assert workbench_skill_records.read_workbench_skill_rows(ROOT_ID, ROOT_VERSION, ACTOR, mounts) == {}
    workspace = str(tmp_path / "runs" / ACTOR.user_id / REFERENCE.run_id)
    try:
        with pytest.raises(HTTPException) as exc:
            _materialize(snapshot, workspace, **({"workbench_skills": skills} if local else {}))
        assert (exc.value.status_code, exc.value.detail["code"]) == (status, code)
    finally:
        prepared_evaluation._remove_skill_files(workspace)


def test_local_workbench_captures_once_and_uses_edits_on_the_next_turn(catalog, local_root, monkeypatch, tmp_path):
    reads = []

    def capture(owner, name):
        reads.append((owner, name))
        return capture_skill_files(owner, name)

    monkeypatch.setattr(workbench_plan, "capture_skill_files", capture)
    monkeypatch.setattr(prepared_skills, "capture_skill_files", capture)
    monkeypatch.setattr(prepared_skills, "fetch_workbench_skill_mounts", lambda *_: {})
    source = tmp_path / "sources" / ASSET_OWNER_TENANT_ID / NAME / "SKILL.md"
    original = source.read_text(encoding="utf-8")
    updated = original.replace("platform guide", "updated guide").replace("description: Fixture", "description: Updated")
    assert updated != original
    revisions = []

    for run, expected in enumerate(("platform guide", "updated guide"), start=1):
        snapshot, skills = _snapshot({}, local=True)
        revisions.append(snapshot.workbench_skill_refs[0].revision)
        if run == 1:
            source.write_text(updated, encoding="utf-8")
            catalog.execute(update(SkillInfo).where(SkillInfo.skill_id == DEFAULT_ID).values(skill_description="Updated"))
            catalog.commit()
        workspace = str(tmp_path / "runs" / ACTOR.user_id / f"local-run-{run}")
        try:
            tools, rows = _materialize(snapshot, workspace, workbench_skills=skills)
            assert [row["skill_id"] for row in rows] == [DEFAULT_ID]
            assert rows[0]["description"] == ("platform description" if run == 1 else "Updated")
            guide = NexentAgent.create_builtin_tool(None, tools["read_skill_md"])
            result = guide.forward(NAME)
            assert expected in result
            if run == 1:
                assert "updated guide" not in result
            assert reads == [(ASSET_OWNER_TENANT_ID, NAME)] * run
            stage = prepared_skills.skill_stage_path(workspace)
        finally:
            prepared_evaluation._remove_skill_files(workspace)
        assert not stage.exists()

    assert revisions[0] != revisions[1]
    assert source.read_text(encoding="utf-8") == updated


@pytest.mark.parametrize("entrypoint", ["workbench", "regular"])
@pytest.mark.parametrize("revoke", [False, True], ids=["authorized", "revoked"])
def test_public_chat_skill_files_are_staged_on_first_use(catalog, local_root, monkeypatch, tmp_path, entrypoint, revoke):
    mounts = {OVERRIDE_ID: {}}
    monkeypatch.setattr(prepared_skills, "fetch_workbench_skill_mounts", lambda *_: mounts)
    monkeypatch.setattr(rdb_client, "get_db_session", lambda: Session(catalog))
    catalog.execute(insert(SkillInstance).values(
        skill_instance_id=2, skill_id=OVERRIDE_ID, agent_id=ROOT_ID, version_no=ROOT_VERSION,
        tenant_id=ACTOR.tenant_id, enabled=True, config_values={"label": "tenant default"},
    ))
    catalog.commit()
    cache = skill_versions.SkillFileVersions()
    monkeypatch.setattr(skill_versions, "_versions", cache)
    cache.capture(ACTOR.tenant_id, NAME)

    def forbidden_read(*_):
        raise AssertionError("Warm preparation must not read source Skill files")

    monkeypatch.setattr(skill_versions, "read_skill_directory", forbidden_read)
    monkeypatch.setattr(prepared_skills, "capture_skill_files", forbidden_read)
    files = {}
    if entrypoint == "workbench":
        snapshot, _ = _snapshot(mounts, local=True, local_skill_files=files)
        scope = {"public_reference": REFERENCE, "workbench_version": 1}
    else:
        snapshot = _export_resource(
            _skill_agent({"label": "tenant default"}), {}, ACTOR.tenant_id, "en", None, {}, local_skill_files=files,
        )
        scope = {"public_reference": REFERENCE}
    workspace = str(tmp_path / "runs" / ACTOR.user_id / REFERENCE.run_id)
    try:
        tools, _ = prepared_skills.materialize_skill_tools(snapshot, ACTOR, workspace, local_skill_files=files, **scope)
        guide_config = tools["read_skill_md"]
        stage = Path(guide_config.params["local_skills_dir"])
        guide = NexentAgent.create_builtin_tool(None, guide_config)
        assert not stage.exists()
        assert "not authorized" in guide.forward("unbound")
        assert not stage.exists()

        if revoke:
            if entrypoint == "workbench":
                _revoke_override_grant(catalog)
            else:
                catalog.execute(update(SkillInstance).where(SkillInstance.skill_instance_id == 2).values(
                    config_values={"label": "changed"},
                ))
            catalog.commit()
            assert "authorized Skill version is no longer available" in guide.forward(NAME)
            assert not stage.exists()
        else:
            assert "tenant guide" in guide.forward(NAME)
            assert (stage / ACTOR.tenant_id / NAME / "SKILL.md").is_file()
            assert not list(stage.rglob("platform-only.md"))
            reader = NexentAgent.create_builtin_tool(None, tools["read_skill_config"])
            assert json.loads(reader.forward(NAME)) == {"label": "tenant default"}
    finally:
        prepared_evaluation._remove_skill_files(workspace)
    assert not stage.exists()
