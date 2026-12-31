# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the private first-use callback through each registered SDK Skill tool."""

import json
from types import SimpleNamespace

import pytest

from nexent.core.agents.contracts.config import ToolConfig
from nexent.core.agents.cores.jiuwen.skills import NexentSkillRail
from nexent.core.agents.cores.smolagents.agent import NexentAgent


@pytest.mark.parametrize(("class_name", "name"), [
    ("ReadSkillMdTool", "read_skill_md"),
    ("ReadSkillConfigTool", "read_skill_config"),
    ("RunSkillScriptTool", "run_skill_script"),
])
def test_registered_tool_defers_staging_and_checks_access_on_every_call(tmp_path, mocker, class_name, name):
    staged = tmp_path / "staged"
    skill = staged / "tenant" / "notes"
    config = ToolConfig(
        class_name=class_name, name=name, source="builtin",
        metadata={"tenant_id": "tenant", "agent_id": 7, "version_no": 2},
        params={
            "local_skills_dir": str(staged), "authorized_skill_names": ["notes"], "isolated_skills_root": True,
            **({"config_overrides": {"notes": {"format": "json"}}} if name == "read_skill_config" else {}),
        },
    )

    def write_skill(selected):
        assert selected == "notes"
        (skill / "config").mkdir(parents=True)
        (skill / "scripts").mkdir()
        (skill / "SKILL.md").write_text("---\nname: notes\ndescription: Notes\n---\nPinned guide", encoding="utf-8")
        (skill / "config" / "config.yaml").write_text("format: text\nlimit: 2", encoding="utf-8")
        (skill / "scripts" / "example.py").write_text("print('pinned')", encoding="utf-8")

    prepare = mocker.Mock(side_effect=write_skill)
    config._prepare_skill = prepare
    tool = NexentAgent.create_builtin_tool(SimpleNamespace(observer=None), config)
    args = ()
    backend = mocker.Mock()
    if name == "run_skill_script":
        args = ("scripts/example.py",)

        def execute_script(**invocation):
            assert invocation["skill_name"] == "notes"
            assert invocation["script_path"] == args[0]
            assert (skill / args[0]).read_text(encoding="utf-8") == "print('pinned')"
            return "script output"

        backend.side_effect = execute_script
        tool.bind_execution_backend(backend)

    prepare.assert_not_called()
    assert not staged.exists()
    assert any(message in tool.forward("hidden", *args).lower() for message in ("not enabled", "not authorized"))
    prepare.assert_not_called()
    backend.assert_not_called()

    output = tool.forward("notes", *args)
    prepare.assert_called_once_with("notes")
    if name == "read_skill_config":
        assert json.loads(output) == {"format": "json", "limit": 2}
    elif name == "read_skill_md":
        assert "Pinned guide" in output
    else:
        assert "script output" in output
        backend.assert_called_once()

    prepare.reset_mock(side_effect=True)
    prepare.side_effect = PermissionError("The authorized Skill version is no longer available")
    backend.reset_mock()
    assert "no longer available" in tool.forward("notes", *args)
    prepare.assert_called_once_with("notes")
    backend.assert_not_called()


@pytest.mark.asyncio
async def test_jiuwen_discovers_authorized_guides_when_no_catalog_is_supplied(tmp_path):
    for name, description in [("notes", "Read notes"), ("hidden", "Private guide")]:
        root = tmp_path / name
        root.mkdir()
        (root / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\nGuide", encoding="utf-8")
    rail = NexentSkillRail([str(tmp_path)], ["notes"])
    rail.system_prompt_builder = SimpleNamespace(language="en")

    await rail.refresh_skill_prompt(None)
    signature = rail._build_skills_snapshot_signature()
    await rail._refresh_skill_prompt_if_changed(None)

    assert signature
    assert [skill.name for skill in rail.skills] == ["notes"]
    prompt = rail._build_skills_section().content["en"]
    assert "Read notes" in prompt
    assert "Private guide" not in prompt
