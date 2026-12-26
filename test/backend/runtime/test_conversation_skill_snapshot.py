# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Check that a local conversation carries pinned Skill files only in memory."""

import pytest

from agentos.protocol import EvaluationSkillTool, PreparedAgentRun, PreparedConversationScope, RunModelBinding
from contracts.constants import environment
from nexent.core.agents.contracts.config import AgentConfig, ToolConfig
from permission.authorization.workbench_plan import ResolvedSkillMount
from tools.skill.versions import LocalSkillFiles
from tools.snapshot import compiler


@pytest.mark.parametrize("entrypoint", ["regular", "workbench"])
def test_local_compilation_keeps_owner_and_files_out_of_the_wire_snapshot(mocker, monkeypatch, tmp_path, entrypoint):
    workbench = entrypoint == "workbench"
    tenant = "tenant-a"
    owner = "platform" if workbench else tenant
    files = {"SKILL.md": b"private-guide-body"}
    description = "Read notes"
    config = {"format": "private-config-value"}
    monkeypatch.setattr(environment, "CONTAINER_SKILLS_PATH", str(tmp_path))
    monkeypatch.setattr(environment, "JWT_SECRET", "skill-test-key")
    cached = mocker.patch.object(compiler, "capture_cached_skill_files", return_value=files)
    direct = mocker.patch.object(compiler, "capture_skill_files", return_value=files)
    bound = mocker.patch.object(compiler, "read_bound_skills", return_value=[
        {"instance_id": 23, "name": "notes", "description": description, "config": config},
    ])
    mocker.patch.object(compiler, "read_workbench_derived_tools", return_value=[])
    mocker.patch.object(
        compiler, "export_model_binding", return_value=RunModelBinding(model_id=11, alias="demo", revision="rev"),
    )
    metadata = {"agent_id": 7, "tenant_id": tenant, "version_no": 2}
    params = {"local_skills_dir": str(tmp_path), "authorized_skill_names": ["notes"]}
    tools = [
        ToolConfig(
            class_name=tool.class_name, name=tool.value, source="builtin", usage="builtin", metadata=metadata,
            params={
                **params,
                **({"config_overrides": {"notes": config}} if tool is EvaluationSkillTool.CONFIG
                   else {"isolated_skills_root": False}),
            },
        )
        for tool in EvaluationSkillTool
    ]
    agent = AgentConfig(
        agent_id=7, version_no=2, origin="SYSTEM" if workbench else "PERSISTED",
        name="Chat", description="", model_name="demo", tools=tools,
    )
    scope = PreparedConversationScope(
        conversation_id=42, run_id="a" * 32, workbench_config_version=3 if workbench else None,
    )
    mounted = (
        ResolvedSkillMount(53, "notes", description, (), config, files=tuple(files.items()), owner_tenant_id=owner),
    ) if workbench else ()
    options = dict(
        tenant_id=tenant, conversation_id=42, language="en", prepared_conversation=scope, workbench_skills=mounted,
    )

    local = compiler.compile_snapshot(agent, [], "hello", [], local_skill_versions=True, **options)
    if workbench:
        bound.assert_not_called()
        cached.assert_not_called()
        (ref,) = local.resource.workbench_skill_refs
        assert ref.skill_id == 53
    else:
        bound.assert_called_once_with(7, 2, tenant)
        cached.assert_called_once_with(tenant, "notes")
        (ref,) = local.resource.skill_refs
        assert ref.instance_id == 23
    direct.assert_not_called()
    assert isinstance(local, compiler.LocalPreparedAgentRun)
    assert local._skill_files == {ref.revision: LocalSkillFiles(owner, description, tuple(files.items()))}

    portable = compiler.compile_snapshot(agent, [], "hello", [], **options)
    if not workbench:
        direct.assert_called_once_with(tenant, "notes")
    encoded = local.model_dump_json()
    assert "private-guide-body" not in encoded
    assert "private-config-value" not in encoded
    assert "_skill_files" not in encoded
    assert PreparedAgentRun.model_validate_json(encoded) == portable
