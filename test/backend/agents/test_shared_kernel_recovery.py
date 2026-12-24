# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""A stopped Runtime may reconcile an exact kernel without disturbing its peers."""

import time
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
from nexent.core.agents.resources.workspace import SandboxWorkspace
from nexent.core.agents.sandbox import command_execution as commands
from nexent.core.agents.sandbox.commands import LAUNCHER
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel, SandboxScope, ShellPolicy
from nexent.core.agents.sandbox.execution import SandboxEnvironmentLease
from nexent.core.agents.sandbox.run_state import SandboxRunState
from nexent.core.agents.sandbox_contracts import SandboxOwner, SystemSandboxProfile
from nexent.core.agents.sandbox_kubernetes import KubernetesSandboxBackend
from runtime.sandbox.coordination import SandboxRunCoordinator
from runtime.sandbox.journal import SandboxCoordinationUnknown, SandboxRunJournal
from runtime.sandbox.owner import SandboxOwnerFacts
from runtime.sandbox.recovery import SandboxRuntimeRecovery
from runtime.sandbox.workspace import KubernetesWorkspace

KERNEL = "abbec016-1431-4fa7-896b-d471fe1dab42"


@pytest.fixture
def pair(tmp_path, monkeypatch):
    owner = SandboxOwner("release", "namespace", "runtime", "uid", "10.0.0.1", "old")
    journal = SandboxRunJournal(tmp_path / "ctl")
    client = Mock()
    client.eval.return_value = 1
    workspace = KubernetesWorkspace(tmp_path, owner, execution_gid=1000)
    c = SandboxRunCoordinator(client, journal, owner, workspace_root=tmp_path)
    profile = SystemSandboxProfile("test", "claim")
    facts = SandboxOwnerFacts(journal, owner)
    facts.initialize({"pid": 1, "start_ticks": "100", "boot_id": "boot", "container_id": "old",
                      "container_name": "runtime"})
    backend = KubernetesSandboxBackend(Mock(), workspace_subpath="work/owners/uid")
    pod, service = backend.manifests(owner, profile)
    pod["metadata"] = {**pod["metadata"], "uid": "sandbox"}
    service["metadata"] = {**service["metadata"], "uid": "service"}
    pod["status"] = {"containerStatuses": [{"name": "sandbox", "containerID": "cid", "restartCount": 1,
                                           "state": {"running": {"startedAt": "time"}}}]}
    facts.creation_intent(owner, profile, pod["metadata"]["name"])
    facts.observe_pod(owner, "sandbox", "cid", ready=True)
    c.owner_facts = facts
    api = Mock()
    api.read_namespaced_pod.return_value = pod
    api.read_namespaced_service.return_value = service
    observer = Mock()
    observer.process_stopped.return_value = True
    tls = Mock()
    tls.http.get.side_effect = [Mock(status_code=200, json=lambda: {"id": KERNEL}), Mock(status_code=404)]
    tls.http.delete.return_value.status_code = 204
    monkeypatch.setattr("nexent.core.agents.sandbox.tls.SandboxTLSClient", Mock(return_value=tls))
    for index, run in enumerate(("a" * 32, "b" * 32), 1):
        lease = c.reserve("t", "u", index, run)
        c.activate(lease)
        path = workspace.run_path("t", "u", run)
        path.mkdir(parents=True)
        (path / "marker").write_text(run)
        c.record_workspace(run, str(path))
    life = c.lifecycle("a" * 32)
    holder = life.begin("kernel")
    life.bind_kernel(holder, KERNEL, generation="sandbox:cid:1", service_uid="service", certificate="test")
    fail = Mock()
    new = SandboxRunCoordinator(client, journal, replace(owner, epoch="new"), workspace_root=tmp_path)
    new.owner_facts = SandboxOwnerFacts(journal, new.owner)
    new.owner_facts.initialize({"pid": 1, "start_ticks": "200", "boot_id": "boot", "container_id": "new",
                                "container_name": "runtime"})
    engine = SandboxRuntimeRecovery(new, lambda: nullcontext(api), observer, fail, workspace_root=tmp_path)
    client.reset_mock()
    return SimpleNamespace(**locals())


@pytest.mark.parametrize("proof", ["success", "stopped", "delayed", "running", "restart", "bind_failed"])
def test_lost_write_approval_tracks_original_launcher(pair, monkeypatch, proof):
    p = pair
    p.life.finish(p.holder)
    run = p.life.lease.run_id
    root = p.workspace.run_path("t", "u", run)
    (root / "outputs").mkdir()
    target = root / "outputs" / "report"
    target.write_text("before")
    state = SandboxRunState(SimpleNamespace(_retain_workspace=False))
    mapping = SandboxWorkspace(root, "/mnt/nexent/workdir/user/" + run)
    config = SandboxConfig(level=SandboxLevel.KUBERNETES, scope=SandboxScope.SYSTEM, task_state=state,
                           task_verifier=lambda _: mapping, shell_policy=ShellPolicy.RESTRICTED, run_lifecycle=p.life)
    p.backend.api_factory = lambda: nullcontext(p.api)
    gateway = SimpleNamespace(backend=p.backend, owner=p.owner, profile=p.profile, tls_client=Mock())
    gateway.tls_client.ca_file.read_text.return_value = "test"
    release = Mock()
    lease = SandboxEnvironmentLease(gateway, "sandbox:cid:1", lambda: None, release, None)
    lease.task_workspace = mapping
    pool = commands.SandboxPoolManager()
    pool._environment_leases[id(lease)] = lease
    monkeypatch.setattr(pool, "acquire_environment", Mock(return_value=lease))
    monkeypatch.setattr(commands.SandboxPoolManager, "get_instance", lambda: pool)
    if proof == "bind_failed":
        monkeypatch.setattr(p.life, "bind_process", Mock(side_effect=OSError("journal unavailable")))

    ws = Mock()
    ws.is_open.side_effect = [True, True, False]
    ws.read_stderr.return_value = b""
    ws.returncode = 0 if proof == "success" else None
    approvals = []
    stopped = proof in ("stopped", "bind_failed")

    def send(data):
        if data == b"1":
            approvals.append(p.journal.read_run(run).execution_refs)
            target.write_text(target.read_text() + "!")
            if proof != "success":
                raise ConnectionError("lost approval acknowledgement")

    def connect(*args, command, **kwargs):
        if LAUNCHER[-1] in command:
            header = b"PROCESS 31 42\n" if "-c" in command else b""
            response = b'{"version":3,"abi":5,"method":"controlled","stdout":"","stdout_truncated":false}'
            ws.read_stdout.side_effect = [header[:7], header[7:] + b"READY\n", response]
            return ws
        check = Mock(returncode=0 if stopped else 1)
        check.is_open.return_value = False
        check.read_stdout.return_value = check.read_stderr.return_value = b""
        return check

    ws.write_stdin.side_effect = send
    stream = Mock(side_effect=connect)
    monkeypatch.setattr("nexent.core.agents.sandbox_kubernetes_exec.stream", stream)
    ctx = commands.CommandContext(config, lambda *_: True)
    result = commands.execute_command(ctx, "write_file", ["outputs/report"], content="!", mode="append")
    if proof == "bind_failed":
        assert not approvals and target.read_text() == "before"
        return
    assert len(approvals) == 1 and list(approvals[0].values()) == ["31:42"]
    assert ws.write_stdin.call_args_list == [call(b"!"), call(b"1")]
    if proof == "success":
        assert result["mutation"] == "committed" and target.read_text() == "before!"
        assert not p.journal.read_run(run).execution_refs and state.pending is None
        stream.assert_called_once()
        release.assert_called_once()
        return
    assert result["status"] == result["mutation"] == "unknown"
    assert state.pending.prepared.command.content is None and state.root._retain_workspace
    assert stream.call_count == 2 and stream.call_args.kwargs["command"][-2:] == ["31", "42"]
    assert target.read_text() == "before!"
    if proof == "stopped":
        assert not p.journal.read_run(run).execution_refs
        assert not state.reconcile_pending(state.pending.execution_id, lambda _: "unknown")
        assert state.reconcile_pending(state.pending.execution_id,
                                       lambda _: "committed" if target.read_text() == "before!" else "unknown")
        release.assert_called_once()
        assert p.c.finish(p.life.lease)
    elif proof == "delayed":
        assert not p.c.finish(p.life.lease)
        pool._reconcile_executions()
        assert stream.call_count == 2
        assert not state.reconcile_pending(state.pending.execution_id, lambda _: "committed")
        state.close()
        pool._reconcile_executions()
        release.assert_not_called()
        stopped = True
        pool._reconcile_executions()
        pool._reconcile_executions()
        release.assert_called_once()
        assert state.root._retain_workspace
        assert p.journal.read_run(run).phase == "TERMINAL"
        assert p.c.reserve("t", "u", 1, "c" * 32)
    else:
        record = p.journal.read_run(run)
        assert record.phase == "UNKNOWN" and record.execution_refs == approvals[0]
        release.assert_not_called()
        assert not p.engine.recover()["recovered_runs"]
        assert target.read_text() == "before!"
        if proof == "restart":
            p.pod["status"]["containerStatuses"][0]["restartCount"] += 1
        stopped = True
        assert p.engine.recover()["recovered_runs"] == int(proof != "restart")
        assert root.exists() == (proof == "restart")
        if proof != "restart":
            assert p.journal.read_run(run).phase == "TERMINAL"
            assert p.new.reserve("t", "u", 1, "c" * 32)
    assert p.journal.read_run("b" * 32).phase == "ACTIVE"
    assert (p.path / "marker").read_text() == "b" * 32
    assert sum(LAUNCHER[-1] in item.kwargs["command"] for item in stream.call_args_list) == 1


@pytest.mark.parametrize("proof", ["stopped", "running", "restart", "lost", "live"])
def test_standalone_skill_recovery_after_controller_exit(pair, monkeypatch, proof):
    p = pair
    p.life.finish(p.holder)
    holder = p.life.begin("process")
    p.life.bind_process(holder, ("31", "42"), generation="sandbox:cid:1", service_uid="service", certificate="test")
    probe = Mock(return_value=proof == "stopped")
    monkeypatch.setattr("nexent.core.agents.sandbox_kubernetes_exec.confirm_session_exit", probe)
    if proof == "restart":
        p.pod["status"]["containerStatuses"][0]["restartCount"] += 1
    elif proof == "live":
        p.observer.process_stopped.return_value = False
    elif proof == "lost":
        probe.return_value = False
    for index in range(2):
        result = p.engine.recover()
        assert result["recovered_runs"] == int(proof == "stopped" and not index)
    if proof == "stopped":
        probe.assert_called_once()
        assert probe.call_args.args[3] == ("31", "42")
        p.fail.assert_called_once()
    else:
        assert holder in p.journal.read_run("a" * 32).execution_refs
        p.fail.assert_not_called()
        if proof in ("restart", "live"):
            probe.assert_not_called()
    assert p.journal.read_run("b" * 32).phase == "ACTIVE"
    p.tls.http.delete.assert_not_called()
    p.api.delete_namespaced_pod.assert_not_called()
    p.api.delete_namespaced_service.assert_not_called()


@pytest.mark.parametrize("active", [True, False])
def test_shared_recovery_is_scoped_and_idempotent(pair, active):
    p = pair
    if not active:
        p.life.unknown(p.holder)
    for index in range(2):
        result = p.engine.recover(startup=True)
        assert result["recovered_runs"] == 1 - index and not result["unknown_owners"]
    p.engine.verify_current_owner_resources_absent(time.monotonic() + 5)
    assert p.new.owner_facts.read("new")["gateway"]["epoch"] == "old"
    assert p.journal.read_run("a" * 32).phase == "TERMINAL"
    assert p.journal.read_run("b" * 32).phase == "ACTIVE"
    assert (p.path / "marker").read_text() == "b" * 32
    p.tls.http.delete.assert_called_once()
    assert p.tls.http.delete.call_args.args[0].endswith("/api/kernels/" + KERNEL)
    p.fail.assert_called_once()
    p.api.delete_namespaced_pod.assert_not_called()
    p.api.delete_namespaced_service.assert_not_called()


def test_last_shared_run_does_not_retire_live_pod(pair):
    p = pair
    p.c.finish(p.lease)
    p.life.unknown(p.holder)
    assert p.engine.recover(startup=True)["recovered_runs"] == 1
    p.engine.recover()
    p.api.delete_namespaced_pod.assert_not_called()
    p.api.delete_namespaced_service.assert_not_called()


@pytest.mark.parametrize("case", ["live", "service", "restart", "absent", "mismatch", "lost", "process", "deleting", "still_running", "path", "owner"])
def test_unproved_recovery_keeps_task_and_peer(pair, case):
    p = pair
    if case == "process":
        p.life.begin("process")
    if case != "live":
        p.life.unknown(p.holder)
    if case == "live":
        p.observer.process_stopped.return_value = False
    if case == "service":
        p.service["metadata"]["uid"] = "other"
    if case == "restart":
        p.pod["status"]["containerStatuses"][0]["restartCount"] += 1
    if case == "absent":
        p.tls.http.get.side_effect = [Mock(status_code=404)]
    if case == "mismatch":
        p.tls.http.get.side_effect = [Mock(status_code=200, json=lambda: {"id": "peer"})]
    if case == "deleting":
        p.service["metadata"]["deletionTimestamp"] = "now"
    if case == "still_running":
        p.tls.http.get.side_effect = [Mock(status_code=200, json=lambda: {"id": KERNEL}), Mock(status_code=200)]
    if case == "owner":
        p.engine.resume_gateway = {"service_uid": "unexpected"}
    if case == "path":
        p.engine.workspace_root = p.path
    if case == "lost":
        p.tls.http.delete.return_value.status_code = 404
    p.engine.recover()
    if case not in ("lost", "process", "still_running"):
        p.tls.http.delete.assert_not_called()
    assert p.journal.read_run("a" * 32).phase != "TERMINAL"
    assert p.journal.read_run("b" * 32).phase == "ACTIVE"
    p.api.delete_namespaced_pod.assert_not_called()
    p.api.delete_namespaced_service.assert_not_called()
    p.client.eval.assert_not_called()
    p.fail.assert_not_called()


def test_untrusted_kernel_path_rejected(pair):
    holder = pair.life.begin("kernel")
    with pytest.raises(SandboxCoordinationUnknown):
        pair.life.bind_kernel(holder, "../other", generation="sandbox:cid:1",
                              service_uid="service", certificate="test")


def test_lost_gateway_reply_freezes_only_its_run(pair):
    from requests.exceptions import ReadTimeout

    p = pair
    p.life.unknown(p.holder)
    p.tls.http.delete.side_effect = ReadTimeout()
    assert p.engine.recover(startup=True)["recovered_runs"] == 0
    assert p.journal.read_run("a" * 32).phase == "UNKNOWN"
    assert p.journal.read_run("b" * 32).phase == "ACTIVE"
    p.api.delete_namespaced_pod.assert_not_called()
    p.fail.assert_not_called()


def test_shared_scan_rotates_after_deadline(pair, monkeypatch):
    from runtime.sandbox import recovery as sandbox_recovery

    p = pair
    p.life.unknown(p.holder)
    p.facts.record_process_stopped()
    first, second = p.engine._run_paths()
    original = p.journal.read_run
    clock = Mock(return_value=0)

    def read(run):
        if run == first.stem:
            clock.return_value = 11
        return original(run)

    monkeypatch.setattr(p.journal, "read_run", read)
    monkeypatch.setattr(sandbox_recovery, "time", SimpleNamespace(monotonic=clock))
    with pytest.raises(SandboxCoordinationUnknown, match="deadline"):
        p.engine._recover_shared_executions(p.owner, p.facts.read("old"), 10, {})
    assert p.engine._run_paths() == [second, first]
    p.tls.http.delete.assert_not_called()


@pytest.mark.parametrize("changes", [
    {"gateway": {}}, {"execution_refs": []}, {"execution_refs": {"unknown": None}},
    {"gateway": None}, {"execution_refs": {"process:" + "a" * 32: "42:42"}},
])
def test_invalid_shared_receipt_is_never_recovered(pair, changes):
    record = pair.journal.read_run("a" * 32)
    with pytest.raises(SandboxCoordinationUnknown, match="Invalid shared"):
        replace(record, **changes).validate()


def test_lifecycle_rejects_cross_holder_rebinding_and_frozen_admission(pair):
    p = pair
    pin = {"generation": "sandbox:cid:1", "service_uid": "service", "certificate": "test"}
    with pytest.raises(SandboxCoordinationUnknown, match="Skill holder"):
        p.life.bind_process(p.holder, ("12", "13"), **pin)
    with pytest.raises(SandboxCoordinationUnknown, match="not available"):
        p.life.bind_kernel(p.holder, KERNEL, **pin)
    p.life.unknown(p.holder)
    with pytest.raises(SandboxCoordinationUnknown):
        p.life.begin("process")
    assert p.journal.read_run("a" * 32).execution_refs == {p.holder: KERNEL}


def test_gateway_handoff_rejects_unproven_or_conflicting_owner(pair):
    p = pair
    facts = p.new.owner_facts
    old = p.facts.read("old")
    pin = old["gateway"]
    with pytest.raises(SandboxCoordinationUnknown, match="predecessor"):
        facts.pin_gateway(pin, previous=old)
    with pytest.raises(SandboxCoordinationUnknown, match="not ready"):
        facts.pin_gateway(pin)
    p.facts.record_process_stopped()
    old = p.facts.read("old")
    facts.pin_gateway(pin, previous=old)
    with pytest.raises(SandboxCoordinationUnknown, match="predecessor changed"):
        facts.pin_gateway(pin, previous={**old, "pod_uid": "other"})
    with pytest.raises(SandboxCoordinationUnknown, match="gateway changed"):
        facts.pin_gateway({**pin, "service_uid": "other"})
    with pytest.raises(SandboxCoordinationUnknown, match="owner facts"):
        facts.validate({**old, "gateway": {}})
    assert facts.read("new")["gateway"] == pin


def test_unconfirmed_scan_checks_deadline_and_ignores_other_owners(pair):
    with pytest.raises(SandboxCoordinationUnknown, match="deadline"):
        pair.engine._has_unconfirmed_shared_task(pair.owner, time.monotonic() - 1)
    assert not pair.engine._has_unconfirmed_shared_task(pair.new.owner, time.monotonic() + 3)
    assert pair.engine._has_unconfirmed_shared_task(pair.owner, time.monotonic() + 3)
