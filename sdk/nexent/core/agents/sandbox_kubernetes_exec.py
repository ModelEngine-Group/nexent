# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Kubernetes exec transport; never retry a command whose effects are unknown."""

from __future__ import annotations

import json
import math
import re
import time
from pathlib import PurePosixPath
from typing import Mapping, Sequence

from kubernetes.stream import stream

from nexent.core.agents.sandbox_contracts import ScriptProcessResult
from nexent.core.agents.sandbox_kubernetes import _document


# Only the remote process reads its inherited execution environment. Deployment
# configuration is injected into the SDK and is never read from the host here.
_EXEC = """import json, os, sys
p = json.loads(sys.argv[1])
os.chdir(p['cwd'])
env = dict(os.environ)
env.update(p['env'])
os.execvpe(p['argv'][0], p['argv'], env)
"""

# The guard starts this child in a new session. Emit one control line before
# exec, while the script cannot yet supply stdout. No result is read from disk.
_GUARD = ('/usr/local/bin/python3', '-I', '-S', '-B', '/usr/local/libexec/nexent/task_guard.py')
_SKILL_EXEC = """import os, sys
if os.getsid(0) != os.getpid() or os.getppid() <= 1:
    sys.exit(125)
print('SKILL', os.getppid(), os.getpid(), flush=True)
if os.read(0, 1) != b'1':
    sys.exit(125)
os.execvp(sys.argv[1], sys.argv[1:])
"""

# GNU timeout remains the parent. execv preserves the session leader's PID.
# Leave stdin untouched: only the launcher can consume the body and decision.
_MUTATION_EXEC = """import os, sys
os.setsid()
print('PROCESS', os.getppid(), os.getpid(), flush=True)
os.execv(sys.argv[1], sys.argv[1:])
"""

# A second, read-only exec can confirm absence, never signal or replay a task.
# Retain the reference if either PID was reused or inspection is incomplete.
_SESSION_EXIT = """import os, sys, time
parent, session = map(int, sys.argv[1:])
for attempt in range(20):
    for entry in os.listdir('/proc'):
        if not entry.isdecimal():
            continue
        pid = int(entry)
        try:
            if pid in (parent, session) or os.getsid(pid) == session:
                break
        except ProcessLookupError:
            continue
    else:
        sys.exit(0)
    time.sleep(.05)
sys.exit(1)
"""


def confirm_session_exit(api, name, namespace, reference, deadline):
    """Probe a previously verified Pod without replaying or signalling any process."""
    ws = None
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        ws = stream(api.connect_get_namespaced_pod_exec, name, namespace, container='sandbox',
                    command=[*_GUARD[:4], '-c', _SESSION_EXIT, *reference],
                    stderr=True, stdout=True, stdin=False, tty=False, binary=True,
                    _preload_content=False, _request_timeout=min(3, remaining))
        while ws.is_open():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            ws.update(timeout=min(.2, remaining))
        return (type(ws.returncode) is int and ws.returncode == 0
                and not ws.read_stdout(timeout=0) and not ws.read_stderr(timeout=0))
    except Exception:
        return False
    finally:
        if ws is not None:
            ws.close()


class KubernetesProcessAdapter:
    def __init__(self, backend, owner, profile, generation: str, *, check_cancelled=lambda: None,
                 run_lifecycle=None, gateway=None):
        self.execution_pending = False
        self.gateway = gateway
        self.backend, self.owner, self.profile = backend, owner, profile
        self.generation = generation
        self.check_cancelled = check_cancelled
        self.run_lifecycle = run_lifecycle

    def _assert_generation(self, api):
        pod = _document(api.read_namespaced_pod(
            self.backend.resource_name(self.owner), self.owner.namespace, _request_timeout=10,
        ))
        self.backend.validate_resource(pod, self.backend.manifests(self.owner, self.profile)[0])
        if self.backend.generation(pod) != self.generation:
            raise RuntimeError('Sandbox container generation changed; command cannot resume')

    def _session_stopped(self, reference):
        try:
            with self.backend.api_factory() as api:
                self._assert_generation(api)
                stopped = confirm_session_exit(api, self.backend.resource_name(self.owner), self.owner.namespace,
                                               reference, time.monotonic() + 5)
                self._assert_generation(api)
                return stopped
        except Exception:
            return False

    def run(self, argv: Sequence[str], *, cwd: str, env: Mapping[str, str],
            timeout_seconds: float, launcher=None, cancellation_scope=None, mutation=None,
            stop_on_cancel=False) -> ScriptProcessResult:
        if (not argv or isinstance(argv, str) or any(not isinstance(v, str) or '\0' in v for v in argv)
                or not argv[0] or not PurePosixPath(cwd).is_absolute() or '\0' in cwd
                or not isinstance(timeout_seconds, (int, float)) or isinstance(timeout_seconds, bool)
                or not math.isfinite(timeout_seconds) or timeout_seconds <= 0
                or any(not isinstance(k, str) or not k or '=' in k or '\0' in k
                       or not isinstance(v, str) or '\0' in v for k, v in env.items())):
            raise ValueError('Invalid sandbox process parameters')
        if stop_on_cancel and (launcher is not None or cancellation_scope is not None):
            raise ValueError("Task control requires exclusive stdin")
        if mutation is not None and (launcher is None or getattr(launcher, "channel", None) is not mutation):
            raise ValueError('Unbound mutation channel')
        self.check_cancelled()
        skill = stop_on_cancel and self.run_lifecycle is not None and tuple(argv[:5]) == _GUARD
        track_write = mutation is not None and self.run_lifecycle is not None
        if skill:
            argv = [*argv[:7], '--confirm-session', *_GUARD[:4], '-c', _SKILL_EXEC, *argv[7:]]
        timeout = ['--signal=TERM', '--kill-after=2', str(float(timeout_seconds))]
        if launcher is not None:
            from nexent.core.agents.sandbox.commands import LAUNCHER, RESPONSE_LIMIT

            if cwd != '/' or env or tuple(argv[:-1]) != LAUNCHER:
                raise ValueError('Invalid isolated launcher')
            if track_write:
                argv = [*LAUNCHER[:4], '-c', _MUTATION_EXEC, *argv]
            command = ['/usr/bin/timeout', *timeout, *argv]
            limit = RESPONSE_LIMIT
        else:
            payload = json.dumps({'argv': list(argv), 'cwd': cwd, 'env': dict(env)}, separators=(',', ':'))
            command = ['timeout', *timeout, 'python', '-c', _EXEC, payload]
            limit = 16 * 1024 * 1024
        # Closing the exec socket does not promise process-tree termination. GNU
        # timeout bounds the remote command independently of a disconnected caller.
        deadline = time.monotonic() + timeout_seconds + 5
        with self.backend.api_factory() as api:
            self._assert_generation(api)
            if skill or track_write:
                service = _document(api.read_namespaced_service(
                    self.backend.resource_name(self.owner), self.owner.namespace, _request_timeout=3,
                ))
                self.backend.validate_resource(service, self.backend.manifests(self.owner, self.profile)[1])
                pin = {'generation': self.generation, 'service_uid': service['metadata']['uid'],
                       'certificate': self.gateway.tls_client.ca_file.read_text(encoding='ascii')}
            holder = self.run_lifecycle.begin('process') if self.run_lifecycle is not None else None
            ws, token, attempted, exited = None, None, False, False
            stdout, stderr = bytearray(), bytearray()
            reference = None
            header = bytearray()

            def drain():
                nonlocal reference
                # Only update() may wait. A launcher waiting for the decision
                # on stdin normally produces no stderr at all.
                out, err = ws.read_stdout(timeout=0), ws.read_stderr(timeout=0)
                if (skill or track_write) and reference is None:
                    label = b'SKILL' if skill else b'PROCESS'
                    error = 'Invalid shared Skill identity' if skill else 'Invalid mutation process identity'
                    line, sep, out = out.partition(b'\n')
                    if len(header) + len(line) > 48:
                        raise RuntimeError(error)
                    header.extend(line)
                    if sep:
                        match = re.fullmatch(label + rb' ([1-9][0-9]{0,8}) ([1-9][0-9]{0,8})', header)
                        if match and min(map(int, match.groups())) > 1 and match[1] != match[2]:
                            reference = tuple(value.decode('ascii') for value in match.groups())
                            self.run_lifecycle.bind_process(holder, reference, **pin)
                            if skill:
                                self.check_cancelled()
                                ws.write_stdin(b'1')
                        else:
                            raise RuntimeError(error)
                if mutation is not None:
                    out = mutation.receive(out, ws.write_stdin)
                if len(stdout) + len(stderr) + len(out) + len(err) > limit:
                    raise RuntimeError('Sandbox exec output exceeds the bounded control response')
                stdout.extend(out)
                stderr.extend(err)

            try:
                if launcher is not None:
                    launcher.start()
                # The request may commit remotely even if opening its stream fails.
                attempted = True
                self.execution_pending = stop_on_cancel
                ws = stream(api.connect_get_namespaced_pod_exec, self.backend.resource_name(self.owner),
                            self.owner.namespace, container='sandbox', command=command,
                            stderr=True, stdout=True, stdin=launcher is not None or stop_on_cancel, tty=False, binary=True,
                            _preload_content=False, _request_timeout=min(10, timeout_seconds + 5))
                if mutation is not None:
                    mutation.send_body(ws.write_stdin)
                elif cancellation_scope is not None:
                    token = cancellation_scope.register_closer(lambda: ws.write_stdin(b"0"))
                cancelled = None
                while ws.is_open():
                    if mutation is None and cancelled is None:
                        try:
                            self.check_cancelled()
                        except BaseException as exc:
                            if not stop_on_cancel and launcher is None:
                                raise
                            # Keep draining until the original exec confirms exit.
                            cancelled = exc
                            if token is None:
                                ws.write_stdin(b"0")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError('Sandbox exec transport deadline exceeded; effects may be incomplete')
                    ws.update(timeout=min(0.2, remaining))
                    drain()
                drain()
                exit_code = ws.returncode
                if type(exit_code) is not int or not 0 <= exit_code <= 255:
                    raise RuntimeError('Sandbox exec closed without a definitive exit status')
                exited = True
                if launcher is not None:
                    launcher.finish(exit_code)
                self.execution_pending = False

                self._assert_generation(api)
                if cancelled is not None:
                    raise cancelled
                return ScriptProcessResult(bytes(stdout), bytes(stderr), exit_code)
            finally:
                try:
                    if token is not None:
                        cancellation_scope.unregister_closer(token)
                    if ws is not None:
                        ws.close()
                finally:
                    if holder is not None:
                        stopped = exited or not attempted or (reference is not None and self._session_stopped(reference))
                        if stopped:
                            self.execution_pending = False
                            self.run_lifecycle.finish(holder)
                        else:
                            if launcher is not None:
                                launcher.defer_process_finish(self.run_lifecycle, holder)
                            self.run_lifecycle.unknown(holder)
                        if track_write and reference and not exited:
                            launcher.defer_write_cleanup(lambda: stopped or self._session_stopped(reference))
