# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Synchronous, bounded sandbox command execution on an existing environment lease."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import time
from concurrent.futures import CancelledError
from dataclasses import dataclass, replace
from uuid import uuid4

from nexent.core.agents.sandbox.command_spec import OUTPUT_LIMIT, VERSION, prepare_command
from nexent.core.agents.sandbox.commands import RESPONSE_LIMIT, CommandContext, borrow_command
from nexent.core.agents.sandbox.config import SandboxLevel
from nexent.core.agents.sandbox.execution import SandboxPoolManager, _docker_frames, _docker_send
from nexent.core.agents.sandbox_contracts import ScriptProcessResult


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CommandReceipt:
    """Trusted execution metadata, separate from user-controlled output."""

    call_id: str
    phase: str
    level: str | None
    scope: str | None
    method: str | None
    instance: str | None
    elapsed_ms: int | None
    exit_code: int | None


class MutationChannel:
    """A single bounded payload and a single decision, never an interactive shell."""

    READY = b"READY\n"

    def __init__(self, dispatch):
        self.dispatch = dispatch
        self.committed = False
        self.refusal = None
        self._decided = False
        self._prefix = bytearray()

    def send_body(self, send):
        prepared = self.dispatch.prepared
        content = prepared.command.content
        # Retained execution records need metadata only, even when the send fails.
        self.dispatch.prepared = replace(prepared, command=replace(prepared.command, content=None))
        if content:
            send(content.encode("utf-8"))

    def _approve(self):
        request = self.dispatch
        request.remaining()
        request.prepared.lease.connection
        request.remaining()
        with request.state._lock:
            if request.state._closed or request.state._frozen:
                raise CancelledError

    def receive(self, data, send):
        if self._decided or not data:
            return data
        count = min(len(data), len(self.READY) - len(self._prefix))
        self._prefix.extend(data[:count])
        if not self.READY.startswith(self._prefix):
            raise RuntimeError("Invalid mutation handshake")
        if self._prefix == self.READY:
            self._decided = True
            try:
                self._approve()
            except Exception as error:
                self.refusal = error
                send(b"0")
            else:
                # Even a failed send can have committed remotely.
                self.committed = True
                send(b"1")
        return data[count:]


class _Dispatch:
    """A lost stream leaves this execution and its release callback on the run."""

    def __init__(self, state, info, prepared, deadline, call_id):
        self.state, self.info, self.prepared = state, info, prepared
        self.deadline, self.call_id = deadline, call_id
        self.execution_id = uuid4().hex
        self.generation = prepared.lease.generation
        self.level, self.scope = info.config.level.value, info.config.scope.value
        self.release = None
        self.reconciling = False
        self._process_holder = None
        self.session_probe = None
        self.exit_code = None
        self.started = None
        self.journal = None
        self.channel = MutationChannel(self) if prepared.command.mutating else None

    def defer_process_finish(self, lifecycle, holder):
        """Keep the exact Runtime process holder when a Pod exec stream is lost."""
        self._process_holder = (lifecycle, holder)

    def defer_write_cleanup(self, probe):
        """A closed run never publishes uncertain files. Only its original process may release the lease."""
        self.session_probe = probe
        self.prepared.lease.defer_session_cleanup(
            lambda: self.state.reconcile_pending(self.execution_id, discard=True)
        )

    def release_reconciled(self):
        if self.release is None:
            return
        if self._process_holder is not None:
            lifecycle, holder = self._process_holder
            lifecycle.finish(holder)
            self._process_holder = None
        if self.journal is not None:
            self.journal.finish(self.execution_id)
        self.release()
        self.release = None

    def remaining(self):
        _check_cancelled(self.info)
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        return remaining

    def start(self):
        release = self.prepared.lease.retain_execution()
        try:
            self.remaining()
            lease = self.prepared.lease
            lease.connection
            if lease.docker_references is not None:
                lease.docker_references.add(self.generation, "exec", self.execution_id)
                self.journal = lease.docker_references
            with self.state._lock:
                if self.state._closed or self.state._frozen:
                    raise RuntimeError("Sandbox run closed")
                self.started = time.monotonic()
                self.release = release
                self.state._pending[self.execution_id] = self
        except BaseException:
            if self.journal is not None:
                self.journal.finish(self.execution_id)
            release()
            raise

    def finish(self, code):
        self.exit_code = code
        if self.channel is None or not self.channel.committed:
            self.confirm()

    def confirm(self):
        self.release_reconciled()
        with self.state._lock:
            self.state._pending.pop(self.execution_id, None)

    def run(self):
        lease = self.prepared.lease
        owner = lease.connection
        argv = self.prepared.launcher_argv()
        config = self.info.config
        if config.level is SandboxLevel.DOCKER:
            result = self._docker(owner.container.client.api, argv)
        elif config.level is SandboxLevel.KUBERNETES:
            from nexent.core.agents.sandbox_kubernetes_exec import KubernetesProcessAdapter

            adapter = KubernetesProcessAdapter(
                owner.backend, owner.owner, owner.profile, self.generation,
                check_cancelled=lambda: _check_cancelled(self.info), run_lifecycle=config.run_lifecycle, gateway=owner,
            )
            result = adapter.run(
                argv, cwd="/", env={}, timeout_seconds=self.remaining(),
                launcher=self, cancellation_scope=self.info.cancellation_scope, mutation=self.channel,
            )
        else:
            raise PermissionError("Unsupported sandbox target")
        if self.channel is not None and not self.channel.committed:
            if self.channel.refusal is not None and result.exit_code == 130:
                raise self.channel.refusal
            if result.exit_code == 0:
                raise RuntimeError("Missing publication decision")
        lease.connection  # Discard all output on replacement or revocation.
        _check_cancelled(self.info)
        return result

    def _docker(self, api, argv):
        target = self.generation[0]
        command = ["/usr/bin/timeout", "--signal=TERM", "--kill-after=2", str(self.remaining()), *argv]
        created = api.exec_create(
            target, command, stdin=True, stdout=True, stderr=True, tty=False, workdir="/",
        )
        exec_id = created.get("Id")
        if not isinstance(exec_id, str) or not exec_id:
            raise RuntimeError("Missing Docker execution identity")
        self.execution_id = exec_id
        self.start()
        stream = api.exec_start(exec_id, socket=True, tty=False)
        scope, token = self.info.cancellation_scope, None
        stdout, stderr = bytearray(), bytearray()

        def send(data):
            _docker_send(stream, data)

        try:
            if self.channel is not None:
                self.channel.send_body(send)
            elif scope is not None:
                token = scope.register_closer(lambda: send(b"0"))
            for out, err in _docker_frames(stream):
                out, err = out or b"", err or b""
                if self.channel is not None:
                    out = self.channel.receive(out, send)
                if len(stdout) + len(stderr) + len(out) + len(err) > RESPONSE_LIMIT:
                    raise RuntimeError("Oversized launcher response")
                stdout.extend(out)
                stderr.extend(err)
        finally:
            try:
                if token is not None:
                    scope.unregister_closer(token)
                stream.close()
            finally:
                status = api.exec_inspect(exec_id)
                code = status.get("ExitCode")
                if (status.get("ID") != exec_id or status.get("ContainerID") != target
                        or status.get("Running") is not False
                        or type(code) is not int or not 0 <= code <= 255):
                    raise RuntimeError("Unconfirmed Docker exit")
                self.finish(code)
        return ScriptProcessResult(bytes(stdout), bytes(stderr), self.exit_code)


def _check_cancelled(info):
    if info.cancellation_scope is not None and info.cancellation_scope.cancelled:
        raise CancelledError


_ERRORS = {
    "failed": "Sandbox command failed",
    "denied": "Sandbox command rejected. Do not retry this operation or use another tool to bypass the denial.",
    "unavailable": "Sandbox unavailable",
    "timeout": "Sandbox command timed out",
    "cancelled": "Sandbox command cancelled",
    "unknown": "Sandbox exit unconfirmed. Do not retry.",
}


def _result(call_id, status, code=None, output="", truncated=False):
    return dict(call_id=call_id, status=status, exit_code=code, stdout=output, stdout_truncated=truncated,
                stderr=_ERRORS.get(status, ""), stderr_truncated=False)


def _decode(call_id, command, result):
    code = result.exit_code
    if not command.succeeded(code):
        status = {124: "timeout", 125: "denied", 130: "cancelled", 126: "unavailable", 127: "unavailable",
                  137: "timeout", 142: "timeout"}.get(code, "failed")
        return _result(call_id, status, code)
    try:
        data = json.loads(result.stdout.decode("utf-8"))
    except (ValueError, RecursionError):
        return _result(call_id, "failed", code)
    if (result.stderr or type(data) is not dict or set(data) != {"version", "abi", "method", "stdout", "stdout_truncated"}
            or type(data["version"]) is not int or data["version"] != VERSION or data["method"] != command.method
            or type(data["abi"]) is not int or data["abi"] < 3
            or type(data["stdout_truncated"]) is not bool or not isinstance(data["stdout"], str)
            or len(data["stdout"].encode()) > OUTPUT_LIMIT
            or ((command.mutating or code == 1) and (data["stdout"] or data["stdout_truncated"]))):
        return _result(call_id, "failed", code)
    return _result(call_id, "success", code, data["stdout"], data["stdout_truncated"])


def _outcome(dispatch, result):
    request, call_id = dispatch.prepared.command, dispatch.call_id
    if not request.mutating:
        return _decode(call_id, request, result)
    code = result.exit_code
    if code == 4:
        response = _result(call_id, "failed", code)
        response.update(mutation="partial", stderr="The operation may have applied partially. Check the file.")
    elif code in (2, 3, 125) or not dispatch.channel.committed:
        response = _decode(call_id, request, result)
        response["mutation"] = "unchanged"
    elif code == 0 and (response := _decode(call_id, request, result))["status"] == "success":
        response["mutation"] = "committed"
    else:
        return {**_result(call_id, "unknown", code), "mutation": "unknown"}
    dispatch.confirm()
    return response


def _receipt(call_id, dispatch):
    if dispatch is None or dispatch.started is None:
        return CommandReceipt(call_id, "not_dispatched", None, None, None, None, None, None)
    phase = "unconfirmed" if dispatch.release is not None else "exited"
    alias = hashlib.sha256(repr(dispatch.generation).encode()).hexdigest()[:12]
    return CommandReceipt(call_id, phase, dispatch.level, dispatch.scope,
                          dispatch.prepared.command.method, alias,
                          int((time.monotonic() - dispatch.started) * 1000), dispatch.exit_code)


def execute_command(context: CommandContext, command: str, args: list[str], *, content=None, mode=None,
                    timeout_seconds=30, call_id=None, on_receipt=None):
    """Execute once. Never substitute a target, forward raw errors or automatically replay a write."""
    call_id = call_id or uuid4().hex
    dispatch = None
    try:
        request = prepare_command(command, args, content=content, mode=mode)
        _check_cancelled(context)
        limits = (timeout_seconds, context.config.timeout_seconds)
        if any(type(value) not in (float, int) or not math.isfinite(value) or value <= 0 for value in limits):
            raise PermissionError("Invalid timeout")
        deadline = time.monotonic() + min(30.0, *limits)
        state = context.config.task_state
        with borrow_command(context, request, pool=SandboxPoolManager.get_instance()) as prepared:
            dispatch = _Dispatch(state, context, prepared, deadline, call_id)
            signature = None
            if request.mode == "append":
                signature = (request.paths[0], hashlib.sha256(request.content.encode()).digest())
                if state.last_append == signature:
                    raise PermissionError("Identical append already dispatched")
            try:
                result = _outcome(dispatch, dispatch.run())
                if result.get("mutation") in ("committed", "partial") and (
                    signature or state.last_append and request.paths[-1] == state.last_append[0]
                ):
                    state.last_append = signature
            finally:
                if dispatch.release is not None:
                    if dispatch.prepared.command.content is not None:
                        dispatch.prepared = replace(prepared, command=replace(prepared.command, content=None))
                    if signature and dispatch.channel.committed:
                        state.last_append = signature
                    state.freeze()
    except Exception as exc:
        code = dispatch.exit_code if dispatch is not None else None
        if dispatch is not None and dispatch.release is not None:
            status = "unknown"
        elif isinstance(exc, CancelledError):
            status = "cancelled"
        elif isinstance(exc, TimeoutError):
            status = "timeout"
        elif isinstance(exc, PermissionError) or (dispatch is None and isinstance(exc, ValueError)):
            status = "denied"
        else:
            status = "failed" if code is not None else "unavailable"
        result = _result(call_id, status, code)
        if dispatch is not None and dispatch.channel is not None:
            result["mutation"] = "unknown" if status == "unknown" else "unchanged"
    receipt = _receipt(call_id, dispatch)
    logger.info("sandbox_command receipt=%r status=%s mutation=%s", receipt, result["status"], result.get("mutation"))
    if on_receipt is not None:
        try:
            on_receipt(receipt)
        except Exception:
            logger.warning("Sandbox receipt delivery failed")
    return result
