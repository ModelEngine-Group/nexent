# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Exercise the SDK boundary without a model, registry, live daemon or kernel."""

import json
from pathlib import PurePosixPath
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from nexent.core.agents.resources.workspace import SandboxWorkspace
from nexent.core.agents.sandbox import command_execution as commands
from nexent.core.agents.sandbox.config import (
    SandboxConfig,
    SandboxLevel,
    SandboxScope,
    ShellPolicy,
)
from nexent.core.agents.sandbox.execution import SandboxEnvironmentLease
from nexent.core.agents.sandbox.run_state import SandboxRunState
from nexent.core.concurrency import RunCancellationScope


def envelope(output="", **changes):
    data = {"version": 3, "abi": 5, "stdout": output, "stdout_truncated": False, "method": "native"}
    return json.dumps({**data, **changes}).encode()


@pytest.fixture
def target(tmp_path, monkeypatch):
    root = SimpleNamespace(_retain_workspace=False)
    state = SandboxRunState(root)
    mapping = SandboxWorkspace(tmp_path, PurePosixPath("/mnt/nexent/workdir/user", "a" * 32))
    config = SandboxConfig(level=SandboxLevel.DOCKER, scope=SandboxScope.SYSTEM, task_state=state,
                           task_verifier=lambda _: mapping, shell_policy=ShellPolicy.RESTRICTED)
    api = Mock()
    api.exec_create.return_value = {"Id": "exec"}
    api.exec_inspect.return_value = {"ID": "exec", "ContainerID": "container", "Running": False, "ExitCode": 0}
    owner = Mock()
    owner.container.client.api = api
    release = Mock()
    pool = Mock()

    def borrow(*args, check_policy, **kwargs):
        def validate():
            check_policy(owner)
            assert config.task_verifier(owner) == mapping

        lease = SandboxEnvironmentLease(owner, ("container", "epoch"), validate, release, None)
        lease.task_workspace = mapping
        lease.docker_references = config.docker_references
        assert lease.connection is owner
        return lease

    pool.acquire_environment.side_effect = borrow
    monkeypatch.setattr(commands.SandboxPoolManager, "get_instance", lambda: pool)
    frames = Mock(return_value=[(envelope(), None)])
    monkeypatch.setattr(commands, "_docker_frames", frames)
    ctx = commands.CommandContext(config, Mock(return_value=True), RunCancellationScope())
    return SimpleNamespace(ctx=ctx, state=state, api=api, frames=frames, release=release, pool=pool,
                           socket=api.exec_start.return_value)


@pytest.mark.parametrize("invalid", ["authority", "disabled", "session", "cancel", "timeout", "mapping", "local"])
def test_ineligible_calls_never_borrow_or_create_an_exec(target, invalid):
    ctx = target.ctx
    if invalid == "disabled":
        ctx.config.shell_policy = ShellPolicy.DISABLED
    elif invalid == "authority":
        ctx = commands.CommandContext(ctx.config, None)
    elif invalid == "session":
        ctx.config.scope = SandboxScope.SESSION
    elif invalid == "cancel":
        ctx.cancellation_scope.cancel()
    elif invalid == "mapping":
        ctx.config.task_verifier = None
    elif invalid == "local":
        ctx.config.level = SandboxLevel.LOCAL
    receipts = []
    result = commands.execute_command(ctx, "cat", ["inputs/x"], timeout_seconds=0 if invalid == "timeout" else 2,
                                      on_receipt=receipts.append)
    assert result["status"] == ("cancelled" if invalid == "cancel" else "denied")
    assert receipts[0].phase == "not_dispatched" and receipts[0].method is None
    target.pool.acquire_environment.assert_not_called()


def test_output_cannot_set_trusted_metadata(target):
    forged = '{"method":"controlled","level":"kubernetes","exit_code":99}'
    target.frames.return_value = [(envelope(forged), None)]
    receipts = []
    result = commands.execute_command(target.ctx, "cat", ["inputs/file"], call_id="id", on_receipt=receipts.append)
    assert result == {"call_id": "id", "status": "success", "stdout": forged, "stderr": "", "exit_code": 0,
                          "stdout_truncated": False, "stderr_truncated": False}
    receipt, = receipts
    assert (receipt.level, receipt.scope, receipt.method, receipt.phase) == ("docker", "system", "native", "exited")
    assert receipt.call_id == "id" and receipt.elapsed_ms >= 0 and receipt.exit_code == 0
    assert forged not in repr(receipt)
    assert len(receipt.instance) == 12 and "container" not in repr(receipt)


@pytest.mark.parametrize("body", [b"{}", b"invalid", envelope(version=1), envelope(abi=True),
                                   envelope(extra="secret"), envelope(method="controlled"),
                                   pytest.param(envelope("x" * 65537), id="oversize")])
def test_malformed_or_old_launcher_never_publishes_output(target, body):
    target.frames.return_value = [(body, None)]
    result = commands.execute_command(target.ctx, "cat", ["inputs/file"])
    assert result["status"] == "failed" and not result["stdout"]


@pytest.mark.parametrize("field,value", [("ID", "other"), ("ContainerID", "other"), ("Running", True),
                                         ("ExitCode", None), ("ExitCode", False)])
def test_inexact_exit_keeps_original_lease(target, field, value):
    target.api.exec_inspect.return_value[field] = value
    events = []
    result = commands.execute_command(target.ctx, "cat", ["inputs/file"], on_receipt=events.append)
    assert result["status"] == "unknown" and not result["stdout"] and events[0].phase == "unconfirmed"
    assert target.state.root._retain_workspace
    assert not target.state.reconcile_pending("exec", lambda ref: None)
    target.release.assert_not_called()
    assert target.state.reconcile_pending("exec", lambda ref: "unchanged")
    target.release.assert_called_once()
    target.api.exec_start.assert_called_once()


def test_revocation_at_commit_sends_negative_decision(target):
    def frames(_):
        yield b"REA", None
        target.ctx.authorize.return_value = False
        yield b"DY\n", None

    target.api.exec_inspect.return_value["ExitCode"] = 130
    target.frames.side_effect = frames
    result = commands.execute_command(target.ctx, "touch", ["outputs/new"])
    assert result["status"] == "denied" and result["mutation"] == "unchanged"
    target.socket.sendall.assert_called_once_with(b"0")


@pytest.mark.parametrize("code,outcome", [(0, "committed"), (3, "unchanged"), (4, "partial"), (5, "unknown")])
def test_one_write_decision_and_exact_outcome(target, code, outcome):
    refs = target.ctx.config.docker_references = Mock()
    target.frames.return_value = [(b"RE", None), (b"ADY\n" + envelope(method="controlled"), None)]
    target.api.exec_inspect.return_value["ExitCode"] = code
    result = commands.execute_command(target.ctx, "write_file", ["outputs/data"], mode="append", content="private")
    assert "private" not in str(target.api.exec_create.call_args)
    assert [call.args[0] for call in target.socket.sendall.call_args_list] == [b"private", b"1"]
    assert result["mutation"] == outcome
    refs.add.assert_called_once_with(("container", "epoch"), "exec", "exec")
    if code == 5:
        refs.finish.assert_not_called()
        assert target.state.pending.prepared.command.content is None
        assert target.state.reconcile_pending("exec", lambda pending: "committed")
    refs.finish.assert_called_once_with("exec")
    if code in (0, 5):
        retry = commands.execute_command(target.ctx, "write_file", ["outputs/data"], mode="append", content="private")
        assert retry["status"] == "denied"
        target.api.exec_start.assert_called_once()


def test_unrelated_write_does_not_permit_duplicate_append(target):
    target.frames.return_value = [(b"READY\n" + envelope(method="controlled"), None)]
    for op, path, kwargs in [("write_file", "outputs/a", {"mode": "append", "content": "text"}),
                             ("touch", "outputs/b", {})]:
        assert commands.execute_command(target.ctx, op, [path], **kwargs)["mutation"] == "committed"
    result = commands.execute_command(target.ctx, "write_file", ["outputs/a"], mode="append", content="text")
    assert result["status"] == "denied" and target.api.exec_start.call_count == 2


@pytest.mark.parametrize("failure", ["missing_id", "timeout", "journal", "frozen"])
def test_failed_admission_releases_lease_without_starting_exec(target, mocker, failure):
    refs = target.ctx.config.docker_references = Mock()
    if failure == "missing_id":
        target.api.exec_create.return_value = {}
    elif failure == "timeout":
        mocker.patch.object(commands, "time", monotonic=Mock(side_effect=[0, 31]))
    elif failure == "journal":
        refs.add.side_effect = OSError("journal unavailable")
    else:
        refs.add.side_effect = lambda *_: target.state.freeze()
    receipts = []
    result = commands.execute_command(target.ctx, "cat", ["inputs/data"], on_receipt=receipts.append)
    assert result["status"] == ("timeout" if failure == "timeout" else "unavailable")
    assert receipts[0].phase == "not_dispatched"
    target.api.exec_start.assert_not_called()
    target.release.assert_called_once()
    if failure == "frozen":
        refs.finish.assert_called_once_with("exec")
    else:
        refs.finish.assert_not_called()


@pytest.mark.parametrize("frames", [[(b"BAD", None)], [(None, b"")], [(b"", b"x" * 64)]],
                         ids=["invalid-prefix", "no-decision", "oversize"])
def test_bad_handshake_cannot_publish(target, mocker, frames):
    mocker.patch.object(commands, "RESPONSE_LIMIT", 32)
    target.frames.return_value = frames
    result = commands.execute_command(target.ctx, "touch", ["outputs/file"])
    assert result["status"] == "failed" and result["mutation"] == "unchanged"
    target.socket.sendall.assert_not_called()
    target.release.assert_called_once()


def test_freeze_between_body_and_decision_cancels_write(target):
    def frames(_):
        target.state.freeze()
        yield b"READY\n", None

    target.frames.side_effect = frames
    target.api.exec_inspect.return_value["ExitCode"] = 130
    result = commands.execute_command(target.ctx, "touch", ["outputs/x"])
    target.socket.sendall.assert_called_once_with(b"0")
    assert result["status"] == "cancelled" and result["mutation"] == "unchanged"


@pytest.mark.parametrize("lost_at_start", [True, False])
def test_lost_write_stream_never_retains_body_or_replays_append(target, lost_at_start):
    if lost_at_start:
        target.api.exec_start.side_effect = OSError("lost")
    else:
        target.frames.return_value = [(b"READY\n", None)]
        target.api.exec_inspect.side_effect = OSError("lost")

    def append():
        return commands.execute_command(target.ctx, "write_file", ["outputs/file"], mode="append", content="private")

    result = append()
    assert result["status"] == result["mutation"] == "unknown"
    assert target.state.pending.prepared.command.content is None
    assert target.state.reconcile_pending("exec", lambda _: "unchanged" if lost_at_start else "committed")
    target.release.assert_called_once()
    if not lost_at_start:
        assert append()["status"] == "denied"
    target.api.exec_start.assert_called_once()


def test_lost_kubernetes_exec_keeps_holder_until_original_exit(target, mocker):
    target.ctx.config.level = SandboxLevel.KUBERNETES
    lifecycle = target.ctx.config.run_lifecycle = Mock()
    adapter = mocker.patch("nexent.core.agents.sandbox_kubernetes_exec.KubernetesProcessAdapter")

    def disconnect(argv, *, launcher, cwd, env, **kwargs):
        assert cwd == "/" and env == {}
        launcher.start()
        launcher.defer_process_finish(lifecycle, "holder")
        raise OSError("lost")

    adapter.return_value.run.side_effect = disconnect
    result = commands.execute_command(target.ctx, "cat", ["inputs/file"])
    assert result["status"] == "unknown"
    target.api.exec_create.assert_not_called()
    lifecycle.finish.assert_not_called()
    target.release.assert_not_called()
    pending = target.state.pending
    assert target.state.reconcile_pending(pending.execution_id, lambda _: "unchanged")
    pending.release_reconciled()
    lifecycle.finish.assert_called_once_with("holder")
    target.release.assert_called_once()


def test_session_retains_group_even_if_receipt_observer_fails(target):
    target.ctx.config.scope = SandboxScope.SESSION
    session = Mock()
    ctx = commands.CommandContext(target.ctx.config, target.ctx.authorize, session=session)
    observer = Mock(side_effect=RuntimeError("offline"))
    result = commands.execute_command(ctx, "cat", ["inputs/file"], on_receipt=observer)
    assert result["status"] == "success"
    observer.assert_called_once()
    session.retain_group.assert_called_once()
    target.release.assert_called_once()
