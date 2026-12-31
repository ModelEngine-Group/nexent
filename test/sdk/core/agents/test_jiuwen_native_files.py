# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Native file creation shares sandbox execution without exposing text internals."""

import json
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from nexent.core.agents.context.models import ContextItemInput, ContextItemType
from nexent.core.agents.contracts.adapter import UnsupportedAgentCoreConfig
from nexent.core.agents.contracts.config import AgentConfig, ModelConfig, ToolConfig
from nexent.core.agents.contracts.run import AgentRunInfo
from nexent.core.agents.cores.jiuwen.adapter import JiuwenAdapter
from nexent.core.agents.cores.jiuwen.messages import resource_view
from nexent.core.agents.cores.jiuwen.protocol import (
    EXECUTION_TOOL,
    NATIVE_EXECUTION_TOOL,
)
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel, SandboxScope
from nexent.core.concurrency import RunCancellationScope
from nexent.core.utils.observer import MessageObserver
from test_jiuwen_model_service import saved_profile as _saved_profile

saved_profile = _saved_profile


@pytest.mark.parametrize("text_mode", [False, True])
@pytest.mark.parametrize("allocated", [False, True])
def test_executor_registration_owns_sandbox_and_keeps_self_out_of_bindings(mocker, text_mode, allocated):
    executor = Mock(_nexent_backend="docker")
    executor_result = SimpleNamespace(output="created.docx", logs="written", is_final_answer=False)
    execute = mocker.patch("nexent.core.agents.sandbox.execution._execute_with_tool_context", return_value=executor_result)
    build = mocker.patch("nexent.core.agents.sandbox.execution.build_python_executor", return_value=executor)
    config = SandboxConfig(level=SandboxLevel.DOCKER)
    adapter = JiuwenAdapter(SimpleNamespace(
        agent_config=SimpleNamespace(name="files", response_mode="chat"),
        tool_call_timeout_seconds=900, sandbox_config=config,
    ))
    adapter.scope = RunCancellationScope()
    adapter.text_protocol = text_mode
    adapter.resources = SimpleNamespace(
        agent=SimpleNamespace(python_executor=executor if allocated else None), _sandbox_executors=[],
    )
    adapter.native_agent = SimpleNamespace(ability_manager=Mock())
    adapter.resource_bridge = SimpleNamespace(bindings=Mock(return_value={"upload_to_s3": Mock()}))
    handler = mocker.patch.object(adapter, "_business_handler", side_effect=lambda name, fn, **kwargs: fn)
    adapter._bind_text_executor()
    build.assert_not_called()
    assert adapter.resources.agent.python_executor is (executor if allocated else None)
    card, _ = adapter.native_agent.ability_manager.add_ability.call_args.args
    assert card.name == (EXECUTION_TOOL if text_mode else NATIVE_EXECUTION_TOOL)
    assert card.input_params["additionalProperties"] is False
    assert card.properties["resilience"]["timeout_s"] == 900
    assert handler.call_args.kwargs["lane"] == "sandbox"
    result = json.loads(handler.call_args.args[1]("print('created.docx')"))
    if allocated:
        build.assert_not_called()
    else:
        assert build.call_args.args[0].failure_policy == "error"
        assert build.call_args.kwargs == {"host_tools_exist": True, "cancellation_scope": adapter.scope}
        assert adapter.resources._sandbox_executors == [executor]
        assert adapter.resources._sandbox_scope == config.scope.value
    execute.assert_called_once_with(executor, "print('created.docx')", trace_execution=True)
    executor.send_tools.assert_called_once_with(adapter.resource_bridge.bindings())
    assert result == {"output": "created.docx", "logs": "written", "is_final_answer": False}
    assert NATIVE_EXECUTION_TOOL not in adapter.visible_tool_names


def test_native_executor_is_model_visible_but_text_internal_entry_is_never_advertised():
    tools = [{"name": name, "parameters": {"type": "object"}}
             for name in (EXECUTION_TOOL, NATIVE_EXECUTION_TOOL, "read_skill_md")]
    view = resource_view("Create a document", tools)
    assert [tool.name for tool in view.tool_definitions] == [NATIVE_EXECUTION_TOOL, "read_skill_md"]


@pytest.mark.parametrize("authorized_skill", [False, True])
@pytest.mark.parametrize("language", ["en", "zh"])
def test_native_guidance_defers_skill_instructions_to_the_authorized_rail(mocker, authorized_skill, language):
    items = [ContextItemInput(id="skill:docx", type=ContextItemType.SKILL,
                              content={"name": "docx", "description": "Create documents"})] if authorized_skill else []
    mocker.patch("nexent.core.agents.orchestration.execution._get_authorized_context_items", return_value=items)
    mocker.patch("nexent.core.agents.orchestration.execution._get_authorized_history", return_value=[])
    info = SimpleNamespace(agent_config=SimpleNamespace(name="files", instructions="Write files",
                                                       description="", response_mode="chat"), parallel_child_mode=None,
                           observer=SimpleNamespace(lang=language))
    adapter = JiuwenAdapter(info)
    prompt = adapter._compile_context()
    assert "final_answer" not in prompt.lower()
    assert "nexent_execute_python" in prompt
    assert "read_skill_md" not in prompt and "run_skill_script" not in prompt
    assert "upload_to_s3" not in prompt and "reference_mark" not in prompt
    assert "`json`" in prompt or "Python" in prompt


@pytest.mark.parametrize("language", ["en", "cn"])
def test_skill_rail_uses_registered_tool_names(language, tmp_path):
    from openjiuwen.core.single_agent.skills.skill_manager import Skill
    from nexent.core.agents.cores.jiuwen.skills import NexentSkillRail

    rail = NexentSkillRail([str(tmp_path)], ["docx"], skill_tools={
        "skill_read": "read_guide", "skill_script": "run_skill_script",
    })
    rail.system_prompt_builder = SimpleNamespace(language=language)
    section = rail._build_skills_section([Skill(name="docx", description="Create documents", directory=tmp_path)])
    prompt = section.content[language]
    assert "read_guide" in prompt and "run_skill_script" in prompt
    assert "skill_tool" not in prompt and "read_skill_config" not in prompt
    assert prompt.count("Create documents") == 1
    assert rail._build_skills_section([]) is None


@pytest.mark.asyncio
async def test_native_skill_prompt_uses_authorized_catalog_without_discovery(tmp_path, monkeypatch):
    adapter = JiuwenAdapter(SimpleNamespace(agent_config=SimpleNamespace(name="files", response_mode="chat")))
    adapter.tool_configs = [SimpleNamespace(
        class_name="ReadSkillMdTool", name="read_skill_md",
        params={"local_skills_dir": str(tmp_path / "not-staged"), "authorized_skill_names": ["notes"]},
        metadata={"tenant_id": "tenant", "skill_descriptions": {"notes": "Read notes", "hidden": "Forbidden"}},
    )]
    adapter.visible_tool_names = {"read_skill_md"}
    (rail,) = adapter._skill_rails()
    rail.system_prompt_builder = SimpleNamespace(language="en")

    def forbid_discovery(*_):
        pytest.fail("The Skill prompt must not discover unstaged files")

    monkeypatch.setattr(rail, "_discover_skill_dirs", forbid_discovery)
    await rail.refresh_skill_prompt(None)
    await rail._refresh_skill_prompt_if_changed(None)
    prompt = rail._build_skills_section().content["en"]
    assert "Read notes" in prompt
    assert "Forbidden" not in prompt
    assert not (tmp_path / "not-staged").exists()


@pytest.mark.parametrize("duty", ["Follow the document workflow", "## Duty\nFollow the document workflow",
                                  "Keep the original document intact"])
def test_context_preserves_business_duty_without_repeating_instructions(duty):
    instruction = "Follow the document workflow"
    info = AgentRunInfo(query="Create a document", observer=MessageObserver(lang="en"), stop_event=Event(),
                        tenant_id="tenant", model_config_list=[], agent_config=AgentConfig(
                            name="files", description="Fixture", model_name="model", tools=[],
                            instructions=instruction, context_items=[ContextItemInput(
                                id="system:duty", type=ContextItemType.SYSTEM, content={"text": duty})]))

    prompt = JiuwenAdapter(info)._compile_context()

    assert duty in prompt
    assert prompt.count(instruction) == 1
    assert info.agent_config.instructions == instruction
    assert info.agent_config.context_items[0].content == {"text": duty}


@pytest.mark.parametrize("level", [SandboxLevel.DOCKER, SandboxLevel.KUBERNETES])
@pytest.mark.parametrize("has_workspace", [True, False], ids=["workspace", "no-workspace"])
def test_isolated_executor_guidance_depends_on_run_workspace(level, has_workspace, tmp_path):
    from nexent.core.agents.cores.jiuwen.prompt import executor_guidance
    from nexent.core.prompts import load_prompt

    workspace = str(tmp_path / "run") if has_workspace else None
    prompt = executor_guidance("en", SandboxConfig(level=level, scope=SandboxScope.SYSTEM), workspace=workspace)

    expected = load_prompt("en", "agent/execution_environment")["sandbox_workspace_guidance"]
    assert prompt == (expected if has_workspace else "")
    assert "Python Code Execution Boundary" not in prompt


def test_ordinary_prompt_selects_actual_executor_and_visible_tool_policies(saved_profile):
    from smolagents.local_python_executor import BASE_BUILTIN_MODULES

    info = AgentRunInfo(query="Find a document", observer=MessageObserver(lang="en"), stop_event=Event(),
        tenant_id="tenant", agent_config=AgentConfig(name="fixture", description="Description", model_name="model", tools=[]),
        model_config_list=[ModelConfig(cite_name="model", model_name=saved_profile.identity.request_model_id,
            url=saved_profile.connection.base_url, resolved_profile=saved_profile)],
        sandbox_config=SandboxConfig(level=SandboxLevel.LOCAL,
                                     extra_kwargs={"additional_authorized_imports": ["audit_fixture"]}))
    adapter = JiuwenAdapter(info)
    adapter.validate()
    prompt = adapter._compile_context()
    expected = ", ".join(f"`{name}`" for name in sorted(set(BASE_BUILTIN_MODULES) | {"audit_fixture"}))
    assert expected in prompt
    assert "## Available Resources" not in prompt and "reference_mark" not in prompt
    assert "upload_to_s3" not in prompt and "download_from_s3" not in prompt
    assert "parallel_executor" not in prompt

    adapter.tool_configs = [ToolConfig(name="upload", class_name="UploadToS3Tool", source="builtin"),
                            ToolConfig(name="download", class_name="DownloadFromS3Tool", source="builtin"),
                            ToolConfig(name="knowledge", class_name="KnowledgeBaseSearchTool", source="local")]
    adapter.visible_tool_names = {"upload", "download", "knowledge"}
    prompt = adapter._compile_context()
    assert "with upload" in prompt and "reference_mark" in prompt and "s3://" in prompt
    assert "Use download only" in prompt
    assert expected in prompt


@pytest.mark.parametrize("reserved", [EXECUTION_TOOL, NATIVE_EXECUTION_TOOL])
def test_saved_tool_cannot_replace_runtime_owned_execution_entry(saved_profile, reserved):
    info = AgentRunInfo(query="Create a file", observer=MessageObserver(lang="en"), stop_event=Event(),
        tenant_id="tenant", agent_config=AgentConfig(name="files", description="Fixture", model_name="model",
            tools=[ToolConfig(name=reserved, class_name="Fake", source="builtin")]),
        model_config_list=[ModelConfig(cite_name="model", model_name=saved_profile.identity.request_model_id,
            url=saved_profile.connection.base_url, resolved_profile=saved_profile)])
    with pytest.raises(UnsupportedAgentCoreConfig, match="Reserved"):
        JiuwenAdapter(info).validate()


@pytest.mark.parametrize("class_name", ["ReadSkillMdTool", "ReadSkillConfigTool", "RunSkillScriptTool"])
@pytest.mark.parametrize("authorized", [None, [], ["docx"]])
def test_native_skill_rail_requires_explicit_snapshot_for_every_skill_tool(class_name, authorized, tmp_path, mocker):
    adapter = JiuwenAdapter(SimpleNamespace(agent_config=SimpleNamespace(name="files", response_mode="chat")))
    preload = mocker.patch("nexent.core.agents.cores.jiuwen.adapter.import_module")
    params = {"local_skills_dir": str(tmp_path)}
    if authorized is not None:
        params["authorized_skill_names"] = authorized
    adapter.tool_configs = [SimpleNamespace(class_name=class_name, name=class_name, params=params)]
    adapter.visible_tool_names = {class_name}
    if authorized is None:
        with pytest.raises(UnsupportedAgentCoreConfig, match="explicit authorized"):
            adapter._skill_rails()
    else:
        rails = adapter._skill_rails()
        assert len(rails) == bool(authorized)
        if rails:
            assert rails[0]._names == frozenset({"docx"})
            preload.assert_called_once_with("nexent.skills")
    if not authorized:
        preload.assert_not_called()


def test_hidden_skill_tools_do_not_extend_prompt_authorization(tmp_path):
    adapter = JiuwenAdapter(SimpleNamespace(agent_config=SimpleNamespace(name="files", response_mode="chat")))
    visible_root, hidden_root = tmp_path / "visible", tmp_path / "hidden"
    visible_root.mkdir()
    hidden_root.mkdir()
    adapter.tool_configs = [
        ToolConfig(name="read_guide", class_name="ReadSkillMdTool", source="builtin", params={
            "local_skills_dir": str(visible_root), "authorized_skill_names": ["docx"]}),
        ToolConfig(name="hidden_script", class_name="RunSkillScriptTool", source="builtin", params={
            "local_skills_dir": str(hidden_root), "authorized_skill_names": ["private"]}),
    ]
    adapter.visible_tool_names = {"read_guide"}

    (rail,) = adapter._skill_rails()

    assert rail._roots == (visible_root.resolve(),)
    assert rail._names == frozenset({"docx"})
    assert rail._skill_tools == {"skill_read": "read_guide"}
    adapter.visible_tool_names.clear()
    assert adapter._skill_rails() == []
