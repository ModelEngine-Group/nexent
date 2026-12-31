# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise task ownership through Runtime materialization without any command grants."""

import os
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

from runtime.execution.workspace_paths import create_run_workspace

RUN = "a" * 32


@pytest.fixture
def task_root(tmp_path, monkeypatch):
    # Unprivileged CI can exercise run ownership but cannot provision root-owned bind mounts.
    if os.name == "posix" and os.geteuid() != 0:
        from runtime.sandbox import workspace as sandbox_workspace

        prepare = Mock()
        monkeypatch.setattr(sandbox_workspace, "prepare_docker_task", prepare)
        yield tmp_path
        assert prepare.called
    else:
        yield tmp_path


@pytest.mark.skipif(os.name != "posix", reason="Docker bind ownership requires POSIX permissions")
def test_docker_workspace_rejects_writable_ancestor(tmp_path):
    from runtime.sandbox.workspace import prepare_docker_task

    root = tmp_path / "unsafe"
    root.mkdir()
    root.chmod(0o777)
    run = root / "user" / RUN
    with pytest.raises(PermissionError, match="Unprotected Docker task workspace"):
        prepare_docker_task(run, 1000)
    assert not run.exists()


def make_run(root, *, config, run_id=RUN, command_access=None):
    config.auto_sync_outputs = False
    return materialize_run(
        agent_config=AgentConfig(name="agent", description="Agent", model_name="model", tools=[]),
        query="", model_config_list=[], user_id="user", tenant_id="tenant",
        workspace_path=create_run_workspace("user", run_id, workspace_root=root),
        workspace_root=root, workspace_run_id=run_id, sandbox_config=config, command_access=command_access,
    )


def test_interrupted_ordinary_skill_retains_only_its_root_and_skips_publication(task_root):
    from nexent.core.agents.resources.provider import AgentResources
    from nexent.core.tools.run_skill_script_tool import RunSkillScriptTool

    config = SandboxConfig(level=SandboxLevel.DOCKER, scope=SandboxScope.SYSTEM, workspace_mode="bind",
                           container_workspace_root="/mnt/nexent/workdir", shell_policy=ShellPolicy.DISABLED)
    info = make_run(task_root, config=config)
    artifact = task_root / "user" / RUN / "outputs" / "partial"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(b"unfinished")
    resources = AgentResources(info.observer, [], info.stop_event, sandbox_config=info.sandbox_config,
                               workspace_path=info.workspace_path, workspace_run_id=info.workspace_run_id)
    resources.core_run_info = info
    resources._get_sandbox_script_runner = Mock(return_value=Mock(side_effect=ConnectionError("lost")))
    resources._finalize_file_workspace = Mock()
    runner = resources._get_sandbox_script_runner.return_value
    runner.execution_pending = True
    resources._sandbox_skill_runners.append(runner)
    transport = resources._sandbox_script_environment = Mock()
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
    runner.cleanup.assert_not_called()
    transport.close.assert_called_once_with()
    assert info._retain_workspace and artifact.read_bytes() == b"unfinished"


@pytest.mark.parametrize("command_access", [None, Mock()])
def test_sibling_kernel_reservations_follow_command_grant(task_root, command_access):
    config = SandboxConfig(level=SandboxLevel.DOCKER, scope=SandboxScope.SYSTEM, workspace_mode="bind",
                           container_workspace_root="/mnt/nexent/workdir")
    parent = make_run(task_root, config=config, command_access=command_access)
    child = child_run_info(parent, parent.agent_config, RunCancellationScope())
    state = parent.sandbox_config.task_state
    state.pin_generation("first")
    with state.reserve_python("left"):
        sibling = child.sandbox_config.task_state.reserve_python("right")
        if command_access is None:
            with sibling, pytest.raises(RuntimeError), state.exclusive():
                pytest.fail("A skill cannot overlap active kernels")
        else:
            with pytest.raises(RuntimeError), sibling:
                pytest.fail("Command-enabled workspaces require exclusive Python")


def test_ordinary_shared_task_owns_one_reservation_without_command_grant(task_root):
    config = SandboxConfig(level=SandboxLevel.DOCKER, scope=SandboxScope.SYSTEM, workspace_mode="bind",
                           container_workspace_root="/mnt/nexent/workdir", shell_policy=ShellPolicy.DISABLED)
    parent = make_run(task_root, config=config)
    other = make_run(task_root, config=config, run_id="b" * 32)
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


def test_validation_failure_allows_corrected_skill_and_releases_staging(task_root):
    from nexent.core.agents.resources.provider import AgentResources
    from nexent.core.tools.run_skill_script_tool import RunSkillScriptTool

    config = SandboxConfig(level=SandboxLevel.DOCKER, scope=SandboxScope.SYSTEM, workspace_mode="bind",
                           container_workspace_root="/mnt/nexent/workdir")
    info = make_run(task_root, config=config)
    resources = AgentResources(info.observer, [], info.stop_event, sandbox_config=info.sandbox_config)
    resources.core_run_info = info
    runner = Mock(execution_pending=False, side_effect=[FileNotFoundError("missing"), "ok"])
    resources._get_sandbox_script_runner = Mock(return_value=runner)
    resources._pull_file_workspace_from_sandbox = Mock()
    skill = RunSkillScriptTool()
    resources._bind_sandbox_skill_scripts([skill], facts=Mock())
    with pytest.raises(FileNotFoundError):
        skill.execution_backend(script_path="missing.py")
    assert not info._retain_workspace
    assert skill.execution_backend(script_path="correct.py") == "ok"
    resources._sandbox_skill_runners.append(runner)
    resources.close(publish_outputs=False)
    runner.cleanup.assert_called_once_with()


def test_kubernetes_task_rechecks_owner_profile_and_mount(tmp_path):
    from types import SimpleNamespace

    from nexent.core.agents.sandbox_contracts import SandboxOwner, SystemSandboxProfile
    from runtime.sandbox.workspace import KubernetesWorkspace

    owner = SandboxOwner("release", "namespace", "runtime", "uid", "10.0.0.1", "epoch")
    profile = SystemSandboxProfile("image", "claim")
    access = KubernetesWorkspace(tmp_path, owner, execution_gid=1000)
    path = access.run_path("tenant", "user", RUN)
    path.mkdir(parents=True)
    config = SandboxConfig(level=SandboxLevel.KUBERNETES, scope=SandboxScope.SYSTEM, owner=owner,
                           system_profile=profile, workspace_access=access, auto_sync_outputs=False,
                           **profile.policy_defaults())
    args = {
        "agent_config": AgentConfig(name="agent", description="Agent", model_name="model", tools=[]),
        "query": "", "model_config_list": [], "user_id": "user", "tenant_id": "tenant",
        "workspace_path": str(path), "workspace_root": access.owner_root, "workspace_run_id": RUN,
    }
    with pytest.raises(PermissionError, match="Missing verified"):
        materialize_run(**{**args, "workspace_root": tmp_path}, sandbox_config=config)
    info = materialize_run(**args, sandbox_config=config)
    connection = SimpleNamespace(owner=owner, profile=profile)
    verify = info.sandbox_config.task_verifier
    assert verify(connection).host_root == path
    with pytest.raises(PermissionError, match="cannot be reused"):
        materialize_run(**args, sandbox_config=info.sandbox_config)
    with pytest.raises(PermissionError, match="owner changed"):
        verify(SimpleNamespace(owner=None, profile=profile))
    info.sandbox_config.owner = None
    with pytest.raises(PermissionError, match="configuration changed"):
        verify(connection)


@pytest.mark.skipif(os.name != "posix", reason="Docker control records require POSIX")
def test_docker_references_stay_outside_workspace(task_root, monkeypatch):
    from contracts.constants import environment

    root = task_root / "workdir"
    root.mkdir()
    monkeypatch.setattr(environment, "AGENT_WORKSPACE_ROOT", str(root))
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_WORKSPACE_MOUNT", str(task_root))
    config = SandboxConfig(level=SandboxLevel.DOCKER, scope=SandboxScope.SYSTEM, workspace_mode="bind",
                           container_workspace_root="/mnt/nexent/workdir")
    info = make_run(root, config=config)
    bound = info.sandbox_config
    assert bound.docker_references.path.parent == task_root / ".sandbox-control"
    assert bound.task_verifier(None).host_root == root / "user" / RUN
    bound.docker_workspace_source = "changed"
    with pytest.raises(PermissionError, match="workspace changed"):
        bound.task_verifier(None)
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_WORKSPACE_MOUNT", str(root))
    with pytest.raises(PermissionError, match="outside"):
        make_run(root, config=config)


@pytest.mark.skipif(os.name != "posix", reason="Docker directory descriptor permissions require POSIX")
def test_docker_output_permissions_are_limited_to_run(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from runtime.sandbox import workspace

    run = tmp_path / "user" / RUN
    fs = Mock(wraps=os)
    monkeypatch.setattr(workspace, "os", fs)
    fs.name = "posix"
    for key in ("O_DIRECTORY", "O_NOFOLLOW", "O_RDONLY"):
        setattr(fs, key, getattr(os, key))
    fs.fchown = Mock()
    fs.fstat.return_value = SimpleNamespace(st_uid=0)
    original = type(run).lstat

    def trusted(path):
        return SimpleNamespace(st_mode=original(path).st_mode, st_uid=0)

    monkeypatch.setattr(type(run), "lstat", trusted)
    workspace.prepare_docker_task(run, 1000)
    assert fs.fchown.call_count == 3
    for name in ("outputs", "tmp", ".cache"):
        assert (run / name).stat().st_mode & 0o777 == 0o770
    assert not (run / "inputs").stat().st_mode & 0o022
    fs.fstat.return_value = SimpleNamespace(st_uid=1001)
    with pytest.raises(PermissionError, match="owner"):
        workspace.prepare_docker_task(run, 1000)


@pytest.mark.parametrize("invalid", ["blank", "legacy", "traversal", "mount", "mismatch", "unbound"])
def test_untrusted_run_mapping_cannot_be_materialized(tmp_path, invalid):
    from types import SimpleNamespace

    from runtime.adapters.nexent.factory import _task_workspace

    config = SandboxConfig(level=SandboxLevel.DOCKER, scope=SandboxScope.SYSTEM, workspace_mode="bind",
                           container_workspace_root="/mnt/nexent/workdir", extra_kwargs={"workspace_root": str(tmp_path)})
    info = SimpleNamespace(tenant_id="tenant", user_id="user", workspace_run_id=RUN,
                           workspace_path=str(tmp_path / "user" / RUN), sandbox_config=config)
    if invalid == "blank":
        info.user_id = " "
    elif invalid == "traversal":
        info.workspace_run_id = "../other"
    elif invalid == "mount":
        config.extra_kwargs.clear()
    elif invalid == "legacy":
        config.workspace_mode = "legacy"
    elif invalid == "mismatch":
        info.workspace_path = str(tmp_path / "peer" / RUN)
    else:
        config.level = SandboxLevel.LOCAL
    assert _task_workspace(info) is None
