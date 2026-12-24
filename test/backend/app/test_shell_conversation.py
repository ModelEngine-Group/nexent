# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise the real prepared conversation entry point, not the evaluation bypass."""

import json
import os
from pathlib import Path
from types import SimpleNamespace as Record
from unittest.mock import MagicMock

import pytest
from agentos.identity import ServicePrincipal
from agentos.protocol import PreparedAgentRun
from contracts.constants import environment
from fastapi import HTTPException
from nexent.core.agents.orchestration.builtin_tools import build_plan_tool_configs
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel, ShellPolicy
from runtime.agentos import shell_files, shell_session
from runtime.agentos.prepared import evaluation as prepared

from infrastructure.rdb import conversation_files as records
from test.backend.app.test_agentos_prepared_evaluation import (
    evaluation_payload,
    model_record,
)
from web.server import agent_attachments


@pytest.fixture
def runtime_permissions(mocker):
    """Only the deployed root Runtime changes workspace ownership."""
    if os.name == "posix" and os.geteuid() == 0:
        return
    from runtime.sandbox import workspace

    def docker_directories(run, execution_gid):
        for area in ("inputs", "outputs", "tmp", ".cache"):
            (run / area).mkdir(parents=True, exist_ok=True)

    mocker.patch.object(workspace, "prepare_docker_task", side_effect=docker_directories)
    mocker.patch.object(workspace.KubernetesWorkspace, "_directory",
                        lambda self, path, mode: path.mkdir(parents=True, exist_ok=True))
    mocker.patch.object(workspace.KubernetesWorkspace, "_set_permissions")


@pytest.mark.usefixtures("runtime_permissions", "prepared_evaluation_config_snapshot")
@pytest.mark.parametrize("core", ["jiuwen", "smolagents"])
@pytest.mark.parametrize("provider", ["docker", "session", "kubernetes"])
@pytest.mark.parametrize("access", ["read", "write", "python"])
@pytest.mark.parametrize("planning", [False, True], ids=["api", "chat-defaults"])
def test_published_conversation_gets_shared_run_workspace(
    tmp_path, monkeypatch, mocker, core, provider, access, planning,
):
    data = evaluation_payload() | {"conversation_id": 9, "run_id": "a" * 32}
    if planning:
        data["resource"]["tools"] = [{"tool_id": name, "version": "1"} for name in ("update_plan", "create_plan")]
    payload = PreparedAgentRun.model_validate(data)
    actor = ServicePrincipal("user-a", "tenant-a")
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_SHELL_GRANTS",
                        json.dumps([{"tenant_id": "tenant-a", "agent_id": 7, "version_no": 2, "access": access}]))
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_SHELL_POLICY", "restricted")
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_DOCKER_WORKSPACE_SOURCE", "/srv/work")
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_DOCKER_IMAGE", "sha256:" + "b" * 64)
    monkeypatch.setattr(prepared, "AGENT_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(prepared, "NEXENT_AGENT_CORE", core)
    mocker.patch("runtime.model.parameters.read_agent_model_overrides", return_value={})
    mocker.patch.object(prepared, "get_model_by_model_id", return_value=model_record())
    cfg = SandboxConfig(level=SandboxLevel.DOCKER, shell_policy=ShellPolicy.RESTRICTED, auto_sync_outputs=False,
                        workspace_mode="bind", container_workspace_root="/mnt/nexent/workdir",
                        docker_image="sha256:" + "b" * 64, failure_policy="error")
    from nexent.core.agents.sandbox.config import SandboxScope
    if provider == "docker":
        cfg.scope = SandboxScope.SYSTEM
    if provider == "kubernetes":
        from nexent.core.agents.sandbox_contracts import (
            SandboxOwner,
            SystemSandboxProfile,
        )
        from runtime.sandbox import dependencies, ownership

        image = "registry.invalid/sandbox@sha256:" + "c" * 64
        owner = SandboxOwner("deployment", "test", "runtime", "pod-a", "10.0.0.7", "epoch")
        profile = SystemSandboxProfile(image, "workspace")
        cfg = SandboxConfig(level=SandboxLevel.KUBERNETES, scope=SandboxScope.SYSTEM,
                            owner=owner, system_profile=profile, shell_policy=ShellPolicy.RESTRICTED,
                            failure_policy="error", **profile.policy_defaults())
        coord = MagicMock(owner=owner)
        coord.lost_coordination.is_set.return_value = False
        coord.lifecycle.return_value.lease.run_id = payload.run_id
        coord.lifecycle.return_value.coordinator = coord
        monkeypatch.setattr(environment, "NEXENT_SANDBOX_SINGLE_NODE_DEVELOPMENT", True)
        monkeypatch.setattr(environment, "NEXENT_SANDBOX_DOCKER_IMAGE", image)
        monkeypatch.setattr(environment, "NEXENT_SANDBOX_WORKSPACE_MOUNT", str(tmp_path))
        monkeypatch.setattr(environment, "NEXENT_SANDBOX_WORKSPACE_CLAIM", profile.workspace_volume)
        monkeypatch.setattr(environment, "AGENT_WORKSPACE_ROOT", str(tmp_path))
        mocker.patch.object(prepared, "get_coordinator", return_value=coord)
        mocker.patch.object(ownership, "get_coordinator", return_value=coord)
        mocker.patch.object(dependencies, "kubernetes_api", side_effect=AssertionError("eager admission"))
        dependencies.get_sandbox_services.cache_clear()
    mocker.patch.object(prepared, "resolve_deployed_sandbox", return_value=cfg)
    info = prepared.prepare_run_snapshot(payload, actor)
    try:
        assert not info.agent_config.enable_planning
        assert {t.name for t in info.agent_config.tools} == {"run_sandbox_command", "upload_to_s3"}
        assert info._sandbox_commands is not None
        assert (not info._sandbox_commands.writable) == (access == "read")
        assert info._sandbox_commands.access.value == access
        assert info._sandbox_commands.allows_python is (access == "python")
        assert info.sandbox_config.task_state.root is info
        path = Path(info.workspace_path)
        assert path.is_relative_to(tmp_path) and path.name == payload.run_id
        assert {"inputs", "outputs", "tmp"} <= {p.name for p in path.iterdir()}
        assert not list((path / "inputs").iterdir())
        if provider == "kubernetes":
            assert path.is_relative_to(tmp_path / "owners")
            coord.record_workspace.assert_called_once()
        else:
            assert cfg.docker_workspace().source == "/srv/work"
            assert path.parent.parent == tmp_path
        assert info._sandbox_commands.active(info)
        # Restricted networking keeps physical networking disabled but grants proxy access.
        monkeypatch.setattr(info.sandbox_config, "network_proxy", object(), raising=False)
        assert not info._sandbox_commands.active(info)
        monkeypatch.setattr(info.sandbox_config, "network_proxy", None)
        monkeypatch.setattr(environment, "NEXENT_SANDBOX_SHELL_GRANTS", "[]")
        assert not info._sandbox_commands.active(info)
        with pytest.raises(PermissionError):
            info.sandbox_config.task_verifier(Record(owner=cfg.owner, profile=cfg.system_profile))
    finally:
        prepared.discard_prepared_workspace(info)
        if provider == "kubernetes":
            dependencies.get_sandbox_services.cache_clear()
    assert not Path(info.workspace_path).exists()


def test_grants_are_exact_and_only_for_published_conversations(monkeypatch):
    actor = ServicePrincipal("a", "team")
    grant = {"agent_id": 7, "version_no": 3, "tenant_id": "team", "access": "read"}
    payload = Record(automation_proposal_only=False, workbench_config_version=None,
                     resource=Record(agent_id=7, version_no=3))
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_SHELL_GRANTS", "")
    assert shell_session.grant_for(payload, actor) is None
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_SHELL_GRANTS", json.dumps([grant]))
    assert shell_session.grant_for(payload, actor).access == "read"
    assert shell_session.grant_for(payload, ServicePrincipal("a", "another")) is None
    payload.resource.version_no = 4
    assert shell_session.grant_for(payload, actor) is None
    payload.resource = Record(agent_id=3, version_no=3)
    assert shell_session.grant_for(payload, actor) is None
    payload.resource = Record(agent_id=7, version_no=3)
    payload.workbench_config_version = 1
    assert shell_session.grant_for(payload, actor) is None
    payload.workbench_config_version = None
    payload.automation_proposal_only = True
    assert shell_session.grant_for(payload, actor) is None
    for bad in ([grant, grant], [grant | {"access": "admin"}], [grant | {"version_no": True}],
                [grant | {"host_path": "/"}], [grant | {"tenant_id": ""}]):
        with pytest.raises(ValueError):
            shell_session._grants(json.dumps(bad))


@pytest.fixture
def inputs(monkeypatch, mocker):
    for module in (environment, agent_attachments):
        monkeypatch.setattr(module, "MINIO_DEFAULT_BUCKET", "test")
    storage = mocker.Mock()
    storage.get_file_size_strict.return_value = 1
    history = mocker.patch.object(shell_files, "conversation_files", return_value=[])
    payload = Record(input=Record(attachment_refs=[]), historical_context=None, conversation_id=10)
    return payload, ServicePrincipal("alice", "team"), storage, history


@pytest.mark.parametrize("url", [
    r"s3://test/attachments/alice/bad\path", "s3://wrong/attachments/alice/doc", "s3://test/attachments/other/doc",
    "s3://test/attachments/alice/../doc", "s3://test/attachments/alice//doc",
    "s3://test/attachments/doc", "s3://test/workspace/alice/" + "a" * 32 + "/outputs/doc",
    "s3://test/workspace/alice/bad/outputs/doc", "s3://test/knowledge_base/doc", "https://example.invalid/file",
])
def test_reject_before_storage(inputs, url):
    payload, actor, storage, _ = inputs
    payload.input.attachment_refs = [Record(url=url, name="doc")]
    with pytest.raises(PermissionError):
        shell_files.plan_inputs(payload, actor, storage)
    storage.get_file_size_strict.assert_not_called()


def test_missing_current_upload_is_not_silently_omitted(inputs):
    payload, actor, storage, _ = inputs
    payload.input.attachment_refs = [Record(name="doc", url="s3://test/attachments/alice/doc")]
    storage.get_file_size_strict.return_value = None
    with pytest.raises(HTTPException) as exc:
        shell_files.plan_inputs(payload, actor, storage, preflight=True)
    assert exc.value.status_code == 404
    assert exc.value.detail == {"code": "ATTACHMENT_NOT_FOUND"}


def test_limits_stable_order_and_no_duplicate_download(inputs):
    payload, actor, storage, history = inputs
    first = Record(name="a/b\n\\*.csv", url="s3://test/attachments/alice/one")
    second = Record(name="图" * 200 + ".csv", url="s3://test/attachments/alice/two")
    payload.input.attachment_refs = [first, second, first]
    payload.historical_context = Record(conversation_turns=[
        Record(user_message_id=1, assistant_message_id=2), Record(user_message_id=3, assistant_message_id=4)])
    history.return_value = [(False, {"object_name": "attachments/alice/one"}),
                            (False, {"object_name": "attachments/alice/old"}),
                            (True, {"object_name": "attachments/alice/untrusted"})]
    limit = shell_files.DownloadFromS3Tool.MAX_DOWNLOAD_SIZE
    storage.get_file_size_strict.side_effect = [limit, 0, 1]
    files, omitted = shell_files.plan_inputs(payload, actor, storage)
    history.assert_called_once_with("alice", "team", 10, [(3, 4), (1, 2)],
                                    {"attachments/alice/one", "attachments/alice/two"}, creating=False)
    assert omitted == 1 and [f.size for f in files] == [limit, 0]
    assert files[0].name == "000_a_b___.csv"
    assert len(files[1].name.encode()) <= 255 and files[1].name.endswith(".csv")
    storage.get_file_size_strict.side_effect = [limit, 1]
    with pytest.raises(HTTPException) as exc:
        shell_files.plan_inputs(payload, actor, storage)
    assert exc.value.status_code == 413
    payload.input.attachment_refs = [first] * (shell_files.MAX_FILES + 1)
    with pytest.raises(HTTPException) as exc:
        shell_files.plan_inputs(payload, actor, storage)
    assert exc.value.status_code == 413


def test_staging_refuses_collision_and_incomplete_transfer(inputs, tmp_path):
    _, actor, storage, _ = inputs
    (tmp_path / "inputs").mkdir()
    item = shell_files.InputFile("000_doc", "attachments/alice/doc", "current", 0)
    shell_files.stage_inputs(tmp_path, actor, storage, [item], 0)
    assert (tmp_path / "inputs/000_doc").read_bytes() == b""
    with pytest.raises(PermissionError):
        shell_files.stage_inputs(tmp_path, actor, storage, [item], 0)
    (tmp_path / "inputs/000_doc").chmod(0o600)
    storage.get_file_size.return_value = 3

    def download(key, dest, bucket):
        Path(dest).write_bytes(b"ab")
        return True, ""

    storage.download_file.side_effect = download
    with pytest.raises(PermissionError):
        shell_files.stage_inputs(tmp_path, actor, storage, [
            shell_files.InputFile("001_doc", "attachments/alice/doc", "current", 3)], 0)


def test_live_history_requires_owner_and_both_completed_messages(mocker):
    db = MagicMock()
    mocker.patch.object(records, "get_db_session").return_value.__enter__.return_value = db
    member = mocker.patch.object(records, "tenant_membership_matches", return_value=False)
    args = "alice", "team", 1, [(5, 6), (3, 4), (1, 2)], set()
    with pytest.raises(PermissionError):
        records.conversation_files(*args)
    member.return_value = True
    db.scalar.return_value = None
    with pytest.raises(PermissionError):
        records.conversation_files(*args)
    db.scalar.return_value = 1
    db.execute.return_value = [
        Record(message_id=i, message_role=role, minio_files=json.dumps([{"name": str(i)}]))
        for i, role in [(1, "user"), (2, "assistant"), (3, "user"), (5, "assistant"), (6, "user")]
    ]
    assert records.conversation_files(*args) == [(True, {"name": "2"}), (False, {"name": "1"})]
    db.scalars.return_value = ['[{"object_name":"attachments/alice/used"}]']
    with pytest.raises(PermissionError):
        records.conversation_files("alice", "team", 2, [], {"attachments/alice/used"})
    with pytest.raises(PermissionError):
        records.conversation_files(*args, creating=True)


@pytest.mark.parametrize("change", [
    "image", "fallback", "network", "proxy", "agent", "extra", "python-core", "policy", "root", "delegation", "tool",
    "incomplete-plan", "foreign-plan", "duplicated-plan", "unrequested-plan",
])
def test_incompatible_deployment_never_grants_execution(monkeypatch, tmp_path, change):
    actor = ServicePrincipal("alice", "team")
    image = "sha256:" + "a" * 64
    grant = shell_session.ShellGrant(tenant_id="team", agent_id=5, version_no=2, access="write")
    root = str(tmp_path.resolve())
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_DOCKER_IMAGE", image)
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_DOCKER_WORKSPACE_SOURCE", root)
    monkeypatch.setattr(environment, "NEXENT_SANDBOX_SHELL_POLICY", "restricted")
    cfg = SandboxConfig(level=SandboxLevel.DOCKER, shell_policy=ShellPolicy.RESTRICTED, docker_image=image,
                        workspace_mode="bind", container_workspace_root="/mnt/nexent/workdir", failure_policy="error")
    agent = Record(agent_id=5, version_no=2, enable_planning=False, tools=[], worker_agents=[],
                   external_a2a_agents=[], sandbox_policy=None)
    if change.endswith("-plan"):
        agent.tools = build_plan_tool_configs()
        agent.enable_planning = change != "unrequested-plan"
        if change == "incomplete-plan":
            agent.tools.pop()
        elif change == "foreign-plan":
            agent.tools[0].class_name = "OtherTool"
        elif change == "duplicated-plan":
            agent.tools.append(agent.tools[0])
    if change == "image":
        cfg.docker_image = "sha256:" + "b" * 64
    elif change == "fallback":
        cfg.failure_policy = "local"
    elif change == "network":
        cfg.network_disabled = False
    elif change == "proxy":
        cfg.network_proxy = object()
    elif change == "agent":
        agent.agent_id = 6
    elif change == "extra":
        cfg.extra_kwargs = {"workspace_root": "/"}
    elif change == "policy":
        agent.sandbox_policy = {"shell_write_enabled": "true"}
    elif change == "root":
        monkeypatch.setattr(environment, "NEXENT_SANDBOX_EXECUTION_UID", 0)
    elif change == "delegation":
        agent.worker_agents = [object()]
    elif change == "tool":
        agent.tools = [Record(name="another", class_name="Another")]
    with pytest.raises(ValueError):
        shell_session.bind_turn(agent, cfg, actor, "a" * 32, root, grant,
                                "unsupported" if change == "python-core" else "jiuwen", None)
    assert not any(tool.name == "run_sandbox_command" for tool in agent.tools)
    assert cfg.task_state is None


def test_release_never_follows_a_changed_workspace(tmp_path):
    from nexent.core.agents.sandbox.run_state import SandboxRunState
    from nexent.core.agents.sandbox.tool_policy import CommandAccess, ShellAccess

    run = "a" * 32
    original = tmp_path / "one" / run
    sibling = tmp_path / "two" / run
    original.mkdir(parents=True)
    sibling.mkdir(parents=True)
    info = Record(_sandbox_commands=CommandAccess(ShellAccess.READ, lambda _: True, str(original)),
                  _retain_workspace=False, workspace_path=str(sibling), workspace_run_id=run)
    info.sandbox_config = Record(task_state=None)
    shell_session.release_turn(info)
    assert original.exists() and sibling.exists()
    info.sandbox_config.task_state = SandboxRunState(info)
    shell_session.release_turn(info)
    assert original.exists() and sibling.exists()
    info.workspace_path = str(original)
    info._retain_workspace = True
    shell_session.release_turn(info)
    assert original.exists() and sibling.exists()
    info._retain_workspace = False
    shell_session.release_turn(info)
    assert not original.exists() and sibling.exists()


@pytest.mark.parametrize("outcome", ["completed", "stopped", "revoked", "failed", "unknown"])
def test_only_completed_authorized_runs_publish_outputs(outcome):
    from nexent.core.agents.resources.provider import AgentResources
    from nexent.core.agents.sandbox.run_state import SandboxRunState

    info = Record(run_role="root", stop_event=MagicMock(), _retain_workspace=False,
                  _sandbox_commands=MagicMock(), sandbox_config=Record())
    info.sandbox_config.task_state = SandboxRunState(info)
    if outcome == "unknown":
        info.sandbox_config.task_state.freeze()
    info.stop_event.is_set.return_value = outcome == "stopped"
    info._sandbox_commands.active.return_value = outcome != "revoked"
    resources = MagicMock(_resources_closed=False, core_run_info=info)
    AgentResources.close(resources, publish_outputs=outcome != "failed")
    assert resources._finalize_file_workspace.call_count == int(outcome == "completed")
    resources._cleanup_sandbox.assert_called_once()
    assert info._retain_workspace == (outcome == "unknown")
