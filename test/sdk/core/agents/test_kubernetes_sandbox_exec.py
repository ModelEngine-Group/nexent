# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import json
from contextlib import nullcontext
from unittest.mock import Mock

import pytest
from nexent.core.agents.sandbox_contracts import SandboxOwner, SystemSandboxProfile
from nexent.core.agents.sandbox_kubernetes_exec import KubernetesProcessAdapter


@pytest.fixture
def process(mocker):
    api = Mock()
    api.read_namespaced_pod.return_value = {}
    api.read_namespaced_service.return_value = {'metadata': {'uid': 'service'}}
    backend = Mock()
    backend.api_factory.side_effect = lambda: nullcontext(api)
    backend.resource_name.return_value = 'owned-sandbox'
    backend.generation.return_value = 'pod:container:0'
    backend.manifests.return_value = ({}, {})
    owner = SandboxOwner('test', 'namespace', 'runtime', 'uid', '10.0.0.1', 'epoch')
    profile = SystemSandboxProfile('sandbox:image', 'claim')
    ws = Mock()
    ws.is_open.return_value = False
    ws.read_stdout.return_value = b'out'
    ws.read_stderr.return_value = b'error'
    ws.returncode = 7
    stream = mocker.patch('nexent.core.agents.sandbox_kubernetes_exec.stream', return_value=ws)
    adapter = KubernetesProcessAdapter(backend, owner, profile, 'pod:container:0')
    adapter.gateway = Mock()
    adapter.gateway.tls_client.ca_file.read_text.return_value = 'certificate'
    return adapter, backend, ws, stream


def test_real_exit_channels_and_fixed_nonroot_command(process):
    adapter, _, ws, stream = process
    result = adapter.run(['python', 'a b.py', '$(literal)'], cwd='/mnt/nexent/workdir/run',
                         env={'VALUE': 'x y'}, timeout_seconds=5)
    assert (result.stdout, result.stderr, result.exit_code) == (b'out', b'error', 7)
    kwargs = stream.call_args.kwargs
    assert kwargs['container'] == 'sandbox' and kwargs['tty'] is False and kwargs['stdin'] is False
    assert 'user' not in kwargs and 'environment' not in kwargs and 'workdir' not in kwargs
    command = kwargs['command']
    assert command[:4] == ['timeout', '--signal=TERM', '--kill-after=2', '5.0']
    payload = json.loads(command[-1])
    assert payload == {'argv': ['python', 'a b.py', '$(literal)'], 'cwd': '/mnt/nexent/workdir/run',
                       'env': {'VALUE': 'x y'}}
    ws.close.assert_called_once()


@pytest.mark.parametrize('status', [130, None])
def test_task_cancel_sends_stop_and_requires_remote_exit(process, status):
    adapter, _, ws, stream = process
    adapter.run_lifecycle = lifetime = Mock()
    ws.is_open.side_effect = [True, False]
    ws.returncode = status
    adapter.check_cancelled = Mock(side_effect=[None, RuntimeError('cancelled')])
    with pytest.raises(RuntimeError, match='cancelled' if status else 'definitive exit'):
        adapter.run(['python', 'task.py'], cwd='/tmp', env={}, timeout_seconds=2, stop_on_cancel=True)
    assert stream.call_count == 1 and stream.call_args.kwargs['stdin'] is True
    ws.write_stdin.assert_called_once_with(b'0')
    ws.close.assert_called_once()
    assert lifetime.finish.call_count == int(status is not None)
    assert lifetime.unknown.call_count == int(status is None)


@pytest.mark.parametrize('argv,cwd,env,timeout', [([], '/tmp', {}, 1), (['true'], 'relative', {}, 1),
                                               (['true'], '/tmp', {'A=B': 'x'}, 1),
                                               (['true'], '/tmp', {}, 0), (['true'], '/tmp', {}, float('inf'))])
def test_invalid_process_parameters_do_not_exec(process, argv, cwd, env, timeout):
    adapter, _, _, stream = process
    with pytest.raises(ValueError):
        adapter.run(argv, cwd=cwd, env=env, timeout_seconds=timeout)
    stream.assert_not_called()


@pytest.mark.parametrize('failure', ['connect', 'cancel', 'missing_status', 'output_limit'])
def test_uncertain_process_keeps_reservation_without_replay(process, failure):
    adapter, _, ws, stream = process
    lifetime = Mock()
    lifetime.begin.return_value = 'process:holder'
    adapter.run_lifecycle = lifetime
    if failure == 'connect':
        stream.side_effect = RuntimeError('lost response after exec request')
    elif failure == 'cancel':
        ws.is_open.return_value = True
        adapter.check_cancelled = Mock(side_effect=[None, RuntimeError('cancelled')])
    elif failure == 'missing_status':
        ws.returncode = None
    else:
        ws.read_stdout.return_value = b'x' * (16 * 1024 * 1024 + 1)
    with pytest.raises(RuntimeError):
        adapter.run(['python', 'business.py'], cwd='/tmp', env={}, timeout_seconds=1)
    lifetime.begin.assert_called_once_with('process')
    lifetime.unknown.assert_called_once_with('process:holder')
    lifetime.finish.assert_not_called()
    assert stream.call_count == 1


def test_preflight_failure_does_not_retain_process_lifetime(process):
    adapter, backend, _, stream = process
    adapter.run_lifecycle = lifetime = Mock()
    backend.generation.return_value = 'replacement'
    with pytest.raises(RuntimeError, match='generation'):
        adapter.run(['true'], cwd='/tmp', env={}, timeout_seconds=1)
    lifetime.begin.assert_not_called()
    stream.assert_not_called()


def test_observed_exit_releases_even_if_final_generation_check_fails(process):
    adapter, backend, ws, _ = process
    adapter.run_lifecycle = lifetime = Mock()
    backend.generation.side_effect = [adapter.generation, 'replacement']
    with pytest.raises(RuntimeError, match='generation'):
        adapter.run(['true'], cwd='/tmp', env={}, timeout_seconds=1)
    lifetime.finish.assert_called_once_with(lifetime.begin.return_value)
    lifetime.unknown.assert_not_called()
    ws.close.assert_called_once()


def test_streamed_channels_are_collected_before_definitive_exit(process):
    adapter, _, ws, _ = process
    ws.is_open.side_effect = [True, False]
    ws.read_stdout.side_effect = [b'first', b'last']
    ws.read_stderr.side_effect = [b'warning', b'']
    result = adapter.run(['true'], cwd='/tmp', env={}, timeout_seconds=1)
    assert result.stdout == b'firstlast' and result.stderr == b'warning'
    ws.update.assert_called_once()
    ws.close.assert_called_once()


@pytest.mark.parametrize('failure', ['deadline', 'output_limit'])
def test_active_stream_bounds_leave_execution_unknown_without_replay(process, monkeypatch, failure):
    import nexent.core.agents.sandbox_kubernetes_exec as module

    adapter, _, ws, stream = process
    lifetime = adapter.run_lifecycle = Mock()
    ws.is_open.return_value = True
    if failure == 'deadline':
        monkeypatch.setattr(module.time, 'monotonic', Mock(side_effect=[0, 10]))
        expected = TimeoutError
    else:
        ws.read_stdout.return_value = b'x' * (16 * 1024 * 1024 + 1)
        expected = RuntimeError
    with pytest.raises(expected):
        adapter.run(['true'], cwd='/tmp', env={}, timeout_seconds=1)
    lifetime.unknown.assert_called_once_with(lifetime.begin.return_value)
    lifetime.finish.assert_not_called()
    assert stream.call_count == 1
    ws.close.assert_called_once()


def test_isolated_launcher_does_not_use_environment_wrapper(process):
    adapter, _, ws, stream = process
    dispatch, scope = Mock(), Mock()
    argv = ['/usr/local/bin/python3', '-I', '-S', '-B', '/usr/local/libexec/nexent/launcher.py', '{}']
    result = adapter.run(argv, cwd='/', env={}, timeout_seconds=2, launcher=dispatch, cancellation_scope=scope)
    assert stream.call_args.kwargs['command'] == ['/usr/bin/timeout', '--signal=TERM', '--kill-after=2', '2.0', *argv]
    dispatch.start.assert_called_once_with()
    dispatch.finish.assert_called_once_with(7)
    scope.register_closer.call_args.args[0]()
    ws.write_stdin.assert_called_once_with(b"0")
    scope.unregister_closer.assert_called_once_with(scope.register_closer.return_value)
    assert (result.stdout, result.stderr) == (b'out', b'error')


@pytest.mark.parametrize('in_loop', [True, False])
def test_launcher_response_limit_includes_trailing_stderr(process, in_loop):
    adapter, _, ws, stream = process
    dispatch = Mock()
    ws.is_open.return_value = in_loop
    ws.read_stderr.return_value = b'x' * (512 * 1024)
    argv = ['/usr/local/bin/python3', '-I', '-S', '-B', '/usr/local/libexec/nexent/launcher.py', '{}']
    with pytest.raises(RuntimeError, match='bounded'):
        adapter.run(argv, cwd='/', env={}, timeout_seconds=2, launcher=dispatch)
    dispatch.finish.assert_not_called()
    stream.assert_called_once()
    ws.close.assert_called_once()


_SKILL = ['/usr/local/bin/python3', '-I', '-S', '-B', '/usr/local/libexec/nexent/task_guard.py',
          '/mnt/nexent/workdir/user/' + 'a' * 32, '5', 'python', 'task.py']


def test_skill_cannot_start_when_journal_binding_fails(process):
    adapter, _, ws, _ = process
    lifetime = adapter.run_lifecycle = Mock()
    lifetime.bind_process.side_effect = RuntimeError('journal unavailable')
    ws.read_stdout.return_value = b'SKILL 31 42\n'
    with pytest.raises(RuntimeError, match='journal unavailable'):
        adapter.run(_SKILL, cwd='/', env={}, timeout_seconds=8, stop_on_cancel=True)
    ws.write_stdin.assert_not_called()
    lifetime.finish.assert_not_called()
    lifetime.unknown.assert_called_once()


def test_skill_reference_is_consumed_before_business_stdout(process):
    adapter, _, ws, stream = process
    adapter.run_lifecycle = Mock()
    ws.is_open.side_effect = [True, False]
    ws.read_stdout.side_effect = [b'SKILL 31', b' 42\nSKILL 2 3\nresult']
    result = adapter.run(_SKILL, cwd='/', env={}, timeout_seconds=8, stop_on_cancel=True)
    assert result.stdout == b'SKILL 2 3\nresult'
    adapter.run_lifecycle.bind_process.assert_called_once_with(
        adapter.run_lifecycle.begin.return_value, ('31', '42'), generation=adapter.generation,
        service_uid='service', certificate='certificate',
    )
    ws.write_stdin.assert_called_once_with(b'1')
    assert stream.call_count == 1


@pytest.mark.parametrize('proof', ['stopped', 'active', 'changed', 'missing', 'invalid'])
def test_lost_skill_checks_only_its_session_and_never_replays(process, proof):
    adapter, backend, ws, stream = process
    lifetime = adapter.run_lifecycle = Mock()
    ws.returncode = None
    ws.read_stdout.return_value = b'SKILL 31 42\nignored'
    if proof == 'missing':
        ws.read_stdout.return_value = b''
    if proof == 'invalid':
        ws.read_stdout.return_value = b'SKILL 0 0\nSKILL 31 42\n'
    check = Mock()
    check.is_open.return_value = False
    check.read_stderr.return_value = check.read_stdout.return_value = b''
    check.returncode = 0 if proof != 'active' else 1
    stream.side_effect = [ws, check]
    if proof == 'changed':
        backend.generation.side_effect = [adapter.generation, 'new']
    with pytest.raises(RuntimeError, match='Skill identity' if proof == 'invalid' else 'definitive exit'):
        adapter.run(_SKILL, cwd='/', env={}, timeout_seconds=8, stop_on_cancel=True)
    assert lifetime.finish.call_count == int(proof == 'stopped')
    assert lifetime.unknown.call_count == int(proof != 'stopped')
    assert stream.call_count == (2 if proof in ('active', 'stopped') else 1)
    if stream.call_count == 2:
        probe = stream.call_args.kwargs['command']
        assert 'task.py' not in str(probe)
        assert probe[-2:] == ['31', '42']


def test_invalid_isolated_request_never_dispatches(process):
    adapter, _, _, stream = process
    dispatch = Mock()
    with pytest.raises(ValueError):
        adapter.run(['python', '-c', 'pass'], cwd='/', env={}, timeout_seconds=2, launcher=dispatch)
    dispatch.start.assert_not_called()
    stream.assert_not_called()


def test_mutation_handshake_never_blocks_waiting_for_stderr(process):
    adapter, _, ws, stream = process
    dispatch = Mock()
    channel = dispatch.channel
    channel.receive.return_value = b""
    ws.read_stderr.return_value = b""
    ws.read_stdout.return_value = b"READY\n"
    argv = ['/usr/local/bin/python3', '-I', '-S', '-B', '/usr/local/libexec/nexent/launcher.py', '{}']
    adapter.run(argv, cwd='/', env={}, timeout_seconds=2, launcher=dispatch, mutation=channel)
    assert stream.call_args.kwargs["stdin"] is True
    ws.read_stdout.assert_called_once_with(timeout=0)
    ws.read_stderr.assert_called_once_with(timeout=0)
    channel.send_body.assert_called_once_with(ws.write_stdin)
    channel.receive.assert_called_once_with(b"READY\n", ws.write_stdin)


@pytest.mark.parametrize("header", [b"READY\n", b"PROCESS 31 31\nREADY\n", b"PROCESS 1 42\nREADY\n"])
def test_tracked_mutation_rejects_missing_or_invalid_session(process, header):
    from nexent.core.agents.sandbox.commands import LAUNCHER

    adapter, _, ws, _ = process
    adapter.run_lifecycle = Mock()
    dispatch = Mock()
    ws.read_stdout.return_value = header
    with pytest.raises(RuntimeError, match="identity"):
        adapter.run([*LAUNCHER, "{}"], cwd="/", env={}, timeout_seconds=2, launcher=dispatch,
                    mutation=dispatch.channel)
    adapter.run_lifecycle.bind_process.assert_not_called()
    dispatch.channel.receive.assert_not_called()
    ws.write_stdin.assert_not_called()


def test_lost_launcher_keeps_runtime_process_holder_for_reconciliation(process):
    adapter, _, ws, _ = process
    dispatch = Mock()
    lifetime = adapter.run_lifecycle = Mock()
    ws.returncode = None
    argv = ['/usr/local/bin/python3', '-I', '-S', '-B', '/usr/local/libexec/nexent/launcher.py', '{}']
    with pytest.raises(RuntimeError, match='definitive exit'):
        adapter.run(argv, cwd='/', env={}, timeout_seconds=2, launcher=dispatch)
    dispatch.defer_process_finish.assert_called_once_with(lifetime, lifetime.begin.return_value)
    lifetime.unknown.assert_called_once_with(lifetime.begin.return_value)
    lifetime.finish.assert_not_called()


@pytest.mark.parametrize("status", [130, None])
def test_cancelled_native_read_drains_one_stop_before_reporting_exit(process, status):
    from concurrent.futures import CancelledError

    from nexent.core.agents.sandbox.commands import LAUNCHER
    from nexent.core.concurrency import RunCancellationScope

    adapter, _, ws, stream = process
    scope, dispatch = RunCancellationScope(), Mock()
    ws.is_open.side_effect = [True, True, False]
    ws.update.side_effect = lambda **kwargs: scope.cancel()
    ws.returncode = status

    def check():
        if scope.cancelled:
            raise CancelledError

    adapter.check_cancelled = check
    with pytest.raises(CancelledError if status else RuntimeError):
        adapter.run([*LAUNCHER, "{}"], cwd="/", env={}, timeout_seconds=5, launcher=dispatch,
                    cancellation_scope=scope)
    ws.write_stdin.assert_called_once_with(b"0")
    assert stream.call_count == 1 and stream.call_args.kwargs["stdin"] is True
    if status:
        dispatch.finish.assert_called_once_with(status)
    else:
        dispatch.finish.assert_not_called()


@pytest.mark.parametrize("case", ["stopped", "running", "expired", "timeout", "lost"])
def test_session_exit_probe_requires_clean_bounded_result(case, mocker):
    from nexent.core.agents import sandbox_kubernetes_exec as transport

    ws = Mock(returncode=int(case == "running"))
    ws.read_stdout.return_value = ws.read_stderr.return_value = b""
    ws.is_open.side_effect = [True, True, False]
    if case == "lost":
        ws.update.side_effect = ConnectionError("lost")
    stream = mocker.patch.object(transport, "stream", return_value=ws)
    clock = iter([0, 1, 4 if case == "timeout" else 2])
    mocker.patch.object(transport, "time", monotonic=lambda: next(clock))
    stopped = transport.confirm_session_exit(Mock(), "pod", "ns", ("31", "42"), 0 if case == "expired" else 3)
    assert stopped is (case == "stopped")
    if case == "expired":
        stream.assert_not_called()
    else:
        ws.close.assert_called_once()
        assert not stream.call_args.kwargs["stdin"]
