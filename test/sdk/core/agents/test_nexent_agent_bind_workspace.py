# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
import logging
from concurrent.futures import CancelledError
from pathlib import Path, PurePosixPath
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from nexent.core.agents.cores.smolagents.agent import NexentAgent
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel
from nexent.core.agents.resources.workspace import SandboxWorkspace
from nexent.core.tools.download_from_s3_tool import DownloadFromS3Tool
from nexent.core.tools.upload_to_s3_tool import UploadToS3Tool
from nexent.core.utils.observer import ProcessType


@pytest.fixture
def bind_agent(tmp_path):
    workspace = tmp_path / 'user' / 'run'
    (workspace / 'inputs').mkdir(parents=True)
    (workspace / 'outputs').mkdir()
    agent = object.__new__(NexentAgent)
    agent.stop_event = Event()
    agent.workspace_path = str(workspace)
    agent.workspace_run_id = 'run'
    agent.workspace_mapping = SandboxWorkspace(workspace, '/mnt/work/user/run')
    agent.sandbox_config = SandboxConfig(
        level=SandboxLevel.DOCKER, workspace_mode='bind',
        container_workspace_root='/mnt/work', failure_policy='error',
    )
    executor = Mock()
    executor._nexent_backend = 'docker'
    executor._nexent_kernel_recovery_supported = False
    executor._unhealthy = False
    executor.container.id = 'test-container'
    executor.container.exec_run.return_value = SimpleNamespace(exit_code=0, output=b'1000')
    agent._sandbox_executors = [executor]
    agent.agent = SimpleNamespace(python_executor=executor)
    return agent


def test_kernel_bootstrap_uses_container_paths(bind_agent, caplog):
    with caplog.at_level(logging.INFO):
        bind_agent._initialize_sandbox_workspaces()
    code = bind_agent._sandbox_executors[0].call_args.args[0]
    assert '/mnt/work/user/run/outputs' in code
    assert str(bind_agent.workspace_path) not in code
    assert 'Sandbox READY' in caplog.text


def test_child_logs_shared_run_without_taking_cleanup_ownership(bind_agent, caplog):
    bind_agent.workspace_run_id = None
    with caplog.at_level(logging.INFO):
        bind_agent._initialize_sandbox_workspaces()
    assert "Sandbox READY run_id=run " in caplog.text
    assert "invocation_id=" in caplog.text
    assert bind_agent.workspace_run_id is None


@pytest.mark.parametrize("backend, temp_name", [("docker", ".cache"), ("kubernetes", "tmp")])
def test_replayed_workspace_uses_the_active_kernel_and_private_temp(bind_agent, monkeypatch, backend, temp_name):
    import os
    import sys
    import tempfile

    bind_agent.workspace_mapping = None
    root = Path(bind_agent.workspace_path)
    bind_agent._sandbox_executors[0]._nexent_backend = backend
    if backend == "kubernetes":
        (root / "tmp").mkdir()
        # Runtime owns the run root. The kernel cannot create siblings of tmp.
        monkeypatch.setattr(os, "makedirs", Mock(side_effect=PermissionError("read-only run root")))
    bind_agent._initialize_sandbox_workspaces()
    code = bind_agent._sandbox_executors[0].call_args.args[0]
    monkeypatch.chdir(bind_agent.workspace_path)
    for name in ("NEXENT_WORKSPACE", "NEXENT_OUTPUT_DIR", "TMPDIR", "NEXENT_KERNEL_ID"):
        monkeypatch.setenv(name, "")
    monkeypatch.setattr(tempfile, "tempdir", None)
    for kernel in ("39587944-c7e3-45d4-a0fd-7e0706ebb89f", "1dda171d-dcf0-4177-bcf7-8f77fa5a7425"):
        monkeypatch.setattr(sys, "argv", ["ipykernel_launcher.py", "-f", f"/run/kernel-{kernel}.json"])
        exec(code, {})
        assert os.environ["NEXENT_KERNEL_ID"] == kernel
        assert Path(tempfile.gettempdir()) == Path(os.environ["TMPDIR"]) == root / temp_name
        with tempfile.NamedTemporaryFile() as probe:
            assert Path(probe.name).parent == root / temp_name
        assert not list(Path.cwd().iterdir())


@pytest.mark.parametrize("failure", ["missing", "symlink", "denied"])
def test_kubernetes_requires_valid_run_tmp_before_ready(bind_agent, monkeypatch, caplog, failure):
    import os
    import tempfile

    root = Path(bind_agent.workspace_path)
    temp = root / "tmp"
    bind_agent.workspace_mapping = None
    executor = bind_agent._sandbox_executors[0]
    executor._nexent_backend = "kubernetes"
    executor.side_effect = lambda code: exec(code, {})
    monkeypatch.chdir(root)
    for name in ("NEXENT_WORKSPACE", "NEXENT_OUTPUT_DIR", "TMPDIR", "NEXENT_KERNEL_ID"):
        monkeypatch.setenv(name, "")
    monkeypatch.setattr(tempfile, "tempdir", None)
    if failure != "missing":
        temp.mkdir()
    if failure == "symlink":
        monkeypatch.setattr(os.path, "islink", lambda path: Path(path) == temp)
    if failure == "denied":
        open_temp = tempfile.TemporaryFile

        def check_access(*, dir):
            if Path(dir) == temp:
                raise PermissionError("tmp write denied")
            return open_temp(dir=dir)

        monkeypatch.setattr(tempfile, "TemporaryFile", check_access)
    with caplog.at_level(logging.INFO), pytest.raises(RuntimeError, match="initialize sandbox workspace"):
        bind_agent._initialize_sandbox_workspaces()
    assert "Sandbox READY" not in caplog.text
    assert not (root / ".cache").exists()
    assert os.environ["TMPDIR"] == ""


def test_kernel_validates_output_write_before_ready(bind_agent, caplog, monkeypatch):
    import tempfile

    bind_agent.workspace_mapping = None
    monkeypatch.chdir(bind_agent.workspace_path)
    for name in ("NEXENT_WORKSPACE", "NEXENT_OUTPUT_DIR", "TMPDIR"):
        monkeypatch.setenv(name, "")
    monkeypatch.setattr(tempfile, "tempdir", None)
    monkeypatch.setattr(tempfile, "TemporaryFile", Mock(side_effect=PermissionError("write denied")))
    bind_agent._sandbox_executors[0].side_effect = lambda code: exec(code, {})
    with caplog.at_level(logging.INFO), pytest.raises(RuntimeError, match="write denied"):
        bind_agent._initialize_sandbox_workspaces()
    assert "Sandbox READY" not in caplog.text


def test_cwd_failure_does_not_report_ready(bind_agent, caplog):
    bind_agent._sandbox_executors[0].side_effect = PermissionError('cwd denied')
    with caplog.at_level(logging.INFO), pytest.raises(RuntimeError, match='initialize sandbox workspace'):
        bind_agent._initialize_sandbox_workspaces()
    assert 'Sandbox READY' not in caplog.text
    assert 'phase=workspace' in caplog.text


def test_cancelled_bootstrap_does_not_log_ready_or_initialize_next_kernel(bind_agent, caplog):
    first = bind_agent._sandbox_executors[0]
    second = Mock()
    bind_agent._sandbox_executors.append(second)
    first.side_effect = lambda code: bind_agent.stop_event.set()
    with caplog.at_level(logging.INFO), pytest.raises(CancelledError):
        bind_agent._initialize_sandbox_workspaces()
    first.assert_called_once()
    second.assert_not_called()
    assert 'Sandbox READY' not in caplog.text


def test_bind_push_verifies_access_without_copying(bind_agent):
    bind_agent._push_file_workspace_to_sandbox()
    container = bind_agent._sandbox_executors[0].container
    container.put_archive.assert_not_called()
    commands = [call.args[0] for call in container.exec_run.call_args_list]
    assert any(command[:2] == ['python', '-c'] for command in commands)
    if Path(bind_agent.workspace_path).drive:
        assert not any(command[0] in {'chmod', 'chgrp'} for command in commands)


def test_permission_probe_error_propagates(bind_agent, caplog):
    bind_agent._sandbox_executors[0].container.exec_run.return_value = SimpleNamespace(
        exit_code=1, output=b'permission denied',
    )
    with pytest.raises(RuntimeError):
        bind_agent._push_file_workspace_to_sandbox()
    assert 'phase=workspace_access' in caplog.text


def test_download_returns_kernel_path_but_writes_host_path(tmp_path):
    mapping = SandboxWorkspace(tmp_path, '/mnt/run')
    client = Mock()
    client.get_file_size.return_value = 5

    def download(key, path, bucket):
        Path(path).write_text('hello', encoding='utf-8')
        return True, ''

    client.download_file.side_effect = download
    tool = DownloadFromS3Tool(
        workspace_path=str(tmp_path), minio_client=client,
        validate_url_access=lambda _: None,
    )
    tool.workspace_mapping = mapping
    result = json.loads(tool.forward('s3://bucket/input.txt', 'inputs/input.txt'))
    assert result['local_path'] == '/mnt/run/inputs/input.txt'
    assert (tmp_path / 'inputs' / 'input.txt').read_text(encoding='utf-8') == 'hello'


def test_bind_finalize_uploads_new_artifact_once(bind_agent, mocker):
    outputs = Path(bind_agent.workspace_path) / 'outputs'
    explicit_file = outputs / 'doubled.txt'
    explicit_file.write_bytes(b'2\n4\n6\n')
    report_file = outputs / 'reports' / 'child-a-report.txt'
    report_file.parent.mkdir()
    report_file.write_bytes(b'child A report')

    client = Mock(default_bucket='nexent')
    payloads = []
    def accept(stream, key):
        payloads.append((stream.read(), key))
        return True, ''
    client.upload_fileobj.side_effect = accept
    bind_agent.observer = Mock()
    bind_agent._workspace_uploads = []
    tool = UploadToS3Tool(
        workspace_path=bind_agent.workspace_path,
        minio_client=client,
        user_id='user',
        run_id='run',
        on_upload=bind_agent._record_workspace_upload,
    )
    tool.workspace_mapping = bind_agent.workspace_mapping
    bind_agent.agent.tools = {'upload_to_s3': tool}

    tool.forward('doubled.txt')
    forward = mocker.patch.object(tool, 'forward', wraps=tool.forward)
    bind_agent._finalize_file_workspace()

    forward.assert_called_once_with(
        '/mnt/work/user/run/outputs/reports/child-a-report.txt',
        'outputs/reports/child-a-report.txt',
    )
    assert payloads == [
        (b'2\n4\n6\n', 'workspace/user/run/outputs/doubled.txt'),
        (b'child A report', 'workspace/user/run/outputs/reports/child-a-report.txt'),
    ]
    bind_agent.observer.add_message.assert_called_once_with(
        '', ProcessType.FILE_ARTIFACT, {'artifacts': bind_agent._workspace_uploads},
    )
    assert [item['filename'] for item in bind_agent._workspace_uploads] == [
        'doubled.txt', 'child-a-report.txt',
    ]


def test_bootstrap_retries_only_failed_initialization(bind_agent):
    executor = bind_agent._sandbox_executors[0]
    executor._nexent_kernel_recovery_supported = True
    executor._unhealthy = True
    executor.side_effect = [RuntimeError('lost channel'), None]
    bind_agent._initialize_sandbox_workspaces()
    assert executor.call_count == 2
    assert executor.call_args_list[0] == executor.call_args_list[1]


def test_bootstrap_retry_logs_and_chains_actual_retry_failure(bind_agent, caplog):
    executor = bind_agent._sandbox_executors[0]
    executor._nexent_kernel_recovery_supported = True
    executor._unhealthy = True
    retry_error = PermissionError('replacement cwd denied')
    executor.side_effect = [RuntimeError('lost channel'), retry_error]
    with pytest.raises(RuntimeError, match='replacement cwd denied') as caught:
        bind_agent._initialize_sandbox_workspaces()
    assert caught.value.__cause__ is retry_error
    failure = next(record for record in caplog.records if 'phase=workspace' in record.message)
    assert failure.exc_info[1] is retry_error
    assert executor.call_count == 2


def test_registered_bootstrap_does_not_receive_outer_recovery_retry(bind_agent):
    class Executor:
        _nexent_backend = 'docker'
        _nexent_kernel_recovery_supported = True
        _unhealthy = True
        calls = 0

        def register_kernel_bootstrap_code(self, code):
            self.calls += 1
            raise RuntimeError('replacement already failed')

    executor = Executor()
    bind_agent._sandbox_executors = [executor]
    with pytest.raises(RuntimeError, match='replacement already failed'):
        bind_agent._initialize_sandbox_workspaces()
    assert executor.calls == 1


@pytest.mark.parametrize('cancel_during_retry', [False, True])
def test_bootstrap_retry_preserves_cancellation(bind_agent, cancel_during_retry):
    executor = bind_agent._sandbox_executors[0]
    executor._nexent_kernel_recovery_supported = True
    executor._unhealthy = True
    def bootstrap(code):
        if cancel_during_retry and executor.call_count == 1:
            raise RuntimeError('lost channel')
        bind_agent.stop_event.set()
        raise RuntimeError('closed during cancellation')
    executor.side_effect = bootstrap
    with pytest.raises(CancelledError):
        bind_agent._initialize_sandbox_workspaces()
    assert executor.call_count == (2 if cancel_during_retry else 1)


def test_bootstrap_deduplicates_executors_and_skips_local(bind_agent):
    executor = bind_agent._sandbox_executors[0]
    local = Mock(_nexent_backend='local')
    other = Mock(_nexent_backend='wasm', container=None)
    bind_agent._sandbox_executors = [executor, executor, local, other]
    bind_agent._initialize_sandbox_workspaces()
    executor.assert_called_once()
    local.assert_not_called()
    other.assert_not_called()


def test_bind_probe_checks_each_distinct_container(bind_agent, mocker):
    second = Mock()
    second.container.id = 'second-container'
    bind_agent._sandbox_executors.append(second)
    probe = mocker.patch('nexent.core.agents.resources.workspace.probe_workspace')
    grant = mocker.patch.object(bind_agent, '_grant_sandbox_output_access')
    bind_agent._push_file_workspace_to_sandbox()
    assert probe.call_count == 2
    assert [call.args[0] for call in probe.call_args_list] == [
        bind_agent._sandbox_executors[0].container, second.container,
    ]
    assert grant.call_count == (0 if Path(bind_agent.workspace_path).drive else 2)


def test_no_workspace_does_not_initialize_or_copy(bind_agent):
    bind_agent.workspace_path = None
    bind_agent._initialize_sandbox_workspaces()
    bind_agent._push_file_workspace_to_sandbox()
    bind_agent._sandbox_executors[0].assert_not_called()
    bind_agent._sandbox_executors[0].container.exec_run.assert_not_called()


def test_direct_retry_cancellation_is_not_wrapped(bind_agent):
    executor = bind_agent._sandbox_executors[0]
    executor._nexent_kernel_recovery_supported = True
    executor._unhealthy = True
    executor.side_effect = [RuntimeError('lost channel'), CancelledError('stopped')]
    with pytest.raises(CancelledError, match='stopped'):
        bind_agent._initialize_sandbox_workspaces()
    assert executor.call_count == 2


def test_posix_bind_access_grants_permissions_before_probe(bind_agent, mocker):
    container = bind_agent._sandbox_executors[0].container
    grant = mocker.patch.object(bind_agent, '_grant_sandbox_output_access')
    probe = mocker.patch('nexent.core.agents.resources.workspace.probe_workspace')
    bind_agent._verify_bind_workspace_access([container], PurePosixPath('/host/run'), bind_agent.workspace_mapping)
    grant.assert_called_once_with(container, bind_agent.workspace_mapping.container_root)
    probe.assert_called_once_with(container, bind_agent.workspace_mapping.container_root)


@pytest.mark.parametrize('language', ['en', 'zh'])
def test_workspace_prompt_uses_container_paths_and_localized_resource(bind_agent, mocker, language):
    bind_agent.observer = SimpleNamespace(lang=language)
    bind_agent.minio_files = []
    bind_agent.agent.tools = {}
    mocker.patch.object(bind_agent, '_push_file_workspace_to_sandbox')
    mocker.patch.object(bind_agent, '_initialize_sandbox_workspaces')
    result = bind_agent._prepare_file_workspace('query')
    assert result == 'query\n\nRun workspace: /mnt/work/user/run'


def test_explicit_workspace_push_targets_only_the_new_container(bind_agent, mocker):
    target = Mock()
    discover = mocker.patch.object(bind_agent, '_sandbox_containers')
    verify = mocker.patch.object(bind_agent, '_verify_bind_workspace_access')
    bind_agent._push_file_workspace_to_sandbox(containers=[target])
    discover.assert_not_called()
    verify.assert_called_once_with([target], Path(bind_agent.workspace_path).resolve(), bind_agent.workspace_mapping)
    bind_agent._sandbox_executors[0].container.put_archive.assert_not_called()


def test_explicit_empty_workspace_targets_do_not_discover_existing_containers(bind_agent, mocker):
    discover = mocker.patch.object(bind_agent, '_sandbox_containers')
    verify = mocker.patch.object(bind_agent, '_verify_bind_workspace_access')
    bind_agent._push_file_workspace_to_sandbox(containers=[])
    discover.assert_not_called()
    verify.assert_not_called()
