# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Run-owned Skill dispatch fails closed without a protected backend."""

from concurrent.futures import CancelledError
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from nexent.core.agents.contracts.config import ToolConfig
from nexent.core.agents.resources.provider import AgentResources
from nexent.core.agents.sandbox import execution as sandbox
from nexent.core.utils.observer import MessageObserver


def test_unbound_agent_skill_stops_before_loaded_manager_can_execute(mocker):
    resources = AgentResources(MessageObserver(), [], Event())
    tool = resources.create_tool(ToolConfig(
        class_name="RunSkillScriptTool", name="run_skill_script", source="builtin",
        params={"authorized_skill_names": ["fixture"]},
    ))
    load_manager = mocker.patch.object(tool, "_get_skill_manager")
    with pytest.raises(PermissionError, match="authorized sandbox execution backend"):
        tool.execute("fixture", "sample.py", raise_execution_errors=True)
    load_manager.assert_not_called()


def docker_runner(validate):
    api = Mock()
    api.exec_create.return_value = {"Id": "owned-exec"}
    owner = SimpleNamespace(
        _nexent_backend="docker",
        container=SimpleNamespace(id="owned-container", client=SimpleNamespace(api=api)),
    )
    release = Mock()
    lease = sandbox.SandboxEnvironmentLease(owner, ("owned-container", "started"), validate, release, None)
    return sandbox.SandboxSkillScriptRunner(owner, environment_lease=lease), api, lease, release


def test_docker_cancellation_after_exec_create_never_starts_the_process():
    runner, api, lease, release = docker_runner(Mock(side_effect=[None, CancelledError("cancelled")]))
    with pytest.raises(CancelledError):
        runner._run_script_process(["true"], user="sandbox")
    api.exec_create.assert_called_once_with("owned-container", ["true"], user="sandbox")
    api.exec_start.assert_not_called()
    lease.close()
    release.assert_called_once_with(lease)


def test_docker_script_disconnect_retains_reference_until_exit_is_observed(mocker):
    runner, api, lease, release = docker_runner(Mock())
    api.exec_start.side_effect = OSError("output stream disconnected")

    def close_in_flight(_interval):
        lease.close()
        release.assert_not_called()

    api.exec_inspect.side_effect = [
        {"Running": True, "ExitCode": None},
        {"Running": False, "ExitCode": 0},
    ]
    mocker.patch.object(sandbox.time, "sleep", side_effect=close_in_flight)
    with pytest.raises(OSError, match="output stream disconnected"):
        runner._run_script_process(["true"], user="sandbox", demux=True)

    assert api.exec_inspect.call_args_list == [mocker.call("owned-exec"), mocker.call("owned-exec")]
    release.assert_called_once_with(lease)
