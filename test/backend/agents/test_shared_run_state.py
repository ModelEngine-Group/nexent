# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise task ownership through Runtime materialization without any command grants."""

from unittest.mock import Mock

import pytest
from nexent.core.agents.contracts.config import AgentConfig
from nexent.core.agents.orchestration.children import child_run_info
from nexent.core.agents.sandbox.config import (
    SandboxConfig,
    SandboxLevel,
    SandboxScope,
    ShellPolicy,
)
from nexent.core.concurrency import RunCancellationScope
from runtime.adapters.nexent.factory import materialize_run

from infrastructure.workspace_paths import create_run_workspace

RUN = "a" * 32


def make_run(root, *, config, run_id=RUN):
    config.auto_sync_outputs = False
    return materialize_run(
        agent_config=AgentConfig(name="agent", description="Agent", model_name="model", tools=[]),
        query="", model_config_list=[], user_id="user", tenant_id="tenant",
        workspace_path=create_run_workspace("user", run_id, workspace_root=root),
        workspace_root=root, workspace_run_id=run_id, sandbox_config=config,
    )


def test_interrupted_ordinary_skill_retains_only_its_root_and_skips_publication(tmp_path):
    from nexent.core.agents.resources.provider import AgentResources
    from nexent.core.tools.run_skill_script_tool import RunSkillScriptTool

    config = SandboxConfig(level=SandboxLevel.DOCKER, scope=SandboxScope.SYSTEM, workspace_mode="bind",
                           container_workspace_root="/mnt/nexent/workdir", shell_policy=ShellPolicy.DISABLED)
    info = make_run(tmp_path, config=config)
    artifact = tmp_path / "user" / RUN / "outputs" / "partial"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(b"unfinished")
    resources = AgentResources(info.observer, [], info.stop_event, sandbox_config=info.sandbox_config,
                               workspace_path=info.workspace_path, workspace_run_id=info.workspace_run_id)
    resources.core_run_info = info
    resources._get_sandbox_script_runner = Mock(return_value=Mock(side_effect=ConnectionError("lost")))
    resources._finalize_file_workspace = Mock()
    resources._cleanup_sandbox = Mock()
    resources._sandbox_containers = Mock(return_value=[])
    skill = RunSkillScriptTool()
    resources._bind_sandbox_skill_scripts([skill], facts=Mock())
    with info.sandbox_config.task_state.reserve(), pytest.raises(RuntimeError):
        skill.execution_backend(script_path="busy.py")
    resources._get_sandbox_script_runner.assert_not_called()
    with pytest.raises(ConnectionError):
        skill.execution_backend(script_path="lost.py")
    resources.close()
    resources._finalize_file_workspace.assert_not_called()
    assert info._retain_workspace and artifact.read_bytes() == b"unfinished"


def test_ordinary_shared_task_owns_one_reservation_without_command_grant(tmp_path):
    config = SandboxConfig(level=SandboxLevel.DOCKER, scope=SandboxScope.SYSTEM, workspace_mode="bind",
                           container_workspace_root="/mnt/nexent/workdir", shell_policy=ShellPolicy.DISABLED)
    parent = make_run(tmp_path, config=config)
    other = make_run(tmp_path, config=config, run_id="b" * 32)
    child = child_run_info(parent, parent.agent_config, RunCancellationScope())
    state = parent.sandbox_config.task_state
    assert child.sandbox_config.task_state is state and child.workspace_run_id is None
    with state.reserve(), state.reserve(), pytest.raises(RuntimeError), state.exclusive():
        pytest.fail("A writer cannot overlap reads")
    state.pin_generation("first")
    with pytest.raises(RuntimeError):
        state.pin_generation("replacement")
    with pytest.raises(ConnectionError), state.exclusive():
        raise ConnectionError("lost")
    with pytest.raises(RuntimeError), state.reserve():
        pytest.fail("Unconfirmed work must remain frozen")
    with other.sandbox_config.task_state.exclusive():
        assert parent._retain_workspace and not other._retain_workspace
    other.user_id = "different"
    with pytest.raises(PermissionError):
        other.sandbox_config.task_verifier(Mock())
