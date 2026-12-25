# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify admission and first use of Runtime-owned Skill file versions."""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from agentos.identity import ServicePrincipal
from agentos.protocol import AgentRunReference, EvaluationSkillTool, ToolBinding, WorkbenchSkillBinding
from contracts.constants import environment
from contracts.errors.exceptions import ValidationError
from runtime.agentos.prepared import skills
from tools.skill.execution import skill_execution_revision
from tools.skill.versions import LocalSkillFiles


@pytest.fixture(autouse=True)
def skill_signing_key(monkeypatch):
    monkeypatch.setattr(environment, "JWT_SECRET", "skill-test-key")


def test_stage_root_must_be_outside_the_workspace(tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    workspace = str(runs / "user" / "run")
    monkeypatch.setattr(skills, "_stage_directory", SimpleNamespace(name=str(runs / "staged")))

    assert skills.skill_stage_path(workspace) is None
    with pytest.raises(ValueError, match="outside the run workspace root"):
        skills.skill_stage_path(workspace, create=True)


@pytest.fixture
def workbench_skills(mocker, tmp_path):
    actor = ServicePrincipal("user-a", "tenant-a")
    workspace = tmp_path / "runs" / actor.user_id / ("a" * 32)
    stage = tmp_path / "stage"
    mocker.patch.object(skills, "skill_stage_path", return_value=stage)
    read_source = mocker.patch.object(skills, "capture_skill_files")
    mounts = {53: {}, 54: {}}
    fetch = mocker.patch.object(skills, "fetch_workbench_skill_mounts", return_value=mounts)
    rows, refs, pinned = {}, [], {}
    for skill_id, name in [(53, "notes"), (54, "reports")]:
        owner = "platform"
        description = name.title()
        files = {"SKILL.md": name.encode(), "scripts/example.py": b"print('example')"}
        row = {"skill_id": skill_id, "name": name, "description": description, "config": {}}
        revision = skill_execution_revision(actor.tenant_id, 7, 2, row, files)
        refs.append(WorkbenchSkillBinding(skill_id=skill_id, revision=revision))
        pinned[revision] = LocalSkillFiles(owner, description, tuple(files.items()))
        rows[skill_id] = {**row, "owner_tenant_id": owner, "description": "New catalog description"}
    read = mocker.patch.object(skills, "read_workbench_skill_rows", side_effect=lambda *_: deepcopy(rows))
    resource = SimpleNamespace(
        agent_id=7, version_no=2, origin="SYSTEM", evaluation_options=None, skill_refs=[],
        workbench_skill_refs=refs, tools=[ToolBinding(tool_id=tool.value, version="1") for tool in EvaluationSkillTool],
    )
    reference = AgentRunReference(conversation_id=42, run_id=workspace.name)

    def materialize():
        return skills.materialize_skill_tools(
            resource, actor, str(workspace), public_reference=reference, workbench_version=3,
            local_skill_files=pinned,
        )

    return SimpleNamespace(
        actor=actor, rows=rows, refs=refs, stage=stage, pinned=pinned, mounts=mounts,
        fetch=fetch, read=read, read_source=read_source, materialize=materialize,
    )


def test_first_use_stages_only_the_requested_version_and_rechecks_the_mount(workbench_skills, mocker):
    data = workbench_skills
    stage_skill = mocker.patch.object(skills, "_stage_skill", wraps=skills._stage_skill)
    tools, metadata = data.materialize()
    guide, config = tools[EvaluationSkillTool.GUIDE], tools[EvaluationSkillTool.CONFIG]
    root = Path(guide.params["local_skills_dir"]) / data.actor.tenant_id
    assert guide.metadata["skill_descriptions"] == {"notes": "Notes", "reports": "Reports"}
    assert [row["description"] for row in metadata] == ["Notes", "Reports"]
    assert not data.stage.exists()
    stage_skill.assert_not_called()

    with pytest.raises(PermissionError, match="not authorized"):
        guide._prepare_skill("unknown")
    assert data.read.call_count == 1
    guide._prepare_skill("notes")
    assert (root / "notes" / "SKILL.md").read_bytes() == b"notes"
    assert (root / "notes" / "scripts" / "example.py").read_bytes() == b"print('example')"
    assert not (root / "reports").exists()

    config._prepare_skill("notes")
    stage_skill.assert_called_once()
    assert data.read.call_count == 3
    lookup, actor = data.fetch.call_args.args
    assert lookup.model_dump() == {
        "conversation_id": 42, "run_id": "a" * 32, "workbench_version": 3, "agent_id": 7, "agent_version": 2,
    }
    assert actor == data.actor
    data.read.assert_called_with(7, 2, data.actor, data.mounts, {53, 54})

    del data.rows[53]
    with pytest.raises(PermissionError, match="no longer available"):
        config._prepare_skill("notes")
    assert data.read.call_count == 4
    stage_skill.assert_called_once()
    data.read_source.assert_not_called()


@pytest.mark.parametrize("change", ["missing_capture", "owner_changed"])
def test_admission_rejects_an_unavailable_pinned_version(workbench_skills, change):
    data = workbench_skills
    if change == "missing_capture":
        del data.pinned[data.refs[0].revision]
    else:
        data.rows[53]["owner_tenant_id"] = "new-owner"

    with pytest.raises(HTTPException) as error:
        data.materialize()

    assert error.value.status_code == 409
    assert error.value.detail == {"code": "AGENTOS_SKILL_REVISION_MISMATCH"}
    assert not data.stage.exists()
    data.read_source.assert_not_called()


@pytest.mark.parametrize("change", ["config", "mount", "database"])
def test_first_use_denies_changed_or_unavailable_bindings(workbench_skills, change):
    data = workbench_skills
    tools, _ = data.materialize()
    if change == "config":
        data.rows[53]["config"] = {"access": False}
    elif change == "mount":
        data.fetch.side_effect = ValueError("Mount grant expired")
    else:
        data.read.side_effect = SQLAlchemyError("Catalog unavailable")

    with pytest.raises(PermissionError, match="no longer available"):
        tools[EvaluationSkillTool.GUIDE]._prepare_skill("notes")

    assert not data.stage.exists()


def test_interrupted_staging_publishes_nothing_and_can_retry(workbench_skills, monkeypatch):
    data = workbench_skills
    tools, _ = data.materialize()
    guide = tools[EvaluationSkillTool.GUIDE]
    root = Path(guide.params["local_skills_dir"]) / data.actor.tenant_id
    write = Path.write_bytes

    def fail_second_file(path, content):
        if path.name == "example.py":
            raise OSError("Write interrupted")
        return write(path, content)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", fail_second_file)
        with pytest.raises(PermissionError, match="no longer available"):
            guide._prepare_skill("notes")
    assert list(root.iterdir()) == []

    guide._prepare_skill("notes")
    assert (root / "notes" / "SKILL.md").read_bytes() == b"notes"


def test_shared_tool_revision_is_rechecked_on_first_use(mocker, tmp_path):
    actor = ServicePrincipal("user-a", "tenant-a")
    row = {"instance_id": 23, "name": "notes", "description": "Notes", "config": {}, "uses_shared_tool_config": True}
    files = {"SKILL.md": b"notes"}
    revision = skill_execution_revision(actor.tenant_id, 7, 2, row, files)
    resource = SimpleNamespace(
        agent_id=7, version_no=2, evaluation_options=None, workbench_skill_refs=[],
        skill_refs=[SimpleNamespace(instance_id=23, revision=revision)],
        tools=[ToolBinding(tool_id=tool.value, version="1") for tool in EvaluationSkillTool],
    )
    mocker.patch.object(skills, "read_bound_skills", return_value=[row])
    validate = mocker.patch.object(skills, "read_runtime_tool_records", side_effect=[None, ValidationError("Changed")])
    stage = tmp_path / "stage"
    mocker.patch.object(skills, "skill_stage_path", return_value=stage)
    tools, _ = skills.materialize_skill_tools(
        resource, actor, str(tmp_path / "workspace"),
        local_skill_files={revision: LocalSkillFiles(actor.tenant_id, "Notes", tuple(files.items()))},
    )

    with pytest.raises(PermissionError, match="no longer available") as error:
        tools[EvaluationSkillTool.CONFIG]._prepare_skill("notes")

    assert error.value.__cause__.detail == {"code": "AGENTOS_SKILL_TOOL_REVISION_MISMATCH"}
    assert validate.call_count == 2
    validate.assert_called_with(7, actor.tenant_id, version_no=2)
    assert not stage.exists()
