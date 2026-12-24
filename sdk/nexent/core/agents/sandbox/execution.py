# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""
Sandbox executor factory and lifecycle management.

This module provides:
- ``SandboxLevel``: isolation level (local / docker / kubernetes / wasm)
- ``SandboxScope``: container lifecycle scope (session / system)
- ``SandboxConfig``: configuration dataclass
- ``SandboxPoolManager``: singleton pool for system-scoped containers
- ``build_python_executor()``: factory function
- ``cleanup_executor()``: three-layer guaranteed cleanup

All environment variables are read by the backend service layer and passed
in via ``SandboxConfig`` — this module never calls ``os.getenv()`` directly.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import mimetypes
import re
import secrets
import shlex
import socket
import tarfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import CancelledError as FuturesCancelledError
from concurrent.futures import TimeoutError as FuturesTimeoutError
from contextlib import closing, contextmanager
from contextvars import Context, ContextVar, copy_context
from dataclasses import dataclass, field, replace
from enum import Enum, IntEnum
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any, Optional
from urllib.parse import urlsplit

from nexent.core.agent_names import validate_callable_names
from nexent.core.agents.resources.workspace import DockerWorkspaceMount, SandboxWorkspace, validate_container_root
from nexent.core.agents.sandbox.compatibility import (
    _AgentLoggerAdapter,
    _LogLevel,
    _make_code_output,
    _make_local_executor,
    _make_smolagents_logger,
)
from nexent.core.agents.sandbox.config import SandboxConfig, SandboxLevel, SandboxNetworkMode, SandboxScope, ShellPolicy
from nexent.core.agents.sandbox.tls import (
    TLS_BOOTSTRAP,
    TLS_CERTIFICATE,
    TLS_DIRECTORY,
    TLS_LABEL,
    TLS_VERSION,
    SandboxTLSClient,
    SandboxTLSMigrationRequired,
    SandboxTLSRecoveryError,
    load_container_tls,
    require_tls_container,
)
from nexent.core.agents.sandbox_callbacks import SandboxCallbackContextError, SandboxCallbackPublicError
from nexent.core.agents.sandbox_contracts import (
    DEFAULT_PNPM_STORE_PATH,
    SANDBOX_PROXY_PORT,
    SandboxBackendUnavailableError,
    SandboxGenerationChangedError,
    SandboxOwner,
    SandboxPreExecutionError,
    SystemSandboxProfile,
    sandbox_proxy_environment,
)
from nexent.core.concurrency import (
    ManagedTaskSpec,
    ManagedThreadSpec,
    RunCancellationScope,
    get_current_thread_manager,
    get_default_thread_manager,
)


logger = logging.getLogger("nexent.core.agents.sandbox")


def _get_sandbox_thread_manager():
    manager = get_current_thread_manager() or get_default_thread_manager()
    if manager is None:
        from nexent.core.concurrency.helpers import get_fallback_thread_manager

        manager = get_fallback_thread_manager()
    return manager


_TASK_EXEC_GRACE = 3.0
_TOOL_BRIDGE_VALUE_MARKER = "__nexent_tool_bridge_value__"


def _docker_frames(sock):
    from docker.utils.socket import demux_adaptor, frames_iter

    for stream_id, data in frames_iter(sock, tty=False):
        yield demux_adaptor(stream_id, data)


def _docker_send(sock, payload):
    # On Unix docker-py can expose the read-only HTTP response wrapper.
    # Send once on its duplex connection, retaining the wrapper for frame reads.
    if isinstance(sock, socket.SocketIO) and not sock.writable():
        sock = sock._sock
    if hasattr(sock, "sendall"):
        sock.sendall(payload)
    else:
        view = memoryview(payload)
        while view:
            written = sock.write(view)
            if not written:
                raise OSError("Incomplete sandbox input")
            view = view[written:]


class SandboxSkillScriptRunner:
    """Copy a validated skill into Docker and execute its script there.

    The runtime remains the control plane: it resolves tenant-scoped skills
    and validates that the requested path cannot escape the skill root.  The
    script process itself, its interpreter and dependencies live exclusively
    in the sandbox container.
    """

    def __init__(
        self,
        executor: Any,
        timeout_seconds: int = 300,
        workspace_path: Optional[str] = None,
        network_enabled: bool = False,
        workspace_mapping: Optional[SandboxWorkspace] = None,
        pin_staged_skills: bool = False,
        environment_lease: Any = None,
    ) -> None:
        self._executor = executor
        self._container = getattr(executor, "container", None)
        self._timeout_seconds = max(1, int(timeout_seconds))
        self._workspace_path = (workspace_path or "").rstrip("/")
        self._workspace_mapping = workspace_mapping
        if workspace_mapping is not None:
            self._workspace_path = str(workspace_mapping.container_root)
        self._network_enabled = bool(network_enabled)
        self._pin_staged_skills = pin_staged_skills
        self._environment_lease = environment_lease
        self.execution_pending = False
        self._task_workspace = getattr(environment_lease, "task_workspace", None)
        if self._task_workspace is not None and self._task_workspace != workspace_mapping:
            raise PermissionError("Skill task workspace changed")
        self._pnpm_store_path = ""
        self._pnpm_store_seeded = False
        self._stage_invocation = secrets.token_hex(12) if environment_lease is not None else ""
        self._root = self._skills_root(self._workspace_path) if self._workspace_path else ""
        self._staged_skills: dict[str, str] = {}
        self._staged_script_fingerprints: dict[tuple[str, str], tuple[int, int]] = {}
        self._stage_lock = threading.RLock()

    @property
    def execution_backend(self) -> str:
        """Identify the connection used by this runner, independent of deployment defaults."""
        return getattr(self._executor, "_nexent_backend", "unknown")

    @property
    def available(self) -> bool:
        """Return whether this runner has a real Docker execution target."""
        return self._container is not None and self.execution_backend == "docker"

    @staticmethod
    def _output_text(output: Any) -> str:
        if isinstance(output, bytes):
            return output.decode("utf-8", errors="replace")
        return str(output or "")

    def _run_container_command(self, command: list[str], **kwargs: Any) -> Any:
        result = self._execute_process(command, **kwargs)
        exit_code = getattr(result, "exit_code", None)
        if exit_code != 0:
            output = self._output_text(getattr(result, "output", b""))
            raise RuntimeError(
                f"Sandbox preparation command failed (exit={exit_code}): {output.strip()}"
            )
        return result

    def _execute_process(self, command: list[str], **kwargs: Any) -> Any:
        """Keep the existing Docker call contract at the process boundary."""
        config = getattr(self._executor, "_nexent_sandbox_config", None)
        if isinstance(config, SandboxConfig):
            _check_managed_docker_network(config, self._container)
        return self._container.exec_run(command, **kwargs)

    def _run_script_process(self, command: list[str], *, check_cancelled=None, **kwargs: Any) -> Any:
        guarded = self._task_workspace is not None
        if guarded:
            if self._environment_lease.cancellation_scope is None:
                raise PermissionError("Shared Skill requires a cancellation scope")
            command = [
                "/usr/local/bin/python3", "-I", "-S", "-B", "/usr/local/libexec/nexent/task_guard.py",
                str(self._task_workspace.container_root), str(self._timeout_seconds), *command,
            ]
        if self._environment_lease is None or self._container is None:
            if check_cancelled is not None:
                check_cancelled()
            if guarded:
                kwargs["stop_on_cancel"] = True
            return self._execute_process(command, **kwargs)
        from docker.models.containers import ExecResult

        lease = self._environment_lease
        finish = lease.retain_execution()
        api = self._container.client.api
        demux = kwargs.pop("demux", False)
        started = False
        exec_id = None
        try:
            if guarded:
                kwargs["stdin"] = True
            exec_id = api.exec_create(self._container.id, command, **kwargs)["Id"]
            lease.connection
            if check_cancelled is not None:
                check_cancelled()
            if guarded and lease.docker_references is not None:
                lease.docker_references.add(lease.generation, "exec", exec_id)
                release = finish

                def finish():
                    lease.docker_references.finish(exec_id)
                    release()

            started = True
            self.execution_pending = guarded
            if guarded:
                output = self._read_task_exec(api, exec_id, lease.cancellation_scope)
            else:
                output = api.exec_start(exec_id, demux=demux)
            status = api.exec_inspect(exec_id)
            exit_code = status.get("ExitCode")
            if (status.get("Running") is not False or type(exit_code) is not int
                    or guarded and (status.get("ID") != exec_id or status.get("ContainerID") != lease.generation[0]
                                    or not 0 <= exit_code <= 255)):
                raise RuntimeError("Sandbox script exit has not been confirmed")
            if guarded and lease.docker_references is not None:
                lease.assert_docker_generation()
        except BaseException:
            if not started:
                finish()
            elif guarded:
                def settle():
                    try:
                        self.cleanup()
                    finally:
                        finish()

                lease.defer_docker_execution(exec_id, settle)
            else:
                self._settle_interrupted_script(api, exec_id, finish)
            raise
        self.execution_pending = False
        finish()
        if guarded and lease.cancellation_scope.stop_event.is_set():
            raise FuturesCancelledError("Shared Skill cancelled")
        lease.connection
        return ExecResult(exit_code, output)

    def _read_task_exec(self, api, exec_id, scope):
        stream = api.exec_start(exec_id, socket=True, tty=False)
        token = None
        expired = threading.Event()

        def interrupt():
            expired.set()
            # close alone cannot wake a concurrent recv on a Unix socket.
            sock = getattr(stream, "_sock", stream)
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except (OSError, AttributeError):
                stream.close()

        deadline = threading.Timer(self._timeout_seconds + _TASK_EXEC_GRACE, interrupt)
        grace = threading.Timer(_TASK_EXEC_GRACE, interrupt)

        def cancel():
            grace.start()
            _docker_send(stream, b"0")

        stdout, stderr = bytearray(), bytearray()
        deadline.start()
        try:
            token = scope.register_closer(cancel)
            for out, err in _docker_frames(stream):
                if len(stdout) + len(stderr) + len(out or b"") + len(err or b"") > 16 * 1024 * 1024:
                    raise RuntimeError("Sandbox Skill output exceeds the bounded response")
                stdout.extend(out or b"")
                stderr.extend(err or b"")
            if expired.is_set():
                raise TimeoutError("Docker Skill transport deadline exceeded")
            return bytes(stdout), bytes(stderr)
        finally:
            deadline.cancel()
            grace.cancel()
            if token is not None:
                scope.unregister_closer(token)
            stream.close()

    def _settle_interrupted_script(self, api, exec_id, finish: Callable[[], None]) -> None:
        # The in-container timeout is independent from the host's output stream.
        deadline = time.monotonic() + self._timeout_seconds + 3
        while time.monotonic() < deadline:
            try:
                state = api.exec_inspect(exec_id)
            except Exception:
                # A failed query does not prove the command exited.
                state = {}
            if state.get("Running") is False and isinstance(state.get("ExitCode"), int):
                finish()
                return
            time.sleep(0.25)
        self._environment_lease.defer_docker_execution(exec_id, finish)
        logger.warning("Sandbox script execution state unconfirmed; pool will recheck the execution")

    def _skills_root(self, workspace_path: str) -> str:
        root = f"{workspace_path}/skills"
        return f"{root}/{self._stage_invocation}" if self._stage_invocation else root

    def _normalize_staged_shell(self, script: str) -> None:
        self._run_container_command(['sed', '-i', 's/\\r$//', script], user='0')

    def _resolve_skills_root(self, working_directory: Optional[str]) -> str:
        """Return the run-scoped skills directory and reject workspace drift."""
        workspace_path = (working_directory or self._workspace_path).rstrip("/")
        if not workspace_path:
            raise RuntimeError("Skill scripts require a run-scoped workspace")
        skills_root = self._skills_root(workspace_path)
        if self._root and skills_root != self._root:
            raise RuntimeError("Skill script workspace does not match the sandbox runner workspace")
        self._root = skills_root
        return skills_root

    def _resolve_workspace_script(
        self,
        script_path: str,
        working_directory: Optional[str],
    ) -> tuple[str, str]:
        """Resolve one run-workspace script without following an escaping link."""
        workspace_path = (working_directory or self._workspace_path).rstrip("/")
        if not workspace_path:
            raise RuntimeError("Workspace scripts require a run-scoped workspace")
        if self._workspace_path and workspace_path != self._workspace_path:
            raise RuntimeError("Workspace script path does not match the sandbox runner workspace")

        normalized = (script_path or "").strip().strip("\"'").replace("\\", "/")
        while normalized.startswith("./"):
            normalized = normalized[2:]
        path_parts = normalized.split("/")
        if not normalized or normalized.startswith("/") or ".." in path_parts:
            raise ValueError("Workspace script path must be a safe relative path")
        suffix = Path(normalized).suffix.lower()
        if suffix not in {".py", ".js", ".mjs"}:
            raise ValueError("Workspace scripts must use a .py, .js, or .mjs extension")

        candidate = f"{workspace_path}/{normalized}"
        resolved_result = self._execute_process(
            ["realpath", "-e", "--", candidate],
            user="sandbox",
        )
        if getattr(resolved_result, "exit_code", None) != 0:
            raise FileNotFoundError(f"Workspace script not found: {normalized}")
        resolved = self._output_text(getattr(resolved_result, "output", b"")).strip()
        if resolved == workspace_path or not resolved.startswith(f"{workspace_path}/"):
            raise PermissionError("Workspace script resolves outside the current run workspace")
        file_result = self._execute_process(
            ["test", "-f", resolved],
            user="sandbox",
        )
        if getattr(file_result, "exit_code", None) != 0:
            raise ValueError("Workspace script must resolve to a regular file")
        return resolved, normalized

    def _validate_workspace_python(self, script_path: str) -> None:
        """Apply the existing Python shell-call guard to a workspace script."""
        result = self._execute_process(
            ["cat", "--", script_path],
            user="sandbox",
        )
        if getattr(result, "exit_code", None) != 0:
            raise RuntimeError("Failed to read workspace Python script for validation")
        source = self._output_text(getattr(result, "output", b""))
        if len(source.encode("utf-8")) > 1024 * 1024:
            raise ValueError("Workspace Python scripts cannot exceed 1 MiB")
        violations = _scan_shell_calls(
            source,
            allow_package_installs=self._network_enabled,
        )
        if violations:
            raise PermissionError(
                "Workspace Python script contains blocked shell calls: "
                + ", ".join(violations)
            )

    def _ensure_output_directory(self, output_dir: str) -> None:
        """Create the run output directory and keep it writable by the sandbox user."""
        self._run_container_command(["mkdir", "-p", "--", output_dir], user="0")
        self._run_container_command(
            ["chown", "sandbox:sandbox", "--", output_dir],
            user="0",
        )

    def _stage_skill(
        self,
        manager: Any,
        skill_name: str,
        script_path: str,
        tenant_id: Optional[str],
        skills_root: str,
    ) -> tuple[str, str]:
        """Copy one validated skill into the run workspace once and make it read-only."""
        local_skill_dir, local_script, normalized_script = manager.resolve_skill_script(
            skill_name,
            script_path,
            tenant_id=tenant_id,
        )
        local_skill_root = str(Path(local_skill_dir).resolve())
        relative_script = Path(local_script).resolve().relative_to(Path(local_skill_root))
        script_key = (local_skill_root, relative_script.as_posix())
        script_stat = Path(local_script).stat()
        script_fingerprint = (script_stat.st_mtime_ns, script_stat.st_size)

        with self._stage_lock:
            staged_dir = self._staged_skills.get(local_skill_root)
            staged_fingerprint = self._staged_script_fingerprints.get(script_key)
            if staged_dir and self._pin_staged_skills and staged_fingerprint is not None:
                return f"{staged_dir}/{relative_script.as_posix()}", normalized_script
            if staged_dir and not self._pin_staged_skills and staged_fingerprint != script_fingerprint:
                self._run_container_command(["rm", "-rf", "--", staged_dir], user="0")
                self._staged_skills.pop(local_skill_root, None)
                self._staged_script_fingerprints = {
                    key: value
                    for key, value in self._staged_script_fingerprints.items()
                    if key[0] != local_skill_root
                }

            sandbox_skill_dir = self._stage_skill_directory(local_skill_dir, skill_name, skills_root)
            sandbox_script = f"{sandbox_skill_dir}/{relative_script.as_posix()}"
            if normalized_script.endswith(".sh") and staged_fingerprint != script_fingerprint:
                # Normalize the copy before exposing the script to concurrent callers.
                self._normalize_staged_shell(sandbox_script)
            self._staged_script_fingerprints[script_key] = script_fingerprint
            return sandbox_script, normalized_script

    def _stage_skill_directory(
        self,
        local_skill_dir: str,
        skill_name: str,
        skills_root: str,
    ) -> str:
        """Copy one resolved tenant skill directory into the run workspace."""
        local_skill_root = str(Path(local_skill_dir).resolve())

        with self._stage_lock:
            sandbox_skill_dir = self._staged_skills.get(local_skill_root)
            if sandbox_skill_dir is None:
                safe_skill_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", skill_name).strip("._") or "skill"
                skill_digest = hashlib.sha256(local_skill_root.encode("utf-8")).hexdigest()[:16]
                skill_key = f"{safe_skill_name}-{skill_digest}"
                sandbox_skill_dir = f"{skills_root}/{skill_key}"

                self._run_container_command(["mkdir", "-p", skills_root], user="0")
                archive = io.BytesIO()
                with tarfile.open(fileobj=archive, mode="w") as tar:
                    tar.add(local_skill_dir, arcname=skill_key, recursive=True)
                if not self._container.put_archive(skills_root, archive.getvalue()):
                    raise RuntimeError("Failed to copy the skill directory into the sandbox workspace")
                self._run_container_command(
                    ["chmod", "-R", "a+rX", sandbox_skill_dir],
                    user="0",
                )
                self._run_container_command(
                    ["chmod", "-R", "a-w", sandbox_skill_dir],
                    user="0",
                )
                self._staged_skills[local_skill_root] = sandbox_skill_dir

        return sandbox_skill_dir

    def __call__(
        self,
        *,
        manager: Any,
        skill_name: str,
        script_path: str,
        params: Optional[str],
        tenant_id: Optional[str],
        working_directory: Optional[str],
        source: str = "skill",
        check_cancelled: Optional[Callable[[], None]] = None,
    ) -> str:
        if not self.available:
            raise RuntimeError(
                "Skill scripts require isolation, but the configured sandbox executor is unavailable"
            )

        normalized_source = (source or "skill").strip().lower()
        if self._workspace_mapping is not None and working_directory:
            working_directory = str(self._workspace_mapping.to_container(working_directory))
        skill_python_path = ""
        if normalized_source == "skill":
            skills_root = self._resolve_skills_root(working_directory)
            sandbox_script, normalized_script = self._stage_skill(
                manager,
                skill_name,
                script_path,
                tenant_id,
                skills_root,
            )
            skill_python_path = sandbox_script[: -(len(normalized_script) + 1)]
            interpreter_args = [
                "python" if normalized_script.endswith(".py") else "bash",
                sandbox_script,
            ]
        elif normalized_source == "workspace":
            sandbox_script, normalized_script = self._resolve_workspace_script(
                script_path,
                working_directory,
            )
            if normalized_script.endswith(".py"):
                self._validate_workspace_python(sandbox_script)
                skills_root = self._resolve_skills_root(working_directory)
                local_skill_dir = manager.resolve_skill_dir(
                    skill_name,
                    tenant_id=tenant_id,
                )
                if not Path(local_skill_dir).is_dir():
                    raise FileNotFoundError(f"Skill not found: {skill_name}")
                skill_python_path = self._stage_skill_directory(
                    local_skill_dir,
                    skill_name,
                    skills_root,
                )
                interpreter_args = ["python", sandbox_script]
            else:
                workspace_path = (working_directory or self._workspace_path).rstrip("/")
                interpreter_args = [
                    "node",
                    "--experimental-permission",
                    "--allow-addons",
                    f"--allow-fs-read={workspace_path}",
                    "--allow-fs-read=/opt/nexent/node_modules",
                    "--allow-fs-read=/usr/local/lib/node_modules",
                    f"--allow-fs-write={workspace_path}",
                    sandbox_script,
                ]
        else:
            raise ValueError("source must be either 'skill' or 'workspace'")

        command = [*interpreter_args, *shlex.split(params or "")]
        if self._task_workspace is None:
            command = ["timeout", "--signal=KILL", str(self._timeout_seconds), *command]
        if working_directory:
            workspace_dir = working_directory.rstrip("/")
            output_dir = f"{workspace_dir}/outputs"
        elif self._workspace_path:
            workspace_dir = self._workspace_path
            output_dir = f"{workspace_dir}/outputs"
        else:
            workspace_dir = "/home/sandbox/workdir"
            output_dir = "/home/sandbox/workdir/output"
        self._ensure_output_directory(output_dir)
        if self._task_workspace is not None:
            # The image seed is already read-only under /opt/nexent. Never grant the shared mount.
            store = f"{workspace_dir}/tmp/pnpm-store" if self._network_enabled else SANDBOX_PNPM_STORE_SOURCE
        else:
            store = self._resolve_network_pnpm_store(workspace_dir) if self._network_enabled else SANDBOX_PNPM_STORE_PATH
        execution_environment = {
            "NEXENT_WORKSPACE": workspace_dir,
            "NEXENT_OUTPUT_DIR": output_dir,
            "NODE_PATH": "/opt/nexent/node_modules:/usr/local/lib/node_modules",
            "PNPM_CONFIG_OFFLINE": "false" if self._network_enabled else "true",
            "npm_config_offline": "false" if self._network_enabled else "true",
            "COREPACK_ENABLE_NETWORK": "1" if self._network_enabled else "0",
            "PNPM_CONFIG_STORE_DIR": store,
            "npm_config_store_dir": store,
            "PIP_USER": "1",
            "PYTHONPATH": ":".join(
                path
                for path in (
                    skill_python_path,
                    "/home/sandbox/.local/lib/python3.11/site-packages",
                )
                if path
            ),
        }
        if self._task_workspace is not None:
            execution_environment["NEXENT_TASK_NETWORK"] = "online" if self._network_enabled else "offline"
        elif self._network_enabled and interpreter_args[0] == "bash":
            with self._stage_lock:
                self._ensure_network_pnpm_store(workspace_dir)
        result = self._run_script_process(
            command,
            check_cancelled=check_cancelled,
            user="sandbox",
            workdir=output_dir,
            environment=execution_environment,
            demux=True,
        )
        if check_cancelled is not None:
            check_cancelled()
        exit_code = getattr(result, "exit_code", None)
        raw_output = getattr(result, "output", b"")
        if isinstance(raw_output, tuple):
            stdout, stderr = raw_output
        else:
            stdout, stderr = raw_output, b""
        output = self._output_text(stdout)
        error_output = self._output_text(stderr)
        if exit_code == 124 or exit_code == 137:
            raise TimeoutError(f"Script execution timed out: {normalized_script}")
        if exit_code != 0:
            failure_message = error_output or output
            logger.error(
                "Sandbox skill script failed skill=%s script=%s exit=%s output=%s",
                skill_name,
                normalized_script,
                exit_code,
                failure_message,
            )
            return json.dumps({
                "error": failure_message,
                "output": output if error_output else "",
            })
        logger.info(
            "Sandbox skill script completed source=%s skill=%s script=%s interpreter=%s exit=%s actual_backend=%s",
            normalized_source,
            skill_name,
            normalized_script,
            interpreter_args[0],
            exit_code,
            self.execution_backend,
        )
        return output

    def _resolve_network_pnpm_store(self, workspace_dir: str) -> str:
        """Return a writable, container-private pnpm store for one agent run."""
        store_identity = f"{workspace_dir}:{self._stage_invocation}" if self._stage_invocation else workspace_dir
        store_key = hashlib.sha256(store_identity.encode("utf-8")).hexdigest()[:24]
        expected_path = f"/tmp/nexent-pnpm-stores/{store_key}"
        if self._pnpm_store_path and self._pnpm_store_path != expected_path:
            raise RuntimeError("pnpm store path does not match the sandbox runner workspace")
        self._pnpm_store_path = expected_path
        return expected_path

    def _ensure_network_pnpm_store(self, workspace_dir: str) -> None:
        """Seed a run-private writable pnpm store from the full image cache."""
        store_path = self._resolve_network_pnpm_store(workspace_dir)
        if self._pnpm_store_seeded:
            return
        self._run_container_command(
            ["mkdir", "-p", "/tmp/nexent-pnpm-stores"],
            user="0",
        )
        source_check = self._container.exec_run(
            ["test", "-d", f"{SANDBOX_PNPM_STORE_SOURCE}/v3"],
            user="0",
        )
        if getattr(source_check, "exit_code", None) == 0:
            self._run_container_command(
                [
                    "cp",
                    "-a",
                    "--reflink=auto",
                    f"{SANDBOX_PNPM_STORE_SOURCE}/.",
                    store_path,
                ],
                user="0",
            )
        else:
            self._run_container_command(["mkdir", "-p", store_path], user="0")
        self._run_container_command(
            ["chown", "-R", "sandbox:sandbox", store_path],
            user="0",
        )
        self._pnpm_store_seeded = True

    def cleanup(self) -> None:
        """Remove this run's private skill copy from a shared container."""
        if not self.available:
            return
        if not self._root:
            return
        try:
            # Docker archive extraction may preserve root ownership on nested
            # skill directories. Cleanup is a control-plane operation against
            # an exact runner-generated path, so use root and verify the result
            # instead of silently leaving data in a system-scoped container.
            result = self._container.exec_run(
                ["rm", "-rf", "--", self._root],
                user="0",
            )
            exit_code = getattr(result, "exit_code", None)
            if exit_code != 0:
                output = self._output_text(getattr(result, "output", b""))
                logger.warning(
                    "Failed to remove sandbox skill directory %s (exit=%s): %s",
                    self._root,
                    exit_code,
                    output.strip(),
                )
        except Exception as exc:
            logger.warning("Failed to remove sandbox skill directory %s: %s", self._root, exc)
        if self._pnpm_store_path:
            try:
                result = self._container.exec_run(
                    ["rm", "-rf", "--", self._pnpm_store_path],
                    user="0",
                )
                if getattr(result, "exit_code", None) != 0:
                    logger.warning(
                        "Failed to remove sandbox pnpm store %s (exit=%s)",
                        self._pnpm_store_path,
                        getattr(result, "exit_code", None),
                    )
            except Exception as exc:
                logger.warning(
                    "Failed to remove sandbox pnpm store %s: %s",
                    self._pnpm_store_path,
                    exc,
                )


def _serialize_tool_bridge_value(value: Any) -> Any:
    """Convert host-tool results into a lossless JSON-compatible value."""
    try:
        from nexent.core.agents.sandbox.compatibility import AgentAudio, AgentImage
    except ImportError:  # pragma: no cover - smolagents is a runtime dependency
        AgentAudio = AgentImage = ()

    if AgentImage and isinstance(value, AgentImage):
        value = value.to_raw()

    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - Pillow is a smolagents dependency
        Image = None

    if Image is not None and isinstance(value, Image.Image):
        buffer = io.BytesIO()
        value.save(buffer, format="PNG")
        return {
            _TOOL_BRIDGE_VALUE_MARKER: 1,
            "kind": "image",
            "mime_type": "image/png",
            "encoding": "base64",
            "data": base64.b64encode(buffer.getvalue()).decode("ascii"),
        }

    # AgentAudio inherits from str, so it must be handled before primitive strings.
    if AgentAudio and isinstance(value, AgentAudio):
        audio_location = str(value.to_string())
        audio_path = Path(audio_location)
        if audio_path.is_file():
            mime_type = mimetypes.guess_type(audio_path.name)[0] or "audio/wav"
            return {
                _TOOL_BRIDGE_VALUE_MARKER: 1,
                "kind": "audio",
                "mime_type": mime_type,
                "encoding": "base64",
                "data": base64.b64encode(audio_path.read_bytes()).decode("ascii"),
            }
        return audio_location

    if isinstance(value, (bytes, bytearray, memoryview)):
        return {
            _TOOL_BRIDGE_VALUE_MARKER: 1,
            "kind": "binary",
            "mime_type": "application/octet-stream",
            "encoding": "base64",
            "data": base64.b64encode(bytes(value)).decode("ascii"),
        }
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {key: _serialize_tool_bridge_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_serialize_tool_bridge_value(item) for item in value]

    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return _serialize_tool_bridge_value(model_dump(mode="json"))

    raise TypeError(
        f"Host tool returned unsupported result type: {type(value).__module__}.{type(value).__name__}"
    )


def _deserialize_tool_bridge_value(value: Any, tools: dict[str, Any]) -> Any:
    """Restore bridge-owned references in arguments received from a sandbox."""
    if (
        isinstance(value, dict)
        and value.get(_TOOL_BRIDGE_VALUE_MARKER) == 1
        and value.get("kind") == "tool_reference"
    ):
        tool_name = value.get("name")
        if not isinstance(tool_name, str) or tool_name not in tools:
            raise ValueError(f"Unknown local tool reference: {tool_name}")
        return tools[tool_name]
    if isinstance(value, dict):
        return {
            key: _deserialize_tool_bridge_value(item, tools)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_deserialize_tool_bridge_value(item, tools) for item in value]
    return value


# ----------------------------------------------------------------------
# smolagents logger compatibility adapter
# ----------------------------------------------------------------------


# ----------------------------------------------------------------------
# Enums
# ----------------------------------------------------------------------


# ----------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------


# ----------------------------------------------------------------------
# Shell-call interceptor (§6.B)
# ----------------------------------------------------------------------

_FORBIDDEN_SHELL_CALLS = {
    "subprocess": {
        "run", "call", "check_call", "check_output",
        "Popen", "getoutput", "getstatusoutput",
    },
    "os": {
        "system", "popen", "execv", "execve", "execvp",
        "spawnl", "spawnv", "spawnlp", "spawnvp",
    },
}


def _is_allowed_pip_install_call(node: ast.Call) -> bool:
    """Return whether a subprocess call is a shell-free pip install argv."""
    if not node.args or not isinstance(node.args[0], (ast.List, ast.Tuple)):
        return False
    for keyword in node.keywords:
        if keyword.arg in {"cwd", "env", "executable", "preexec_fn"}:
            return False
        if keyword.arg == "shell" and not (
            isinstance(keyword.value, ast.Constant) and keyword.value.value is False
        ):
            return False

    argv_nodes = list(node.args[0].elts)
    if not argv_nodes:
        return False
    argv: list[str] = []
    for index, value in enumerate(argv_nodes):
        if (
            index == 0
            and isinstance(value, ast.Attribute)
            and isinstance(value.value, ast.Name)
            and value.value.id == "sys"
            and value.attr == "executable"
        ):
            argv.append("<python>")
        elif isinstance(value, ast.Constant) and isinstance(value.value, str):
            argv.append(value.value)
        else:
            return False

    normalized = [value.lower() for value in argv]
    if normalized[0] == "<python>":
        return len(normalized) >= 5 and normalized[1:4] == ["-m", "pip", "install"]
    executable = normalized[0].replace("\\", "/").rsplit("/", 1)[-1]
    if executable in {"pip", "pip3"}:
        return len(normalized) >= 3 and normalized[1] == "install"
    if executable.startswith("python"):
        return len(normalized) >= 5 and normalized[1:4] == ["-m", "pip", "install"]
    return False


def _scan_shell_calls(
    code: str,
    *,
    allow_package_installs: bool = False,
) -> list[str]:
    """AST static scan for forbidden subprocess / os shell invocations."""
    stripped_lines = [line.strip() for line in code.splitlines() if line.strip()]
    magic_violations = []
    for line in stripped_lines:
        if line.startswith("!"):
            magic_violations.append("IPython shell escape (!...)")
        elif re.match(r"^%(?:system|sx|sc)\b", line, flags=re.IGNORECASE):
            magic_violations.append("IPython shell magic")
        elif re.match(r"^%%(?:bash|sh|script)\b", line, flags=re.IGNORECASE):
            magic_violations.append("IPython shell cell magic")

    try:
        tree = ast.parse(code)
    except SyntaxError:
        # IPython magics such as `%pip install` are not valid Python AST. They
        # remain available for dependency installation, while explicit shell
        # escapes are rejected above.
        return magic_violations

    violations = list(magic_violations)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Attribute):
            attr = func.attr
            if isinstance(func.value, ast.Name):
                module = func.value.id
                if module in _FORBIDDEN_SHELL_CALLS and attr in _FORBIDDEN_SHELL_CALLS[module]:
                    if (
                        allow_package_installs
                        and module == "subprocess"
                        and attr in {"run", "check_call", "check_output"}
                        and _is_allowed_pip_install_call(node)
                    ):
                        continue
                    violations.append(f"{module}.{attr}(...)")
            if (
                isinstance(func.value, ast.Call)
                and isinstance(func.value.func, ast.Name)
                and func.value.func.id == "get_ipython"
                and attr in {"system", "getoutput"}
            ):
                violations.append(f"get_ipython().{attr}(...)")
    return violations


def _install_shell_guard(
    executor: Any,
    policy: ShellPolicy,
    logger_: logging.Logger,
    *,
    allow_package_installs: bool = False,
) -> Any:
    """
    Install an AST-based guard that intercepts subprocess / os shell calls
    before they reach the sandbox container.

    This runs in the host process, scanning the code string BEFORE it is
    sent over the wire to the container. Combined with a non-root UID and the
    configured container network policy, defence-in-depth is achieved.
    """
    if getattr(executor, "_nexent_shell_guard_installed", False):
        return executor
    if policy == ShellPolicy.BOXED:
        return executor  # BOXED means no interception

    original_call = executor.__call__

    def wrapped_call(code: str) -> Any:
        violations = _scan_shell_calls(
            code,
            allow_package_installs=allow_package_installs,
        )
        if violations:
            logger_.warning(
                "Sandbox shell guard blocked %d call(s): %s",
                len(violations),
                violations,
            )
            message = (
                "SecurityError: this shell command is not permitted by the sandbox policy.\n"
                "Detected: " + ", ".join(violations) + "\n"
                "Suggestion: when network access is enabled, install Python packages with a "
                "shell-free `subprocess` pip-install argv or `%pip install`; otherwise use an "
                "approved Nexent tool or pure Python.\n"
                "To enable shell access, configure sandbox_policy.shell_policy='restricted' "
                "and supply an explicit command allowlist."
            )
            return _make_code_output(message)
        return original_call(code)

    executor.__call__ = wrapped_call
    executor._nexent_shell_guard_installed = True
    return executor


_ONLINE_USER_SITE_BOOTSTRAP = (
    "import importlib as _nexent_importlib, site as _nexent_site, sys as _nexent_sys\n"
    "_nexent_user_site = _nexent_site.getusersitepackages()\n"
    "(_nexent_sys.path.insert(0, _nexent_user_site) "
    "if _nexent_user_site not in _nexent_sys.path else None)\n"
    "_nexent_sys.path_importer_cache.pop(_nexent_user_site, None)\n"
    "_nexent_importlib.invalidate_caches()\n"
)


def _install_online_user_site(executor: Any) -> Any:
    """Keep runtime-installed user packages importable in the active kernel."""
    if getattr(executor, "_nexent_online_user_site_installed", False):
        return executor

    original_call = executor.__call__

    def wrapped_call(code: str) -> Any:
        return original_call(_ONLINE_USER_SITE_BOOTSTRAP + code)

    executor.__call__ = wrapped_call
    executor._nexent_online_user_site_installed = True
    return executor


# ----------------------------------------------------------------------
# Host tool bridge for remote code executors
# ----------------------------------------------------------------------


def _is_host_tool(tool: Any) -> bool:
    """Return whether a tool must execute in the Nexent host process."""
    return bool(getattr(tool, "_nexent_execute_on_host", False))


class _ToolBridge:
    """Token-authenticated HTTP bridge from a sandbox to live host tools."""

    def __init__(
        self,
        logger_: logging.Logger,
        request_timeout_seconds: Optional[float] = None,
        *, registry: Any = None, endpoint: Optional[str] = None,
    ) -> None:
        self._logger = logger_
        if isinstance(request_timeout_seconds, bool):
            raise ValueError("Host tool timeout must be a positive number or None")
        if request_timeout_seconds is not None:
            request_timeout_seconds = float(request_timeout_seconds)
            if request_timeout_seconds <= 0:
                raise ValueError("Host tool timeout must be a positive number or None")
        self._request_timeout_seconds = request_timeout_seconds
        self._token = secrets.token_urlsafe(32)
        self._tools: dict[str, Any] = {}
        self._execution_contexts: dict[str, tuple[Context, dict[str, Any]]] = {}
        self._context_lock = threading.Lock()
        self._closed = False
        self._registry = registry
        self._endpoint = endpoint
        if registry is not None:
            if not endpoint:
                raise ValueError('Fixed sandbox callback endpoint is required')
            registry.register(self)
            return
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                if self.path != "/invoke" or not hmac.compare_digest(
                    self.headers.get("Authorization", ""),
                    f"Bearer {bridge._token}",
                ):
                    self.send_error(403)
                    return
                try:
                    content_length = int(self.headers.get("Content-Length", "0"))
                    if content_length <= 0 or content_length > 1024 * 1024:
                        raise ValueError("Invalid request size")
                    payload = json.loads(self.rfile.read(content_length))
                    result = bridge._invoke_tool(payload)
                    serialized_result = _serialize_tool_bridge_value(result)
                    body = json.dumps({"result": serialized_result}, ensure_ascii=False).encode("utf-8")
                    self.send_response(200)
                except SandboxCallbackPublicError as exc:
                    body = json.dumps({"error": exc.public_message}, ensure_ascii=False).encode("utf-8")
                    self.send_response(exc.status_code)
                except Exception as exc:
                    bridge._logger.exception("Local tool bridge invocation failed")
                    body = json.dumps({"error": str(exc)}, ensure_ascii=False).encode("utf-8")
                    self.send_response(500)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:
                bridge._logger.debug("Tool bridge: " + format, *args)

        self._server = ThreadingHTTPServer(("0.0.0.0", 0), Handler)
        self.port = self._server.server_port
        execution = None
        try:
            self._thread_manager = _get_sandbox_thread_manager()
            execution = self._thread_manager.register_service(
                ManagedThreadSpec(
                    task_name="sandbox-tool-bridge",
                    owner="runtime",
                    lane="sandbox",
                    close_hook=self._close_server,
                ),
                lambda cancel_event: self._server.serve_forever(),
            )
            self._thread_manager.start_service(execution.execution_id)
        except Exception:
            if execution is not None:
                self._thread_manager.cancel(
                    execution.execution_id,
                    reason="sandbox tool bridge startup failed",
                    wait_timeout=0,
                )
            self._server.server_close()
            raise
        self._execution = execution
        self._thread = self._execution.thread_ref()

    def register(self, tools: dict[str, Any]) -> None:
        validate_callable_names(tools)
        self._tools = dict(tools)

    @contextmanager
    def execution_context(self):
        """Retain the current Python execution context only while it is active."""
        from nexent.core.agents.sandbox.run_state import callback_owner, python_owner

        execution_id = secrets.token_hex(16)
        owner = object()
        context = copy_context()
        context.run(callback_owner.set, owner)
        with self._context_lock:
            if self._closed:
                raise ValueError("Tool bridge execution context is closed")
            self._execution_contexts[execution_id] = (context, dict(self._tools))
        token = python_owner.set(owner)
        try:
            yield execution_id
        finally:
            python_owner.reset(token)
            with self._context_lock:
                self._execution_contexts.pop(execution_id, None)

    def _invoke_tool(self, payload: dict[str, Any]) -> Any:
        """Restore host-owned context rather than accepting sandbox trace metadata."""
        execution_id = payload.get("execution_id")
        with self._context_lock:
            entry = self._execution_contexts.get(execution_id) if isinstance(execution_id, str) else None
            if entry is None:
                raise SandboxCallbackContextError("Unknown or expired tool bridge execution context")
            context, tools = entry
            # A Context cannot be entered concurrently. Each callback gets its
            # own copy, including the submitting run's ThreadManager binding.
            context = context.copy()

        def invoke():
            tool_name = payload.get("tool")
            tool = tools.get(tool_name)
            if tool is None:
                raise SandboxCallbackContextError(f"Unknown local tool: {tool_name}")
            args = _deserialize_tool_bridge_value(payload.get("args", []), tools)
            kwargs = _deserialize_tool_bridge_value(payload.get("kwargs", {}), tools)
            return tool(*args, **kwargs)

        return context.run(invoke)

    def execution_proxy_code(self, execution_id: str) -> str:
        """Bind fresh proxy closures so saved callables retain their original ID."""
        with self._context_lock:
            entry = self._execution_contexts.get(execution_id)
            if entry is None:
                raise ValueError("Unknown or expired tool bridge execution context")
            tools = entry[1]
        return "\n".join(
            f"{name} = _nexent_make_host_tool({name!r}, {execution_id!r})" for name in tools
        )

    def _bridge_host(self) -> str:
        """Return the runtime address reachable from the sandbox container."""
        return "nexent-runtime" if _is_containerized_runtime() else "host.docker.internal"

    def proxy_code(self, tools: dict[str, Any], bridge_host: Optional[str] = None) -> str:
        validate_callable_names(tools)
        definitions = []
        for name in tools:
            definitions.append(
                f"{name} = _nexent_make_host_tool({name!r}, None)"
            )
        host = bridge_host or self._bridge_host()
        return (
            "import base64 as _nexent_base64\n"
            "import io as _nexent_io\n"
            "import json as _nexent_json\n"
            "import urllib.request as _nexent_urllib\n"
            "import urllib.error as _nexent_urllib_error\n"
            "class _NexentBridgedMedia:\n"
            "    def __init__(self, data, mime_type):\n"
            "        self.data = data\n"
            "        self.mime_type = mime_type\n"
            "    def save(self, destination, *args, **kwargs):\n"
            "        if hasattr(destination, 'write'):\n"
            "            destination.write(self.data)\n"
            "        else:\n"
            "            with open(destination, 'wb') as output_file:\n"
            "                output_file.write(self.data)\n"
            "    def to_bytes(self):\n"
            "        return self.data\n"
            "def _nexent_decode_tool_bridge_value(value):\n"
            f"    if isinstance(value, dict) and value.get({_TOOL_BRIDGE_VALUE_MARKER!r}) == 1:\n"
            "        raw = _nexent_base64.b64decode(value['data'])\n"
            "        kind = value.get('kind')\n"
            "        if kind == 'image':\n"
            "            try:\n"
            "                from PIL import Image as _nexent_pil_image\n"
            "                image = _nexent_pil_image.open(_nexent_io.BytesIO(raw))\n"
            "                image.load()\n"
            "                return image\n"
            "            except ImportError:\n"
            "                return _NexentBridgedMedia(raw, value.get('mime_type'))\n"
            "        if kind == 'binary':\n"
            "            return raw\n"
            "        return _NexentBridgedMedia(raw, value.get('mime_type'))\n"
            "    if isinstance(value, dict):\n"
            "        return {key: _nexent_decode_tool_bridge_value(item) for key, item in value.items()}\n"
            "    if isinstance(value, list):\n"
            "        return [_nexent_decode_tool_bridge_value(item) for item in value]\n"
            "    return value\n"
            "def _nexent_encode_tool_bridge_value(value):\n"
            "    tool_name = getattr(value, '_nexent_tool_bridge_name', None)\n"
            "    if isinstance(tool_name, str):\n"
            f"        return {{{_TOOL_BRIDGE_VALUE_MARKER!r}: 1, 'kind': 'tool_reference', 'name': tool_name}}\n"
            "    raise TypeError(\n"
            "        'Object of type ' + type(value).__name__ + ' is not JSON serializable'\n"
            "    )\n"
            f"_NEXENT_TOOL_BRIDGE_URL = {self._endpoint or f'http://{host}:{self.port}/invoke'!r}\n"
            f"_NEXENT_TOOL_BRIDGE_TOKEN = {self._token!r}\n"
            f"_NEXENT_TOOL_BRIDGE_TIMEOUT = {self._request_timeout_seconds!r}\n"
            "def _nexent_make_host_tool(name, execution_id):\n"
            "    def call(*args, **kwargs):\n"
            "        return _nexent_call_host_tool(name, args, kwargs, execution_id)\n"
            "    call.__name__ = name\n"
            "    call._nexent_tool_bridge_name = name\n"
            "    return call\n"
            "def _nexent_call_host_tool(name, args, kwargs, execution_id):\n"
            "    payload = _nexent_json.dumps(\n"
            "        {'tool': name, 'args': args, 'kwargs': kwargs, 'execution_id': execution_id},\n"
            "        default=_nexent_encode_tool_bridge_value,\n"
            "    ).encode('utf-8')\n"
            "    request = _nexent_urllib.Request(_NEXENT_TOOL_BRIDGE_URL, data=payload, headers={\n"
            "        'Authorization': 'Bearer ' + _NEXENT_TOOL_BRIDGE_TOKEN,\n"
            "        'Content-Type': 'application/json',\n"
            "    })\n"
            "    try:\n"
            "        with _nexent_urllib.urlopen(request, timeout=_NEXENT_TOOL_BRIDGE_TIMEOUT) as response:\n"
            "            result = _nexent_json.loads(response.read().decode('utf-8'))\n"
            "    except _nexent_urllib_error.HTTPError as exc:\n"
            "        try:\n"
            "            error_result = _nexent_json.loads(exc.read().decode('utf-8'))\n"
            "            error_message = error_result.get('error') or str(exc)\n"
            "        except Exception:\n"
            "            error_message = str(exc)\n"
            "        raise RuntimeError('Local tool bridge request failed: ' + error_message) from exc\n"
            "    except Exception as exc:\n"
            "        raise RuntimeError('Local tool bridge request failed: ' + str(exc)) from exc\n"
            "    if 'error' in result:\n"
            "        raise RuntimeError(result['error'])\n"
            "    return _nexent_decode_tool_bridge_value(result.get('result'))\n\n"
            + "\n\n".join(definitions)
        )

    def close(self) -> None:
        if self._registry is not None:
            with self._context_lock:
                self._closed = True
                self._execution_contexts.clear()
            self._registry.unregister(self)
            return
        self._thread_manager.cancel(
            self._execution.execution_id,
            reason="sandbox tool bridge closing",
            wait_timeout=5,
        )

    def _close_server(self) -> None:
        with self._context_lock:
            self._closed = True
            self._execution_contexts.clear()
        self._server.shutdown()
        self._server.server_close()


_task_launch = ContextVar("task_kernel_launch", default=None)
_TASK_KERNEL_NAME = "nexent-task"


def _kernel_policy(workspace, network_enabled, bridge, endpoint=None, *, restricted=False):
    port = None
    if bridge is not None or endpoint:
        endpoint = endpoint or getattr(bridge, "_endpoint", None)
        port = urlsplit(endpoint).port if endpoint else bridge.port
        if type(port) is not int:
            raise PermissionError("Invalid sandbox callback port")
    policy = dict(root=str(workspace.container_root), callback_port=port, network_enabled=network_enabled)
    if restricted:
        policy["restricted"] = True
    return policy


@contextmanager
def _launch_task_kernel(config, environment, logger_, host_tools):
    """Reserve the existing callback port before the kernel inherits its restrictions."""
    if environment.task_workspace is None:
        yield
        return
    bridge = None
    if host_tools and config.level == SandboxLevel.DOCKER:
        bridge = _ToolBridge(logger_, request_timeout_seconds=config.host_tool_timeout_seconds)
    try:
        endpoint = config.callback_endpoint if host_tools and config.level == SandboxLevel.KUBERNETES else None
        policy = _kernel_policy(environment.task_workspace, config.network_disabled is False, bridge, endpoint,
                                restricted=config.network_proxy is not None)
        token = _task_launch.set((policy, bridge))
        try:
            yield
        finally:
            _task_launch.reset(token)
    except BaseException:
        if bridge is not None:
            bridge.close()
        raise


def _install_host_tool_bridge(
    executor: Any,
    logger_: logging.Logger,
    request_timeout_seconds: Optional[float] = None,
    cancellation_scope: Optional[RunCancellationScope] = None,
    *,
    docker_callback_host: str | None = None,
) -> Any:
    """Keep Nexent tools local while code runs in a remote executor."""
    if getattr(executor, "_nexent_tool_bridge_installed", False):
        return executor

    fixed_registry = (getattr(executor, '_callback_registry', None)
                      if getattr(executor, '_nexent_backend', None) == 'kubernetes' else None)
    launch = _task_launch.get()
    bridge = (launch and launch[1]) or _ToolBridge(
        logger_, request_timeout_seconds=request_timeout_seconds,
        **({'registry': fixed_registry, 'endpoint': executor._callback_endpoint} if fixed_registry is not None else {}),
    )
    bridge._runtime_lifecycle = getattr(executor, '_runtime_lifecycle', None)
    closer_token = (
        cancellation_scope.register_closer(bridge.close)
        if cancellation_scope is not None
        else None
    )
    original_send_tools = executor.send_tools
    original_cleanup = getattr(executor, "cleanup", None)

    def send_tools(tools: dict[str, Any]) -> None:
        host_tools = {name: tool for name, tool in tools.items() if _is_host_tool(tool)}
        remote_tools = {name: tool for name, tool in tools.items() if name not in host_tools}
        original_send_tools(remote_tools)
        if host_tools:
            bridge.register(host_tools)
            bridge_host = (
                (docker_callback_host or bridge._bridge_host())
                if getattr(executor, "container", None) is not None
                else "127.0.0.1"
            )
            proxy_code = bridge.proxy_code(host_tools, bridge_host)
            register_bootstrap = (
                getattr(executor, "register_kernel_bootstrap_code", None)
                if getattr(executor, "_nexent_kernel_recovery_supported", False)
                else None
            )
            if callable(register_bootstrap):
                output = register_bootstrap(proxy_code)
            else:
                output = executor.run_code_raise_errors(proxy_code)
            logger_.debug("Registered %d host tool proxy/proxies: %s", len(host_tools), sorted(host_tools))
            if getattr(output, "logs", None):
                logger_.debug("Host tool proxy registration output: %s", output.logs)

    def cleanup() -> None:
        try:
            if closer_token is not None:
                cancellation_scope.unregister_closer(closer_token)
            bridge.close()
        finally:
            if callable(original_cleanup):
                original_cleanup()

    executor.send_tools = send_tools
    executor.cleanup = cleanup
    executor._nexent_tool_bridge = bridge
    executor._nexent_tool_bridge_installed = True
    return executor


def _execute_with_tool_context(
    executor: Any, code: str, *, trace_execution: bool = False, capture_output: bool = True
) -> Any:
    """Bind remote callbacks to the active span and optionally capture raw output."""
    if trace_execution:
        traced_execute = getattr(type(executor), "execute_with_trace", None)
        if callable(traced_execute):
            trace_options = {} if capture_output else {"capture_output": False}
            return traced_execute(executor, code, **trace_options)

        from nexent.monitor.phase_capture import trace_phase
        with trace_phase(
            "code.execute", input_value={"code": code},
            attributes={"execution.backend": getattr(executor, "_nexent_backend", "local")},
        ) as phase:
            result = _execute_with_tool_context(executor, code)
            if capture_output:
                phase.set_output({
                    "output": getattr(result, "output", None),
                    "logs": getattr(result, "logs", ""),
                })
            return result
    bridge = getattr(executor, "_nexent_tool_bridge", None)
    if not isinstance(bridge, _ToolBridge):
        return executor(code)
    with bridge.execution_context() as execution_id:
        # Keep the submitted source intact: a prepended assignment would break
        # future imports and shift user-code traceback line numbers.
        executor.run_code_raise_errors(bridge.execution_proxy_code(execution_id))
        return executor(code)


# ----------------------------------------------------------------------
# ModuleNotFoundError friendly diagnostic (§6.5)
# ----------------------------------------------------------------------

_MISSING_PKG_RE = re.compile(r"No module named ['\"]([^'\"]+)['\"]")

_PACKAGE_LIST_NOTE = (
    "Nexent sandbox image provides the standard packages listed at:\n"
    "  doc/docs/zh/backend/sandbox-design.md#64\n"
    "Please try: (1) use a pre-installed package; "
    "(2) when sandbox network access is enabled, install a Python dependency "
    "with `%pip install --user <package>` and retry; "
    "(3) implement the logic with Python stdlib; "
    "(4) call a Nexent tool instead of a raw import."
)


def _wrap_with_diagnostics(executor: Any, logger_: logging.Logger) -> Any:
    """
    Wrap ``executor.__call__`` so that ``ModuleNotFoundError`` is converted
    into an LLM-friendly diagnostic message that guides the model towards
    an alternative approach.
    """
    if getattr(executor, "_nexent_diagnostics_wrapped", False):
        return executor

    original_call = executor.__call__

    def wrapped_call(code: str) -> Any:
        try:
            return original_call(code)
        except ModuleNotFoundError as e:
            missing = _MISSING_PKG_RE.search(str(e))
            pkg = missing.group(1) if missing else "unknown"
            logger_.info(
                "Sandbox execution hit missing package '%s'. "
                "Returning dependency-install guidance to the LLM.",
                pkg,
            )
            return (
                f"ModuleNotFoundError: {pkg}\n" + _PACKAGE_LIST_NOTE
            )

    executor.__call__ = wrapped_call
    executor._nexent_diagnostics_wrapped = True
    return executor


# ----------------------------------------------------------------------
# Output file sync to MinIO (§6.A.3)
# ----------------------------------------------------------------------

_MAX_OUTPUT_FILE_BYTES = 100 * 1024 * 1024  # 100 MB


def _sync_outputs_to_minio(
    output_dir: str,
    agent_run_id: str,
    minio_client: Any,
    bucket: str,
    logger_: logging.Logger,
) -> list[dict]:
    """
    Scan ``output_dir`` inside the sandbox container and upload every file to MinIO.

    Must be called BEFORE ``cleanup_executor`` because the container filesystem
    is inaccessible after the container is destroyed.

    Args:
        output_dir: absolute path inside the sandbox container.
        agent_run_id: unique ID of this agent run.
        minio_client: object that exposes ``put_object(bucket, key, data, length)``.
        bucket: MinIO bucket name.
        logger_: logger instance.

    Returns:
        List of uploaded file descriptors (name / size / sha256 / minio_key).
    """
    out_path = Path(output_dir)
    if not out_path.exists():
        return []

    uploaded = []
    prefix = f"agent-runs/{agent_run_id}/output"

    for path in out_path.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(out_path)
        size = path.stat().st_size
        if size == 0 or size > _MAX_OUTPUT_FILE_BYTES:
            logger_.warning(
                "Skipping output file (size=%d): %s",
                size,
                rel,
            )
            continue

        with open(path, "rb") as f:
            data = f.read()
        digest = hashlib.sha256(data).hexdigest()
        object_key = f"{prefix}/{rel}"

        try:
            minio_client.put_object(
                bucket=bucket,
                key=object_key,
                data=data,
                length=len(data),
            )
            uploaded.append({
                "name": str(rel),
                "size": size,
                "sha256": digest,
                "minio_key": object_key,
            })
            logger_.info(
                "Output synced to MinIO: %s (%d bytes)",
                object_key,
                size,
            )
        except Exception as exc:
            logger_.error("MinIO upload failed for %s: %s", rel, exc)

    return uploaded


# ----------------------------------------------------------------------
# Three-layer cleanup (§12)
# ----------------------------------------------------------------------


def cleanup_executor(executor: Any, logger_: logging.Logger, timeout: float = 5.0) -> None:
    """
    Guaranteed-safe sandbox executor cleanup (three layers).

    1. Graceful ``executor.cleanup()`` with a 5-second timeout.
    2. Force-kill the underlying Docker container (if present).
    3. GC fallback.
    """
    if executor is None:
        return

    cleanup_fn = getattr(executor, "cleanup", None)
    if not callable(cleanup_fn):
        return

    try:
        _get_sandbox_thread_manager().run_sync(
            "sandbox",
            ManagedTaskSpec(
                task_name="sandbox-cleanup",
                owner="runtime",
            ),
            cleanup_fn,
            timeout=timeout,
        )
        logger_.debug("Sandbox cleanup succeeded (graceful)")
        return
    except FuturesTimeoutError:
        logger_.warning(
            "Sandbox cleanup timed out (>%.1fs), forcing close",
            timeout,
        )
    except Exception as exc:
        logger_.warning("Sandbox cleanup failed: %s", exc)

    # A kernel lease never owns its shared container, including on cleanup failure.
    if getattr(executor, "_nexent_kernel_lease", False) is True:
        logger_.warning("Kernel lease cleanup did not finish; preserving shared container")
        return

    # Layer 2: force-kill Docker container
    try:
        container_attr = getattr(executor, "container", None)
        if container_attr is not None:
            kill_fn = getattr(container_attr, "kill", None)
            if callable(kill_fn):
                kill_fn()
                logger_.info("Sandbox container force-killed")
    except Exception:
        pass

    # Layer 3: GC fallback
    logger_.debug("Sandbox cleanup: GC fallback after force-kill")


# ----------------------------------------------------------------------
# SandboxPoolManager — system-scoped container pool
# ----------------------------------------------------------------------


SANDBOX_CONTAINER_NAME = "nexent-runtime-sandbox"
SANDBOX_NETWORK_NAME = "nexent_sandbox_control"
_SYSTEM_NETWORK_LABEL = "com.nexent.sandbox.network"
SANDBOX_JUPYTER_PORT = 8888
SANDBOX_SESSION_CONTAINER_PREFIX = "nexent-runtime-sandbox-session"
SANDBOX_PNPM_STORE_SOURCE = "/opt/nexent/pnpm-store"
SANDBOX_PNPM_STORE_PATH = DEFAULT_PNPM_STORE_PATH
_DOCKER_CLONE3_SECCOMP_MIN_VERSION = (20, 10, 10)
_ONLINE_PACKAGE_ENV = {
    "PNPM_CONFIG_OFFLINE": "false",
    "npm_config_offline": "false",
    "COREPACK_ENABLE_NETWORK": "1",
    "PIP_USER": "1",
    "PYTHONPATH": "/home/sandbox/.local/lib/python3.11/site-packages",
    "PATH": (
        "/home/sandbox/.local/bin:/usr/local/bin:/usr/local/sbin:"
        "/usr/sbin:/usr/bin:/sbin:/bin"
    ),
}


def _is_containerized_runtime() -> bool:
    """Return whether the current runtime is running inside a Docker container."""
    return Path("/.dockerenv").exists()


def _docker_bridge_gateway(client: Any) -> str:
    """Return the Docker host IPv4 address without requiring ``host-gateway``.

    Docker Engine versions before 20.10 do not understand the special
    ``host-gateway`` value in ``ExtraHosts``. The default bridge gateway is the
    equivalent concrete host address and is supported by older daemons.
    """
    network = client.networks.get("bridge")
    network.reload()
    ipam_configs = ((network.attrs or {}).get("IPAM") or {}).get("Config") or []
    for config in ipam_configs:
        gateway = config.get("Gateway")
        if not gateway:
            continue
        try:
            if ipaddress.ip_address(gateway).version == 4:
                return gateway
        except ValueError:
            continue
    raise RuntimeError("Docker bridge network does not expose an IPv4 gateway")


def _apply_legacy_docker_seccomp_compatibility(
    client: Any,
    container_run_kwargs: dict[str, Any],
    logger_: logging.Logger,
) -> None:
    """Disable seccomp only for Docker versions whose default profile blocks clone3."""
    try:
        server_version = str(client.version()["Version"])
        version_match = re.match(r"^(\d+)\.(\d+)\.(\d+)", server_version)
        if version_match is None:
            raise ValueError(f"unrecognized Docker server version: {server_version}")
        parsed_version = tuple(int(part) for part in version_match.groups())
    except Exception as exc:
        logger_.warning(
            "Could not determine Docker server version; preserving the default seccomp profile: %s",
            exc,
        )
        return

    if parsed_version < _DOCKER_CLONE3_SECCOMP_MIN_VERSION:
        container_run_kwargs["security_opt"] = ["seccomp=unconfined"]
        logger_.warning(
            "Docker server %s predates clone3 support in the default seccomp profile; "
            "starting the sandbox with seccomp=unconfined for compatibility",
            server_version,
        )


def _ensure_sandbox_control_network(client: Any) -> Any:
    """Return an internal control network shared only with the runtime."""
    import docker

    try:
        network = client.networks.get(SANDBOX_NETWORK_NAME)
    except docker.errors.NotFound:
        network = client.networks.create(
            SANDBOX_NETWORK_NAME,
            driver="bridge",
            internal=True,
        )
    network.reload()
    if not bool((network.attrs or {}).get("Internal")):
        raise RuntimeError(
            f"Sandbox control network {SANDBOX_NETWORK_NAME} must be internal"
        )

    if _is_containerized_runtime():
        runtime_container = client.containers.get(socket.gethostname())
        connected = (network.attrs or {}).get("Containers") or {}
        if runtime_container.id not in connected:
            network.connect(runtime_container, aliases=["nexent-runtime"])
            network.reload()
    return network


def _attach_sandbox_to_control_network(
    client: Any,
    container: Any,
    *,
    alias: str,
) -> Any:
    """Attach an egress-enabled sandbox to the internal runtime control plane."""
    network = _ensure_sandbox_control_network(client)
    container.reload()
    connected = (network.attrs or {}).get("Containers") or {}
    if container.id not in connected:
        network.connect(container, aliases=[alias])
        network.reload()
    return network


def _require_docker_attachment(
    client: Any, container: Any, network_name: str, *, internal: bool, allow_loopback: bool = False,
) -> Any:
    """Verify the actual network, not the requested Docker creation options."""
    try:
        container.reload()
        config = container.attrs["HostConfig"]
        settings = container.attrs["NetworkSettings"]
        attached = settings["Networks"]
        network_id = attached.get(network_name, {}).get("NetworkID")
        if (
            set(attached) != {network_name}
            or not network_id
            or config["NetworkMode"] not in (network_name, network_id)
            or config.get("PublishAllPorts")
        ):
            raise SandboxBackendUnavailableError("Docker sandbox must use only its expected control network")
        bindings = config.get("PortBindings") or {}
        active_ports = settings.get("Ports") or {}
        if allow_loopback:
            expected_port = f"{SANDBOX_JUPYTER_PORT}/tcp"
            for ports in (bindings, active_ports):
                for port, endpoints in ports.items():
                    if endpoints and (port != expected_port or any(
                        endpoint.get("HostIp") != "127.0.0.1" for endpoint in endpoints
                    )):
                        raise SandboxBackendUnavailableError("Docker sandbox has an unexpected published port")
            _published_sandbox_port(container)
        elif any(bindings.values()) or any(active_ports.values()):
            raise SandboxBackendUnavailableError("Docker sandbox control network must not publish ports")
        # Docker networks.get performs a new inspect on every admission.
        network = client.networks.get(network_id)
        if (
            network.id != network_id or network.attrs.get("Name") != network_name
            or network.attrs.get("Driver") != "bridge" or network.attrs.get("Internal") is not internal
        ):
            raise SandboxBackendUnavailableError("Docker sandbox control network properties do not match policy")
        return network
    except SandboxBackendUnavailableError:
        raise
    except Exception as exc:
        raise SandboxBackendUnavailableError("Cannot inspect the Docker sandbox control network") from exc


def _check_managed_docker_network(config: SandboxConfig, container: Any) -> tuple[Any, Any] | None:
    if not (config.require_internal_docker_network or config.isolate_docker_session_network or config.network_proxy):
        return
    client = container.client
    containerized = _is_containerized_runtime()
    if (config.require_internal_docker_network or config.network_proxy) and not containerized:
        raise SandboxBackendUnavailableError("No verified internal sandbox network is available for the host Runtime")
    network_name = f"{container.name}-control" if config.isolate_docker_session_network else SANDBOX_NETWORK_NAME
    network = _require_docker_attachment(
        client, container, network_name, internal=config.network_disabled, allow_loopback=not containerized,
    )
    members = {container.id}
    runtime = None
    if containerized:
        _require_no_runtime_forwarding()
        try:
            runtime = client.containers.get(socket.gethostname())
            members.add(runtime.id)
        except Exception as exc:
            raise SandboxBackendUnavailableError("Cannot inspect Docker Runtime control network membership") from exc
    if set(network.attrs.get("Containers") or {}) != members:
        raise SandboxBackendUnavailableError("Unexpected Docker sandbox control network membership")
    if config.network_proxy is not None:
        host = container.attrs["HostConfig"]
        configured = dict(item.split("=", 1) for item in (container.attrs["Config"].get("Env") or []) if "=" in item)
        expected = sandbox_proxy_environment(_docker_endpoint_ip(network, runtime.id))
        dropped = {name.removeprefix("CAP_") for name in (host.get("CapDrop") or [])}
        if (host.get("Privileged") or host.get("CapAdd") or not {"NET_RAW", "NET_ADMIN"} <= dropped
                or any(configured.get(key) != value for key, value in expected.items())):
            raise SandboxBackendUnavailableError("Docker sandbox proxy environment or security properties do not match policy")
    return network, runtime


def _docker_endpoint_ip(network: Any, container_id: str) -> str:
    endpoint = (network.attrs.get("Containers") or {}).get(container_id, {})
    address = endpoint.get("IPv4Address", "").partition("/")[0]
    if not address:
        raise SandboxBackendUnavailableError("Docker sandbox proxy endpoint has no verified IPv4 address")
    return address


def _docker_proxy_run_options(network: Any, runtime: Any, run_kwargs: dict) -> None:
    network.reload()
    run_kwargs["environment"] = {**(run_kwargs.get("environment") or {}),
                                 **sandbox_proxy_environment(_docker_endpoint_ip(network, runtime.id))}
    run_kwargs["cap_drop"] = ["NET_RAW", "NET_ADMIN"]


def _bind_docker_proxy(config: SandboxConfig, container: Any) -> Any:
    if config.network_proxy is None:
        return None
    network, runtime = _check_managed_docker_network(config, container)
    runtime_address = _docker_endpoint_ip(network, runtime.id)
    sandbox_address = _docker_endpoint_ip(network, container.id)

    def verify():
        current, current_runtime = _check_managed_docker_network(config, container)
        if (container.status != "running" or current.id != network.id or current_runtime.id != runtime.id
                or _docker_endpoint_ip(current, container.id) != sandbox_address
                or _docker_endpoint_ip(current, runtime.id) != runtime_address):
            raise SandboxBackendUnavailableError("Docker sandbox proxy ownership changed")

    return config.network_proxy.attach(container.id, sandbox_address, runtime_address, verify=verify)


def _require_no_runtime_forwarding() -> None:
    """A Docker Runtime attached to multiple networks must not route between them."""
    ipv4 = Path("/proc/sys/net/ipv4/ip_forward")
    ipv6 = Path("/proc/sys/net/ipv6/conf/all/forwarding")
    try:
        settings = [ipv4.read_text(encoding="ascii").strip()]
        if ipv6.exists():
            settings.append(ipv6.read_text(encoding="ascii").strip())
    except OSError as exc:
        raise SandboxBackendUnavailableError("Cannot verify Docker Runtime IP forwarding") from exc
    if any(value != "0" for value in settings):
        raise SandboxBackendUnavailableError("Docker Runtime IP forwarding must be disabled")


def _remove_session_network(network: Any, runtime: Any, logger_: logging.Logger) -> None:
    """Release only the network and Runtime endpoint allocated by this session."""
    try:
        network.reload()
        if runtime is not None and runtime.id in (network.attrs.get("Containers") or {}):
            network.disconnect(runtime)
        network.remove()
    except Exception as exc:
        logger_.warning("Unable to clean up Docker session control network %s: %s", network.id, type(exc).__name__)


def _seed_pnpm_offline_store(container: Any) -> None:
    """Seed a read-only pnpm store on the workspace filesystem when available."""
    source_check = container.exec_run(
        ["test", "-d", f"{SANDBOX_PNPM_STORE_SOURCE}/v3"],
        user="root",
    )
    if getattr(source_check, "exit_code", None) != 0:
        return

    target_check = container.exec_run(
        ["test", "-d", f"{SANDBOX_PNPM_STORE_PATH}/v3"],
        user="root",
    )
    if getattr(target_check, "exit_code", None) == 0:
        return

    commands = [
        ["mkdir", "-p", SANDBOX_PNPM_STORE_PATH],
        ["cp", "-a", f"{SANDBOX_PNPM_STORE_SOURCE}/.", SANDBOX_PNPM_STORE_PATH],
        ["chmod", "-R", "a-w", SANDBOX_PNPM_STORE_PATH],
    ]
    for command in commands:
        result = container.exec_run(command, user="root")
        if getattr(result, "exit_code", None) != 0:
            raise RuntimeError(
                f"Failed to prepare pnpm offline store with {command[0]}"
            )


def _kernel_gateway_command(hostname: Optional[str] = None) -> list[str]:
    """Return the Kernel Gateway command required by Nexent's health checks."""
    return [
        "python", "-c", TLS_BOOTSTRAP, hostname or SANDBOX_CONTAINER_NAME, TLS_DIRECTORY,
        "jupyter",
        "kernelgateway",
        f"--KernelGatewayApp.certfile={TLS_CERTIFICATE}",
        f"--KernelGatewayApp.keyfile={TLS_DIRECTORY}/server.key",
        "--KernelGatewayApp.ip=0.0.0.0",
        f"--KernelGatewayApp.port={SANDBOX_JUPYTER_PORT}",
        "--KernelGatewayApp.allow_origin=*",
        "--ServerApp.allow_remote_access=True",
        "--JupyterWebsocketPersonality.list_kernels=True",
    ]


def _sandbox_connection_hosts(container: Any) -> list[str]:
    """Return Jupyter connection hosts in preferred order for this runtime."""
    if _is_containerized_runtime():
        return [SANDBOX_CONTAINER_NAME]

    hosts = ["127.0.0.1"]
    networks = (container.attrs.get("NetworkSettings") or {}).get("Networks") or {}
    network_ip = (networks.get(SANDBOX_NETWORK_NAME) or {}).get("IPAddress")
    if network_ip:
        hosts.append(network_ip)
    return hosts


def _published_sandbox_port(container: Any) -> int:
    """Read the effective loopback mapping, never a requested or guessed port."""
    ports = (container.attrs.get("NetworkSettings") or {}).get("Ports") or {}
    for binding in ports.get(f"{SANDBOX_JUPYTER_PORT}/tcp") or []:
        if binding.get("HostIp") != "127.0.0.1":
            continue
        try:
            port = int(binding.get("HostPort", ""))
        except (TypeError, ValueError):
            continue
        if 0 < port < 65536:
            return port
    raise RuntimeError("Docker sandbox has no effective loopback port mapping for Jupyter")

def _legacy_docker_workspace(config: SandboxConfig) -> tuple[str, str] | None:
    root = config.extra_kwargs.get("workspace_root")
    if not root:
        return None
    target = str(Path(root).resolve())
    return config.extra_kwargs.get("workspace_volume_name") or target, target


def _docker_workspace_identity(
    config: SandboxConfig,
) -> tuple[SandboxWorkspace | None, DockerWorkspaceMount | tuple[str, str] | None]:
    return config.bind_workspace(), config.docker_workspace() or _legacy_docker_workspace(config)


def _matches_docker_workspace(owner, previous: SandboxConfig, requested: SandboxConfig) -> bool:
    identity = getattr(owner, "_nexent_workspace_identity", None)
    if identity is None:
        identity = _docker_workspace_identity(previous)
    return identity == _docker_workspace_identity(requested)


_DOCKER_CPU_PERIOD = 100_000
_STOPPED_DOCKER_STATES = {"exited", "dead"}


def _system_network_mode(config: SandboxConfig) -> SandboxNetworkMode:
    if config.network_proxy is not None:
        return SandboxNetworkMode.RESTRICTED
    return SandboxNetworkMode.DISABLED if config.network_disabled else SandboxNetworkMode.ENABLED


def _validate_system_network_mode(container, config: SandboxConfig) -> None:
    """Check the creation mode in addition to the inspected network and proxy settings."""
    mode = _system_network_mode(config)
    recorded = container.labels.get(_SYSTEM_NETWORK_LABEL)
    if recorded is not None and recorded != mode.value:
        raise SandboxBackendUnavailableError("Running SYSTEM sandbox network mode differs; container preserved")
    if mode == SandboxNetworkMode.RESTRICTED:
        # _check_managed_docker_network verifies the exact endpoint, isolation and capabilities.
        return
    if mode == SandboxNetworkMode.ENABLED and recorded is not None:
        return

    # Older containers have no mode label. An ordinary corporate proxy on the
    # egress bridge is compatible, but an ambiguous managed endpoint is not.
    for entry in container.attrs["Config"].get("Env") or []:
        key, _, value = entry.partition("=")
        if key.lower() not in {"http_proxy", "https_proxy", "all_proxy"} or not value:
            continue
        if mode == SandboxNetworkMode.ENABLED:
            try:
                endpoint = urlsplit(value if "://" in value else f"//{value}")
                if endpoint.hostname and not any(c.isspace() for c in value) and endpoint.port != SANDBOX_PROXY_PORT:
                    continue
            except ValueError:
                pass
        raise SandboxBackendUnavailableError("Running SYSTEM sandbox has unexpected proxy settings")


def _validate_recovered_docker_config(container, config: SandboxConfig) -> None:
    """Check the persisted container before trusting any settings from this request."""
    attrs = container.attrs
    if (attrs.get("Config") or {}).get("Image") != config.docker_image:
        raise SandboxBackendUnavailableError("Running SYSTEM sandbox image reference differs; container preserved")
    # A mutable tag can now point at a different image. Only resolve it locally.
    image_id = attrs.get("Image")
    if not image_id or image_id != container.client.images.get(config.docker_image).id:
        raise SandboxBackendUnavailableError("Running SYSTEM sandbox image ID differs; container preserved")
    host = attrs.get("HostConfig") or {}
    if host.get("Memory") != config.memory_limit_mb * 1024**2:
        raise SandboxBackendUnavailableError("Running SYSTEM sandbox memory limit differs; container preserved")
    if (host.get("CpuPeriod") != _DOCKER_CPU_PERIOD
            or host.get("CpuQuota") != int(config.cpu_quota * _DOCKER_CPU_PERIOD)):
        raise SandboxBackendUnavailableError("Running SYSTEM sandbox CPU limit differs; container preserved")


class _RecoveredDockerExecutor:
    """Minimal Docker executor facade for a container owned by another runtime."""

    def __init__(
        self,
        container: Any,
        logger_: logging.Logger,
        host: str,
        additional_imports: Optional[list[str]] = None,
        port: int = SANDBOX_JUPYTER_PORT,
        tls_client: Optional[SandboxTLSClient] = None,
    ) -> None:
        self.container = container
        self.client = container.client
        self.logger = _make_smolagents_logger(logger_)
        self._logger = logger_
        self.host = host
        self.port = port
        self.base_url = f"https://{self.host}:{self.port}"
        self.tls_client = tls_client if tls_client is not None else load_container_tls(container)
        self.additional_imports = additional_imports or []
        self.installed_packages = []
        self._nexent_backend = "docker"
        self._session_network: tuple[Any, Any] | None = None
        self._close_proxy = None

    def detach_proxy(self) -> None:
        """Release only the proxy binding acquired by this Runtime."""
        try:
            if self._close_proxy is not None:
                try:
                    self._close_proxy()
                finally:
                    self._close_proxy = None
        except SandboxBackendUnavailableError as exc:
            self._logger.warning("Docker sandbox proxy cleanup deferred: %s", type(exc).__name__)

    def cleanup(self) -> None:
        """Stop and remove the recovered container when the pool is shut down."""
        self.detach_proxy()
        try:
            self.container.remove(force=True)
        except Exception as exc:
            self._logger.warning("Failed to remove recovered sandbox container: %s", exc)
        finally:
            try:
                self.tls_client.close()
            finally:
                if self._session_network is not None:
                    _remove_session_network(*self._session_network, self._logger)
                    self._session_network = None


class _JupyterKernelLease:
    """Expose one isolated Jupyter kernel using a borrowed pinned connection."""

    _nexent_kernel_lease = True
    _task_workspace: SandboxWorkspace | None = None
    _task_policy: dict | None = None
    _docker_references = None
    _task_state = None
    _task_network_enabled = False
    _task_restricted = False

    def __init__(
        self,
        container_executor: Any,
        logger_: logging.Logger,
        receive_timeout_seconds: float = 30,
    ) -> None:
        self._container_executor = container_executor
        self.logger = container_executor.logger
        self.additional_imports = getattr(container_executor, "additional_imports", [])
        self.installed_packages = list(getattr(container_executor, "installed_packages", []))
        self._nexent_backend = getattr(container_executor, "_nexent_backend", "docker")
        self._logger = logger_
        self.base_url = container_executor.base_url
        self.host = container_executor.host
        self.port = container_executor.port
        self._receive_timeout_seconds = float(receive_timeout_seconds)
        if self._receive_timeout_seconds <= 0:
            raise ValueError("Sandbox WebSocket receive timeout must be positive")
        self._requests = container_executor.tls_client.http
        self._ssl_context = container_executor.tls_client.ssl_context
        launch = _task_launch.get()
        self._task_policy = launch[0] if launch else None
        self.kernel_id = self._create_kernel()
        self._channel_session_id = secrets.token_hex(16)
        self.ws_url = self._build_channels_url(self.kernel_id)
        self._closed = False
        self._unhealthy = False
        self._nexent_kernel_recovery_supported = True
        self._cached_variables: Optional[dict[str, Any]] = None
        self._cached_tools: Optional[dict[str, Any]] = None
        self._kernel_bootstrap_code: list[str] = []
        self._cancellation_scope: Optional[RunCancellationScope] = None

    def _confine_task(self, workspace: SandboxWorkspace) -> None:
        """Refuse a default or mismatched kernel before any application code runs."""
        expected = _kernel_policy(workspace, self._task_network_enabled, getattr(self, "_nexent_tool_bridge", None),
                                  restricted=self._task_restricted)
        self.run_code_raise_errors(
            "import sys as _nexent_sys\n"
            f"if getattr(_nexent_sys, '_nexent_task_policy', None) != {expected!r}:\n"
            "    raise PermissionError('Missing or incorrect sandbox kernel policy')\n"
        )
        self._task_workspace = workspace

    def _create_kernel(self) -> str:
        """Create kernels using this owner's pinned trust, including on recovery."""
        options = {}
        if self._task_policy is not None:
            options["json"] = {"name": _TASK_KERNEL_NAME, "env": {"KERNEL_NEXENT_TASK": json.dumps(self._task_policy)}}
        response = self._requests.post(
            f"{self.base_url}/api/kernels", timeout=self._receive_timeout_seconds, **options,
        )
        if response.status_code != 201:
            raise RuntimeError(f"Jupyter kernel creation failed (status={response.status_code})")
        return response.json()["id"]

    def _check_execution_cancelled(self) -> None:
        """Cancellation must stop channel waits and framework-state replay."""
        scope = getattr(self, "_cancellation_scope", None)
        if scope is not None and scope.stop_event.is_set():
            raise FuturesCancelledError("Sandbox kernel execution cancelled")

    def _wait_for_kernel_channel_ready(self, ws: Any) -> None:
        """Verify shell and IOPub delivery before sending code with side effects."""
        from websocket import ABNF, WebSocketConnectionClosedException, WebSocketTimeoutException

        request_id = secrets.token_hex(16)
        ws.send(json.dumps({
            "header": {
                "msg_id": request_id, "session": self._channel_session_id,
                "username": "nexent", "msg_type": "kernel_info_request", "version": "5.3",
            },
            "parent_header": {}, "metadata": {}, "content": {}, "channel": "shell",
        }))
        deadline = time.monotonic() + min(3.0, self._receive_timeout_seconds)
        reply_received = idle_received = False
        while not (reply_received and idle_received):
            self._check_execution_cancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WebSocketTimeoutException("Kernel channel readiness handshake timed out")
            ws.settimeout(remaining)
            opcode, raw = ws.recv_data(control_frame=True)
            if opcode in (ABNF.OPCODE_PING, ABNF.OPCODE_PONG):
                continue
            if opcode == ABNF.OPCODE_CLOSE or not raw:
                raise WebSocketConnectionClosedException("Kernel channel closed during handshake")
            message = json.loads(raw)
            if message.get("parent_header", {}).get("msg_id") != request_id:
                continue
            kind = message.get("msg_type") or message.get("header", {}).get("msg_type")
            reply_received |= kind == "kernel_info_reply"
            idle_received |= kind == "status" and message.get("content", {}).get("execution_state") == "idle"

    @contextmanager
    def _kernel_channel(self):
        """Retry only the side-effect-free handshake, never a submitted execution."""
        from websocket import (
            WebSocketBadStatusException,
            WebSocketConnectionClosedException,
            WebSocketTimeoutException,
            create_connection,
        )

        channel_host = urlsplit(self.ws_url).hostname
        if not channel_host:
            raise ValueError("Sandbox WebSocket URL must contain a hostname")
        for attempt in range(3):
            self._check_execution_cancelled()
            ws = None
            scope = getattr(self, "_cancellation_scope", None)
            token = None
            try:
                try:
                    ws = create_connection(
                        self.ws_url, timeout=self._receive_timeout_seconds,
                        sslopt={"context": self._ssl_context},
                        # websocket-client only retains no_proxy with an explicit proxy host.
                        # The matching bypass entry prevents any proxy connection to this host.
                        http_proxy_host=channel_host,
                        http_no_proxy=[channel_host], redirect_limit=0,
                    )
                    status = ws.getstatus()
                    if status != 101:
                        raise WebSocketBadStatusException(
                            "Sandbox WebSocket handshake requires status 101", status,
                        )
                    if scope is not None:
                        token = scope.register_closer(lambda channel=ws: self._interrupt_channel(channel))
                    self._check_execution_cancelled()
                    self._wait_for_kernel_channel_ready(ws)
                except (TimeoutError, ConnectionError, WebSocketTimeoutException,
                        WebSocketConnectionClosedException, WebSocketBadStatusException) as exc:
                    self._check_execution_cancelled()
                    if isinstance(exc, WebSocketBadStatusException) and exc.status_code != 404:
                        raise
                    if attempt == 2:
                        self._unhealthy = True
                        raise RuntimeError("Sandbox kernel channel readiness failed before code submission") from exc
                    self._logger.warning(
                        "Sandbox channel handshake retry: kernel_id=%s attempt=%d error_type=%s",
                        self.kernel_id, attempt + 1, type(exc).__name__,
                    )
                    continue
                self._check_execution_cancelled()
                yield ws
                return
            except Exception:
                self._check_execution_cancelled()
                raise
            finally:
                if scope is not None and token is not None:
                    scope.unregister_closer(token)
                if ws is not None:
                    ws.close()

    @staticmethod
    def _interrupt_channel(channel):
        # Closing a descriptor from another thread does not reliably wake an
        # SSL recv on Linux. Shut down the socket before releasing its wrapper.
        try:
            raw_socket = getattr(channel, 'sock', None)
            if raw_socket is not None:
                try:
                    raw_socket.shutdown(socket.SHUT_RDWR)
                except (OSError, ValueError):
                    pass
        finally:
            channel.shutdown()

    def _build_channels_url(self, kernel_id: str) -> str:
        """Build a Kernel Gateway channel URL with a stable client session."""
        session_id = getattr(self, "_channel_session_id", None)
        if not session_id:
            session_id = secrets.token_hex(16)
            self._channel_session_id = session_id
        return (
            f"wss://{self.host}:{self.port}/api/kernels/{kernel_id}/channels"
            f"?session_id={session_id}"
        )

    def run_code_raise_errors(self, code: str) -> Any:
        import json

        from websocket import (
            ABNF,
            WebSocketConnectionClosedException,
            WebSocketTimeoutException,
        )

        from nexent.core.agents.sandbox.compatibility import (
            AgentError,
            CodeOutput,
            _websocket_send_execute_request,
        )

        self._check_execution_cancelled()
        if self._closed:
            raise RuntimeError("Sandbox kernel lease is already closed")
        config = getattr(self, "_nexent_sandbox_config", None)
        if isinstance(config, SandboxConfig) and self._nexent_backend == "docker":
            _check_managed_docker_network(config, self.container)
        if self._unhealthy:
            self._replace_unhealthy_kernel()

        with self._kernel_channel() as ws:
            self._execution_pending = True
            msg_id = _websocket_send_execute_request(code, ws)
            outputs = []
            result = None
            status_deadline = time.monotonic() + self._receive_timeout_seconds

            while True:
                self._check_execution_cancelled()
                now = time.monotonic()
                if now >= status_deadline:
                    self._check_kernel_channel_health(
                        "the terminal execution message was not received before the watchdog deadline"
                    )
                    status_deadline = time.monotonic() + self._receive_timeout_seconds
                    now = time.monotonic()

                ws.settimeout(max(status_deadline - now, 0.001))
                raw_message = None
                try:
                    opcode, raw_message = ws.recv_data(control_frame=True)
                except WebSocketTimeoutException as exc:
                    try:
                        self._check_kernel_channel_health(
                            "no WebSocket messages were received before the watchdog deadline"
                        )
                    except RuntimeError as health_error:
                        raise health_error from exc
                    status_deadline = time.monotonic() + self._receive_timeout_seconds
                    continue
                except WebSocketConnectionClosedException as exc:
                    try:
                        self._check_kernel_channel_health(
                            "the Jupyter WebSocket connection closed unexpectedly",
                            allow_busy=False,
                        )
                    except RuntimeError as health_error:
                        raise health_error from exc

                if opcode in (ABNF.OPCODE_PING, ABNF.OPCODE_PONG):
                    continue
                if opcode == ABNF.OPCODE_CLOSE:
                    self._check_kernel_channel_health(
                        "the Jupyter WebSocket connection sent a close frame",
                        allow_busy=False,
                    )
                if not raw_message:
                    self._check_kernel_channel_health(
                        "the Jupyter WebSocket connection returned an empty frame",
                        allow_busy=False,
                    )
                if isinstance(raw_message, bytes):
                    raw_message = raw_message.decode("utf-8")

                message = json.loads(raw_message)
                parent_msg_id = message.get("parent_header", {}).get("msg_id")
                if parent_msg_id != msg_id:
                    continue

                msg_type = message.get("msg_type") or message.get("header", {}).get("msg_type", "")
                content = message.get("content", {})
                if msg_type == "stream":
                    outputs.append(content["text"])
                    status_deadline = time.monotonic() + self._receive_timeout_seconds
                elif msg_type == "execute_result":
                    result = content["data"].get("text/plain")
                    status_deadline = time.monotonic() + self._receive_timeout_seconds
                elif msg_type == "error":
                    self._execution_pending = False
                    error = AgentError("\n".join(content.get("traceback", [])), self.logger)
                    error.execution_logs = "".join(outputs)
                    raise error
                elif msg_type == "status" and content.get("execution_state") == "idle":
                    self._execution_pending = False
                    break

            return CodeOutput(
                output=result,
                logs="".join(outputs),
                is_final_answer=False,
            )

    def _check_kernel_channel_health(
        self,
        reason: str,
        *,
        allow_busy: bool = True,
    ) -> None:
        """Fail a lost kernel channel while allowing a genuinely busy kernel to continue."""
        self._check_execution_cancelled()
        state = self._get_kernel_execution_state()
        if allow_busy and state == "busy":
            self._logger.debug(
                "Sandbox kernel %s remains busy after %.1fs: %s",
                self.kernel_id,
                self._receive_timeout_seconds,
                reason,
            )
            return

        self._unhealthy = True
        message = (
            f"Sandbox kernel channel failed: {reason}; state={state!r}; "
            "the kernel lease was marked unhealthy and will be replaced before the next execution"
        )
        self._logger.warning(message)
        raise RuntimeError(message)

    def _get_kernel_execution_state(self) -> Optional[str]:
        """Return the live Jupyter kernel state after a WebSocket receive timeout."""
        try:
            response = self._requests.get(
                f"{self.base_url}/api/kernels/{self.kernel_id}",
                timeout=self._receive_timeout_seconds,
            )
            response.raise_for_status()
            return response.json().get("execution_state")
        except Exception as exc:
            self._logger.warning(
                "Failed to query sandbox kernel %s after WebSocket timeout: %s",
                self.kernel_id,
                exc,
            )
            return None

    def _replace_unhealthy_kernel(self) -> None:
        """Bound recovery even when replaying framework state enters setup again."""
        self._check_execution_cancelled()
        if getattr(self, "_kernel_replacement_in_progress", False):
            raise RuntimeError("Sandbox kernel recovery failed during framework-state replay")
        self._kernel_replacement_count = getattr(self, "_kernel_replacement_count", 0) + 1
        self._kernel_replacement_in_progress = True
        try:
            self._replace_kernel_and_restore_state()
        finally:
            self._kernel_replacement_in_progress = False

    def _replace_kernel_and_restore_state(self) -> None:
        """Replace a failed kernel and restore framework-managed execution state."""
        from nexent.core.agents.sandbox.compatibility import (
            RemotePythonExecutor,
        )

        self._check_execution_cancelled()
        previous_kernel_id = self.kernel_id
        if self._docker_references is not None:
            self._assert_docker_generation()
        confirmed = False
        try:
            response = self._requests.delete(
                f"{self.base_url}/api/kernels/{previous_kernel_id}",
                timeout=5,
            )
            confirmed = response.status_code == 204
            if response.status_code not in (204, 404):
                self._logger.warning(
                    "Failed to delete unhealthy sandbox kernel %s before replacement: status=%s",
                    previous_kernel_id,
                    response.status_code,
                )
        except Exception as exc:
            self._logger.warning(
                "Failed to delete unhealthy sandbox kernel %s before replacement: %s",
                previous_kernel_id,
                exc,
            )

        if not confirmed and getattr(self, "_journal_kernel", False):
            raise RuntimeError("Cannot replace an unconfirmed shared kernel")
        self._logger.warning(
            "Replacing unhealthy sandbox kernel %s for the current agent run",
            previous_kernel_id,
        )
        try:
            self._check_execution_cancelled()
            kernel_id = self._create_kernel()
            self.kernel_id = kernel_id
            if self._docker_references is not None:
                self._assert_docker_generation()
                self._docker_references.add(self._generation, "kernel", kernel_id, previous_kernel_id)
            self._channel_session_id = secrets.token_hex(16)
            self.ws_url = self._build_channels_url(kernel_id)
            self._unhealthy = False

            if self._task_workspace is not None:
                self._confine_task(self._task_workspace)
            if self._cached_variables is not None:
                RemotePythonExecutor.send_variables(self, self._cached_variables)
            if self._cached_tools is not None:
                RemotePythonExecutor.send_tools(self, self._cached_tools)
            for code in self._kernel_bootstrap_code:
                self.run_code_raise_errors(code)
        except FuturesCancelledError:
            raise
        except Exception as exc:
            self._unhealthy = True
            self._logger.exception(
                "Failed to replace unhealthy sandbox kernel %s",
                previous_kernel_id,
            )
            raise RuntimeError(
                f"Failed to replace unhealthy sandbox kernel {previous_kernel_id}"
            ) from exc

        self._logger.info(
            "Replaced unhealthy sandbox kernel %s with %s",
            previous_kernel_id,
            self.kernel_id,
        )

    def __call__(self, code_action: str) -> Any:
        shell_policy = getattr(self, "_nexent_shell_policy", ShellPolicy.BOXED)
        if shell_policy != ShellPolicy.BOXED:
            violations = _scan_shell_calls(
                code_action,
                allow_package_installs=getattr(
                    self,
                    "_nexent_allow_package_installs",
                    False,
                ),
            )
            if violations:
                self._logger.warning(
                    "Sandbox shell guard blocked %d call(s): %s",
                    len(violations),
                    violations,
                )
                message = (
                    "SecurityError: this shell command is not permitted by the sandbox policy.\n"
                    "Detected: " + ", ".join(violations) + "\n"
                    "Suggestion: when network access is enabled, install Python packages with a "
                    "shell-free `subprocess` pip-install argv or `%pip install`; otherwise use an "
                    "approved Nexent tool or pure Python."
                )
                return _make_code_output(message)
        if getattr(self, "_nexent_online_user_site", False):
            code_action = _ONLINE_USER_SITE_BOOTSTRAP + code_action
        if self._task_state is not None:
            from nexent.core.agents.sandbox.run_state import python_owner

            with self._task_state.reserve(write=True, owner=python_owner.get()):
                self._validate_task()
                try:
                    result = self.run_code_raise_errors(code_action)
                    self._validate_task()
                    return result
                except BaseException:
                    if getattr(self, "_execution_pending", False):
                        self._task_state.freeze()
                    raise
        return self.run_code_raise_errors(code_action)

    def send_variables(self, variables: dict[str, Any]) -> None:
        from nexent.core.agents.sandbox.compatibility import RemotePythonExecutor
        self._cached_variables = dict(variables)
        recovery_count = getattr(self, "_kernel_replacement_count", 0)
        try:
            RemotePythonExecutor.send_variables(self, variables)
        except Exception as exc:
            self._check_execution_cancelled()
            if not self._can_retry_initialization(recovery_count):
                raise
            self._logger.warning(
                "Retrying sandbox variable registration with a replacement kernel: %s",
                exc,
            )
            # Kernel replacement replays _cached_variables together with all
            # other framework-managed state, so a second explicit send would
            # only duplicate the registration.
            self._replace_unhealthy_kernel()

    def install_packages(self, additional_imports: list[str]) -> list[str]:
        from nexent.core.agents.sandbox.compatibility import RemotePythonExecutor
        return RemotePythonExecutor.install_packages(self, additional_imports)

    def send_tools(self, tools: dict[str, Any]) -> None:
        from nexent.core.agents.sandbox.compatibility import RemotePythonExecutor
        self._cached_tools = dict(tools)
        recovery_count = getattr(self, "_kernel_replacement_count", 0)
        try:
            RemotePythonExecutor.send_tools(self, tools)
        except Exception as exc:
            self._check_execution_cancelled()
            if not self._can_retry_initialization(recovery_count):
                raise
            self._logger.warning(
                "Retrying sandbox tool registration with a replacement kernel: %s",
                exc,
            )
            # _replace_unhealthy_kernel replays the cached tools, variables,
            # host-tool proxies, and run-workspace bootstrap in one pass.
            self._replace_unhealthy_kernel()

    def register_kernel_bootstrap_code(self, code: str) -> Any:
        """Execute and retain framework bootstrap code for future kernel replacement."""
        recovery_count = getattr(self, "_kernel_replacement_count", 0)
        try:
            output = self.run_code_raise_errors(code)
        except Exception as exc:
            self._check_execution_cancelled()
            if not self._can_retry_initialization(recovery_count):
                raise
            self._logger.warning(
                "Retrying sandbox bootstrap registration with a replacement kernel: %s",
                exc,
            )
            self._replace_unhealthy_kernel()
            output = self.run_code_raise_errors(code)
        if code not in self._kernel_bootstrap_code:
            self._kernel_bootstrap_code.append(code)
        return output

    def _can_retry_initialization(self, recovery_count: int) -> bool:
        return (
            self._unhealthy
            and not getattr(self, "_kernel_replacement_in_progress", False)
            and getattr(self, "_kernel_replacement_count", 0) == recovery_count
        )

    def cleanup(self) -> None:
        """Delete this kernel while leaving the shared container running."""
        if self._closed:
            return
        from requests.exceptions import ConnectionError as RequestsConnectionError

        url = f"{self.base_url}/api/kernels/{self.kernel_id}"
        deadline = time.monotonic() + 5
        try:
            if self._docker_references is not None:
                self._assert_docker_generation()
            try:
                response = self._requests.delete(url, timeout=5)
            except RequestsConnectionError:
                # Retrying the same lease is safe if the gateway applied the first DELETE.
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                response = self._requests.delete(url, timeout=remaining)
            if response.status_code == 204 and self._docker_references is not None:
                self._assert_docker_generation()
                self._docker_references.finish(self.kernel_id)
            if response.status_code not in (204, 404):
                self._logger.warning(
                    "Failed to delete sandbox kernel %s: status=%s",
                    self.kernel_id,
                    response.status_code,
                )
        finally:
            self._closed = True


class _DockerKernelLease(_JupyterKernelLease):
    """Keep the existing Docker lease API over the shared Jupyter protocol."""

    @property
    def container(self) -> Any:
        return self._container_executor.container


class _SessionDockerContainerGroup:
    """Reference-count the environment and kernel leases of one session container."""

    def __init__(self, container_executor: Any) -> None:
        self.container_executor = container_executor
        self._lease_count = 0
        self._closed = False
        self._lock = threading.Lock()

    def acquire(self) -> None:
        if not self.acquire_if_open():
            raise RuntimeError("Session sandbox container group is already closed")

    def acquire_if_open(self) -> bool:
        with self._lock:
            if self._closed:
                return False
            self._lease_count += 1
            return True

    def release(self) -> None:
        should_cleanup = False
        with self._lock:
            if self._lease_count <= 0:
                return
            self._lease_count -= 1
            if self._lease_count == 0 and not self._closed:
                self._closed = True
                should_cleanup = True
        if should_cleanup:
            self.container_executor.cleanup()

    def close_if_unused(self) -> None:
        """Remove the container when construction failed before a lease attached."""
        should_cleanup = False
        with self._lock:
            if self._lease_count == 0 and not self._closed:
                self._closed = True
                should_cleanup = True
        if should_cleanup:
            self.container_executor.cleanup()

    def close_for_shutdown(self) -> None:
        """Close the owner even if a lease could not finish its cleanup."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self.container_executor.cleanup()


class _SessionDockerExecutor(_DockerKernelLease):
    """A dedicated kernel lease in an agent-tree-shared session container."""

    def __init__(
        self,
        container_group: _SessionDockerContainerGroup,
        logger_: logging.Logger,
        receive_timeout_seconds: float = 30,
    ) -> None:
        self._session_container_group = container_group
        self._session_lease_released = False
        self._session_release_lock = threading.Lock()
        container_group.acquire()
        try:
            super().__init__(
                container_group.container_executor,
                logger_,
                receive_timeout_seconds,
            )
        except BaseException:
            container_group.release()
            raise

    def cleanup(self) -> None:
        """Delete this kernel and release its shared container reference once."""
        with self._session_release_lock:
            if self._session_lease_released:
                return
            self._session_lease_released = True
        try:
            super().cleanup()
        finally:
            self._session_container_group.release()


class SandboxSession:
    """Trusted Agent-tree holder for a single lazily initialized Docker SESSION owner."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._group: _SessionDockerContainerGroup | None = None


class SandboxEnvironmentLease:
    """A checked sandbox environment reference with no implied kernel lease."""

    def __init__(
        self,
        owner: Any,
        generation: str | tuple[str, str],
        validate: Callable[[], None],
        release: Callable[[SandboxEnvironmentLease], None],
        session_container_group: _SessionDockerContainerGroup | None,
    ) -> None:
        self._owner = owner
        self._generation = generation
        self._validate = validate
        self._release: Callable[[SandboxEnvironmentLease], None] | None = release
        self._session_container_group = session_container_group
        self.task_workspace: SandboxWorkspace | None = None
        self.docker_references = None
        self.cancellation_scope: RunCancellationScope | None = None
        self._executions = 0
        self._pending_docker_execs: dict[str, Callable[[], None]] = {}
        self._session_cleanup = None
        self._closed = False
        self._lock = threading.Lock()

    @property
    def generation(self) -> str | tuple[str, str]:
        """Identity of the original, rather than a replacement, execution target."""
        return self._generation

    @property
    def connection(self) -> Any:
        """Return the owned, current connection after rechecking the caller's policy."""
        self._assert_open()
        self._validate()
        self._assert_open()
        return self._owner

    @property
    def session_container_group(self) -> _SessionDockerContainerGroup | None:
        """Hand the same SESSION owner to the existing Python executor factory."""
        self.connection  # A kernel must not receive an expired SESSION owner.
        return self._session_container_group

    def _assert_open(self) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("Sandbox environment lease is closed")

    def retain_execution(self) -> Callable[[], None]:
        """Pin the environment until the caller confirms execution has stopped.

        Acquire before dispatch. Transport cancellation or loss of an exit
        status leaves the reference with the caller performing reconciliation.
        The returned release callback is idempotent and can outlive the lease.
        """
        self.connection
        with self._lock:
            if self._closed:
                raise RuntimeError("Sandbox environment lease is closed")
            self._executions += 1

        finished = False

        def finish() -> None:
            nonlocal finished
            with self._lock:
                if finished:
                    return
                finished = True
                self._executions -= 1
            self._release_if_ready()

        return finish

    def defer_docker_execution(self, exec_id: str, finish: Callable[[], None]) -> None:
        """Hand an unconfirmed exec to pool maintenance, even if the caller closed its lease."""
        with self._lock:
            if self._release is not None:
                self._pending_docker_execs[exec_id] = finish

    def defer_session_cleanup(self, cleanup) -> None:
        """One isolated command owns this lease until its Kubernetes session exits."""
        with self._lock:
            if self._release is not None:
                self._session_cleanup = cleanup

    def _reconcile_executions(self) -> None:
        with self._lock:
            cleanup = self._session_cleanup
        if cleanup is not None:
            cleanup()
        self._reconcile_docker_executions()

    def _reconcile_docker_executions(self) -> None:
        with self._lock:
            pending = tuple(self._pending_docker_execs)
        for exec_id in pending:
            if self._docker_execution_stopped(exec_id):
                with self._lock:
                    finish = self._pending_docker_execs.pop(exec_id, None)
                if finish is not None:
                    finish()

    @staticmethod
    def _stop_abandoned_kernel(owner, kernel_id, assert_generation):
        http = owner.tls_client.http
        url = f"{owner.base_url}/api/kernels/{kernel_id}"
        try:
            assert_generation()
            response = http.get(url, timeout=3)
            if response.status_code != 200 or response.json().get("id") != kernel_id:
                return False
            assert_generation()
            if http.delete(url, timeout=5).status_code != 204 or http.get(url, timeout=3).status_code != 404:
                return False
            assert_generation()
            return True
        except Exception:
            return False

    @staticmethod
    def confirm_shared_exec(api, generation: tuple[str, str], exec_id: str) -> bool:
        """Check a retained execution reference without reopening or replaying it."""
        container_id, started_at = generation
        if not container_id or not started_at or not exec_id:
            return False
        try:
            state = api.exec_inspect(exec_id)
            if (state.get("ID") != exec_id or state.get("ContainerID") != container_id
                    or state.get("Running") is not False or type(state.get("ExitCode")) is not int
                    or not 0 <= state["ExitCode"] <= 255):
                return False
            current = api.inspect_container(container_id)
            return (current.get("Id") == container_id and current["State"].get("Running") is True
                    and current["State"].get("StartedAt") == started_at)
        except Exception:
            # Missing or unreachable is not an exit receipt.
            return False

    def _docker_execution_stopped(self, exec_id: str) -> bool:
        from docker.errors import NotFound

        api = self._owner.container.client.api
        if self.task_workspace is not None:
            return self.confirm_shared_exec(api, self._generation, exec_id)
        try:
            state = api.exec_inspect(exec_id)
            if state.get("Running") is False and isinstance(state.get("ExitCode"), int):
                return True
        except Exception:
            # Even a missing exec alone cannot confirm that the process exited.
            pass

        container_id, started_at = self._generation
        try:
            state = api.inspect_container(container_id)["State"]
        except NotFound:
            return True
        except Exception:
            return False
        return state.get("Status") in {"exited", "dead"} or (
            bool(state.get("StartedAt")) and state["StartedAt"] != started_at
        )

    def _release_if_ready(self, *, shutdown: bool = False) -> None:
        with self._lock:
            if not self._closed or (self._executions and not shutdown):
                return
            release, self._release = self._release, None
            self._pending_docker_execs.clear()
            self._session_cleanup = None
        if release is not None:
            release(self)

    def close(self) -> None:
        with self._lock:
            self._closed = True
        self._release_if_ready()

    def _close_for_shutdown(self) -> None:
        """Release even retained references when the owner is being destroyed."""
        with self._lock:
            self._closed = True
        self._release_if_ready(shutdown=True)

    def __enter__(self) -> SandboxEnvironmentLease:
        return self

    def __exit__(self, *_exc_info: Any) -> None:
        self.close()


class SandboxPoolManager:
    """
    Singleton pool manager for ``container_scope=system`` sandboxes.

    Maintains one pre-warmed DockerExecutor per system pool key and creates a
    dedicated Jupyter kernel lease for each agent run. Kernel leases are removed
    when a run ends; shared containers are destroyed only during shutdown or
    unrecoverable container failure.

    Thread-safety: all public methods acquire ``_lock`` before touching shared
    state.

    Legacy non-Docker pool entries may be evicted after ``idle_ttl_seconds``.
    System-scoped Docker containers are intentionally excluded and remain warm
    until application shutdown or an explicit failure cleanup.

    Usage::

        pool = SandboxPoolManager.get_instance()
        executor = pool.acquire(config, logger_)
        # ... use executor across multiple agent runs ...
        pool.release(executor)   # or pool.release_immediate(executor)
    """

    _instance: Optional["SandboxPoolManager"] = None
    _instance_lock = threading.Lock()

    def __init__(self) -> None:
        self._pools: dict[str, list[Any]] = {}          # image → list of idle executors
        self._in_use: dict[int, str] = {}               # executor id → pool key
        self._executors: dict[int, Any] = {}            # active executor id → executor
        self._last_touch: dict[int, float] = {}         # executor id → last access timestamp
        self._system_containers: dict[str, Any] = {}    # pool key → shared DockerExecutor
        self._lease_owners: dict[int, Any] = {}         # kernel lease id → shared container
        self._environment_leases: dict[int, SandboxEnvironmentLease] = {}
        self._lock = threading.Lock()
        self._container_build_lock = threading.Lock()
        self._idle_ttl_seconds: float = 300.0            # legacy pool setting
        self._evict_thread: Optional[threading.Thread] = None
        self._evict_execution = None
        self._stop_evict = threading.Event()

    @classmethod
    def get_instance(cls) -> "SandboxPoolManager":
        """Get or create the global SandboxPoolManager singleton."""
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = cls()
                    cls._instance._start_evictor()
        return cls._instance

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def acquire(
        self,
        config: SandboxConfig,
        logger_: logging.Logger,
        host_tools_exist: bool = False,
        session_container_group: Optional[_SessionDockerContainerGroup] = None,
        cancellation_scope: Optional[RunCancellationScope] = None,
    ) -> Any:
        """
        Acquire a warm executor from the pool, or create a new one if the pool
        is empty or scope is SESSION.

        For ``scope=SESSION`` this always creates a fresh executor.
        For ``scope=SYSTEM`` this tries to pop from the pool first.
        """
        if config.scope == SandboxScope.SESSION:
            if config.level == SandboxLevel.DOCKER:
                self._check_system_startup_cancelled(cancellation_scope)
            executor = self._build_executor(
                config,
                logger_,
                host_tools_exist,
                session_container_group=session_container_group,
                cancellation_scope=cancellation_scope,
            )
            group = getattr(executor, "_nexent_session_container_group", None)
            if isinstance(group, _SessionDockerContainerGroup):
                try:
                    with self._lock:
                        self._check_system_startup_cancelled(cancellation_scope)
                        self._executors[id(executor)] = executor
                except FuturesCancelledError:
                    self._destroy_executor(executor, logger_)
                    if self._stop_evict.is_set():
                        group.close_for_shutdown()
                    raise
            return executor

        if config.level == SandboxLevel.KUBERNETES:
            return self._acquire_kubernetes_kernel(config, logger_, host_tools_exist, cancellation_scope)

        if config.level == SandboxLevel.DOCKER:
            return self._acquire_shared_docker_kernel(
                config, logger_, host_tools_exist, cancellation_scope=cancellation_scope
            )

        pool_key = (
            f"{config.docker_image}|host_tools=true"
            if host_tools_exist
            else config.docker_image
        )
        with self._lock:
            pool = self._pools.get(pool_key, [])
            while pool:
                ex = pool.pop()
                if self._is_alive(ex):
                    ex_id = id(ex)
                    self._in_use[ex_id] = pool_key
                    self._executors[ex_id] = ex
                    self._last_touch[ex_id] = _now()
                    logger_.debug("Reused pooled sandbox container (key=%s)", pool_key)
                    return ex
                self._destroy_executor(ex, logger_)
            self._pools.setdefault(pool_key, [])

        ex = self._build_executor(config, logger_, host_tools_exist)
        with self._lock:
            ex_id = id(ex)
            self._in_use[ex_id] = pool_key
            self._executors[ex_id] = ex
            self._last_touch[ex_id] = _now()
        logger_.info(
            "Created new system-scoped sandbox (image=%s, memory=%dMB, network=%s)",
            config.docker_image,
            config.memory_limit_mb,
            "host bridge" if host_tools_exist else ("disabled" if config.network_disabled else "bridge"),
        )
        return ex

    def acquire_environment(
        self,
        config: SandboxConfig,
        logger_: logging.Logger,
        *,
        session: SandboxSession | None = None,
        cancellation_scope: RunCancellationScope | None = None,
        check_policy: Callable[[Any], SandboxWorkspace | None] | None = None,
        host_tools_exist: bool = False,
    ) -> SandboxEnvironmentLease:
        """Borrow a protected execution environment without creating a kernel.

        A Runtime-owned caller supplies the same session holder and host-tool
        requirements for an Agent tree, regardless of which operation starts it.
        Additional policy verification receives the real backend connection and
        raises on denial. It is repeated when the caller accesses the connection.
        A shared Python/Skill verifier returns the immutable run mapping.
        """
        if check_policy is None:
            check_policy = config.task_verifier
        self._check_system_startup_cancelled(cancellation_scope)
        group = None
        if config.level == SandboxLevel.KUBERNETES:
            if session is not None:
                raise ValueError("Kubernetes SYSTEM does not accept a Docker session holder")
            owner = self._get_kubernetes_owner(config, cancellation_scope)
            pool_key = "kubernetes:" + config.owner.key
        elif config.level == SandboxLevel.DOCKER and config.scope == SandboxScope.SYSTEM:
            if session is not None:
                raise ValueError("Docker SYSTEM does not accept a session holder")
            strict_config = replace(config, failure_policy="error")
            owner = self._get_or_create_shared_docker_owner(
                strict_config, logger_, host_tools_exist, cancellation_scope,
            )
            pool_key = config.docker_image
        elif config.level == SandboxLevel.DOCKER and config.scope == SandboxScope.SESSION:
            group = self._acquire_session_environment(
                config, logger_, session or SandboxSession(), cancellation_scope, host_tools_exist,
            )
            owner, pool_key = group.container_executor, None
        else:
            raise SandboxBackendUnavailableError("Protected environment acquisition requires Docker or Kubernetes SYSTEM")

        lease = None
        try:
            if config.level == SandboxLevel.DOCKER:
                self._check_docker_environment_config(owner, config)
                generation = self._docker_generation(owner)
            else:
                generation = owner.generation

            def assert_generation():
                if config.level == SandboxLevel.DOCKER:
                    if self._docker_generation(owner) != generation:
                        raise SandboxGenerationChangedError("Sandbox environment generation changed")
                else:
                    owner.assert_generation()

            def validate():
                self._check_system_startup_cancelled(cancellation_scope)
                assert_generation()
                if config.level == SandboxLevel.DOCKER:
                    _check_managed_docker_network(config, owner.container)
                if check_policy is not None:
                    verified = check_policy(owner)
                    if config.task_verifier is not None and check_policy is not config.task_verifier:
                        mapping = config.task_verifier(owner)
                        if isinstance(verified, SandboxWorkspace) and verified != mapping:
                            raise PermissionError("Conflicting shared task workspaces")
                        verified = mapping
                    if isinstance(verified, SandboxWorkspace):
                        if lease.task_workspace is None:
                            lease.task_workspace = verified
                        elif verified != lease.task_workspace:
                            raise PermissionError("Shared task workspace changed")
                    elif lease.task_workspace is not None:
                        raise PermissionError("Shared task workspace revoked")
                    assert_generation()
                self._check_system_startup_cancelled(cancellation_scope)

            with self._lock:
                self._check_system_startup_cancelled(cancellation_scope)
                if pool_key is not None and self._system_containers.get(pool_key) is not owner:
                    raise SandboxGenerationChangedError("Sandbox environment is no longer owned by the pool")
                lease = SandboxEnvironmentLease(owner, generation, validate, self._release_environment, group)
                lease.cancellation_scope = cancellation_scope
                self._environment_leases[id(lease)] = lease
            lease.connection  # Verify identity and policy before publishing the reference to the caller.
            if config.task_state is not None:
                if lease.task_workspace is None:
                    raise PermissionError("Shared task verification missing")
                config.task_state.pin_generation(generation)
            if (config.level == SandboxLevel.DOCKER and lease.task_workspace is not None
                    and config.docker_references is not None):
                lease.docker_references = config.docker_references
                lease.assert_docker_generation = assert_generation

                def confirm(kind, ref):
                    if kind == "exec":
                        return lease.confirm_shared_exec(owner.container.client.api, generation, ref)
                    return lease._stop_abandoned_kernel(owner, ref, assert_generation)

                lease.docker_references.reconcile(generation, confirm)
                lease.connection
            return lease
        except BaseException:
            if lease is not None:
                lease.close()
            elif group is not None:
                group.release()
            raise

    def _release_environment(self, lease: SandboxEnvironmentLease) -> None:
        with self._lock:
            self._environment_leases.pop(id(lease), None)
        if lease._session_container_group is not None:
            lease._session_container_group.release()

    def _has_environment_reference(self, owner: Any) -> bool:
        """Check active environment borrows while the pool lock is held."""
        return any(lease._owner is owner for lease in self._environment_leases.values())

    @staticmethod
    def _docker_generation(owner) -> tuple[str, str]:
        container = getattr(owner, "container", None)
        if container is None:
            raise SandboxBackendUnavailableError("No Docker container for the protected sandbox")
        container.reload()
        started_at = container.attrs.get("State", {}).get("StartedAt")
        if container.status != "running" or not container.id or not started_at:
            raise SandboxGenerationChangedError("Docker sandbox has no running generation")
        return container.id, started_at

    @staticmethod
    def _check_docker_environment_config(owner, config: SandboxConfig) -> None:
        previous = getattr(owner, "_nexent_sandbox_config", None)
        if isinstance(previous, SandboxConfig) and not _matches_docker_workspace(owner, previous, config):
            raise SandboxBackendUnavailableError("Docker sandbox workspace changed; container preserved")
        if not isinstance(previous, SandboxConfig) or (
            previous.docker_image != config.docker_image
            or previous.scope != config.scope
            or previous.network_disabled != config.network_disabled
            or bool(previous.network_proxy) != bool(config.network_proxy)
            or previous.memory_limit_mb != config.memory_limit_mb
            or previous.cpu_quota != config.cpu_quota
        ):
            raise SandboxBackendUnavailableError("Docker environment does not match the requested sandbox configuration")

    def _acquire_session_environment(self, config, logger_, session, cancellation_scope, host_tools_exist):
        while not session._lock.acquire(timeout=0.1):
            self._check_system_startup_cancelled(cancellation_scope)
        try:
            self._check_system_startup_cancelled(cancellation_scope)
            group = session._group
            if group is not None and group.acquire_if_open():
                return group
            group = self._build_docker_executor(
                replace(config, failure_policy="error"), logger_, host_tools_exist,
                cancellation_scope=cancellation_scope, environment_only=True,
            )
            group.acquire()
            try:
                self._log_session_owner(group.container_executor, logger_)
            except BaseException:
                group.release()
                raise
            session._group = group
            return group
        finally:
            session._lock.release()

    def _check_system_startup_cancelled(
        self, cancellation_scope: Optional[RunCancellationScope],
    ) -> None:
        """Stop startup without treating run cancellation as a shared-owner failure."""
        if self._stop_evict.is_set() or (
            cancellation_scope is not None and cancellation_scope.stop_event.is_set()
        ):
            raise FuturesCancelledError("System sandbox startup cancelled")

    def _reconcile_executions(self, owner=None) -> None:
        # Transport calls and finish callbacks must run outside the pool lock.
        with self._lock:
            leases = [lease for lease in self._environment_leases.values()
                      if owner is None or lease._owner is owner]
        for lease in leases:
            try:
                lease._reconcile_executions()
            except Exception as error:
                logger.warning("Sandbox execution reconciliation failed: %s", type(error).__name__)

    def _discard_docker_owner(self, pool_key, owner, logger_):
        self._reconcile_executions(owner)
        with self._lock:
            if self._system_containers.get(pool_key) is not owner:
                return
            if self._has_environment_reference(owner):
                raise RuntimeError("Sandbox owner has active environment leases")
            self._system_containers.pop(pool_key)
        self._destroy_executor(owner, logger_)

    def _get_or_create_shared_docker_owner(
        self,
        config: SandboxConfig,
        logger_: logging.Logger,
        host_tools_exist: bool,
        cancellation_scope: Optional[RunCancellationScope] = None,
    ) -> Any:
        """Find or initialize the shared Docker owner without leasing a kernel."""
        # A system sandbox has one fixed Docker container and network regardless
        # of whether an individual lease exposes Runtime-hosted tools. Host-tool
        # bridges are installed per kernel lease below, so splitting the owner by
        # host_tools_exist would let two pool owners manage and remove the same
        # named container.
        # A long-lived pool owner must never keep the first run's capabilities.
        config = replace(config, task_state=None, task_verifier=None, docker_references=None)
        pool_key = config.docker_image

        def get_existing_owner() -> Any:
            with self._lock:
                owner = self._system_containers.get(pool_key)
                if isinstance(getattr(owner, "_nexent_sandbox_config", None), SandboxConfig):
                    self._check_docker_environment_config(owner, config)
                return owner

        self._check_system_startup_cancelled(cancellation_scope)
        owner = get_existing_owner()
        if owner is not None and self._is_alive(owner):
            return owner
        if owner is not None:
            self._discard_docker_owner(pool_key, owner, logger_)

        while not self._container_build_lock.acquire(timeout=0.1):
            self._check_system_startup_cancelled(cancellation_scope)
        try:
            self._check_system_startup_cancelled(cancellation_scope)
            owner = get_existing_owner()
            if owner is not None and self._is_alive(owner):
                return owner
            if owner is not None:
                self._discard_docker_owner(pool_key, owner, logger_)

            owner = self._recover_docker_container(
                config,
                logger_,
                host_tools_exist,
            )
            recovered = owner is not None
            if owner is None:
                self._remove_stale_docker_containers(config, logger_)
                owner = self._build_executor(
                    config, logger_, host_tools_exist, cancellation_scope=cancellation_scope,
                )
            if not hasattr(owner, "base_url") or not hasattr(owner, "container"):
                return owner
            with self._lock:
                cancelled = self._stop_evict.is_set() or (
                    cancellation_scope is not None and cancellation_scope.stop_event.is_set()
                )
                existing = owner if cancelled else self._system_containers.setdefault(pool_key, owner)
            if cancelled or existing is not owner:
                # An unpublished recovery may still serve work from the previous Runtime.
                if recovered:
                    try:
                        owner.detach_proxy()
                    finally:
                        owner.tls_client.close()
                else:
                    self._destroy_executor(owner, logger_)
                if cancelled:
                    raise FuturesCancelledError("System sandbox startup cancelled before publication")
                owner = existing
            return owner
        finally:
            self._container_build_lock.release()

    def _acquire_shared_docker_kernel(
        self,
        config: SandboxConfig,
        logger_: logging.Logger,
        host_tools_exist: bool,
        cancellation_scope: Optional[RunCancellationScope] = None,
        *,
        environment: SandboxEnvironmentLease | None = None,
    ) -> Any:
        """Create one Docker container per system pool and lease one kernel per run."""
        pool_key = config.docker_image

        container_executor = None
        lease = None
        for attempt in range(2):
            if environment is not None:
                container_executor = environment.connection
                if (not getattr(container_executor, "base_url", None)
                        or getattr(container_executor, "container", None) is None):
                    raise SandboxBackendUnavailableError("Missing Docker Gateway for the verified environment")
            else:
                container_executor = self._get_or_create_shared_docker_owner(
                    config, logger_, host_tools_exist, cancellation_scope,
                )
            if not hasattr(container_executor, "base_url") or not hasattr(
                container_executor,
                "container",
            ):
                return container_executor
            managed = _check_managed_docker_network(config, container_executor.container)
            callback_host = None
            if host_tools_exist and config.network_disabled and managed is not None:
                # Offline kernels cannot resolve hostnames. Use the verified Runtime endpoint only.
                network, runtime = managed
                if runtime is not None:
                    callback_host = str(ipaddress.IPv4Address(_docker_endpoint_ip(network, runtime.id)))
            try:
                self._check_system_startup_cancelled(cancellation_scope)
                # Revalidate immediately before creating the kernel. This closes
                # the restart window between owner lookup and the Kernel Gateway
                # request, while the one retry rebuilds stale recovered owners.
                if not self._is_alive(container_executor):
                    raise RuntimeError("Shared sandbox container stopped before kernel lease creation")
                lease = _DockerKernelLease(
                    container_executor,
                    logger_,
                    receive_timeout_seconds=config.timeout_seconds,
                )
                lease._cancellation_scope = cancellation_scope
                break
            except FuturesCancelledError:
                # The owner is already shared. Cancelling this run must not remove it.
                raise
            except Exception as exc:
                if environment is not None:
                    # An authorized workspace cannot migrate on a failed kernel handshake.
                    raise
                self._check_system_startup_cancelled(cancellation_scope)
                with self._lock:
                    active = any(
                        getattr(executor, "container", None) is getattr(container_executor, "container", None)
                        for executor in self._executors.values()
                        if getattr(executor, "container", None) is not None
                    )
                if active:
                    raise RuntimeError(
                        "Kernel connection failed; preserving the shared container with active leases"
                    ) from exc
                self._discard_docker_owner(pool_key, container_executor, logger_)
                if attempt == 0:
                    logger_.warning(
                        "Shared sandbox lease creation failed; rebuilding owner once: %s",
                        exc,
                    )
                    continue
                raise RuntimeError(
                    "Failed to create a kernel lease after rebuilding the shared sandbox"
                ) from exc

        if lease is None:  # pragma: no cover - loop either assigns or raises
            raise RuntimeError("Failed to create a shared sandbox kernel lease")
        try:
            self._check_system_startup_cancelled(cancellation_scope)
            if host_tools_exist:
                lease = _install_host_tool_bridge(
                    lease, logger_, request_timeout_seconds=config.host_tool_timeout_seconds,
                    cancellation_scope=cancellation_scope, docker_callback_host=callback_host,
                )
            if environment is not None and environment.task_workspace is not None:
                if environment.docker_references is not None:
                    environment.assert_docker_generation()
                    environment.docker_references.add(environment.generation, "kernel", lease.kernel_id)
                    lease._docker_references = environment.docker_references
                    lease._assert_docker_generation = environment.assert_docker_generation
                    lease._generation = environment.generation
                    lease._journal_kernel = True
                lease._task_network_enabled = config.network_disabled is False
                lease._task_restricted = config.network_proxy is not None
                lease._confine_task(environment.task_workspace)
                lease._task_state = config.task_state
                lease._validate_task = environment._validate
        except BaseException:
            lease.cleanup()
            raise
        lease = _wrap_executor(lease, config, logger_)
        lease._nexent_sandbox_config = config
        lease._nexent_pool_key = pool_key
        with self._lock:
            cancelled = self._stop_evict.is_set() or (
                cancellation_scope is not None and cancellation_scope.stop_event.is_set()
            )
            if not cancelled:
                self._in_use[id(lease)] = pool_key
                self._lease_owners[id(lease)] = container_executor
                self._executors[id(lease)] = lease
                self._last_touch[id(lease)] = _now()
        if cancelled:
            lease.cleanup()
            raise FuturesCancelledError("System sandbox kernel acquisition cancelled")
        logger_.debug(
            "Leased dedicated Jupyter kernel %s from shared sandbox (key=%s)",
            lease.kernel_id,
            pool_key,
        )
        return lease

    def _get_kubernetes_owner(self, config, cancellation_scope):
        self._check_system_startup_cancelled(cancellation_scope)
        if (config.scope != SandboxScope.SYSTEM or not isinstance(config.owner, SandboxOwner)
                or not isinstance(config.system_profile, SystemSandboxProfile) or config.runtime_backend is None):
            raise SandboxBackendUnavailableError('Kubernetes sandbox requires a trusted Runtime SYSTEM owner')
        config.system_profile.validate_config(config)
        connection = config.runtime_backend.ensure_system(
            config.owner, config.system_profile,
            check_cancelled=lambda: self._check_system_startup_cancelled(cancellation_scope),
        )
        with self._lock:
            self._check_system_startup_cancelled(cancellation_scope)
            self._system_containers["kubernetes:" + config.owner.key] = connection
        return connection

    def _acquire_kubernetes_kernel(
        self, config, logger_, host_tools_exist, cancellation_scope, *, environment: SandboxEnvironmentLease | None = None,
    ):
        from nexent.core.agents.sandbox_kubernetes_lease import KubernetesKernelLease

        try:
            connection = (environment.connection if environment is not None
                          else self._get_kubernetes_owner(config, cancellation_scope))
        except SandboxPreExecutionError:
            if environment is not None or config.failure_policy != 'local':
                raise
            self._check_system_startup_cancelled(cancellation_scope)
            logger_.warning('Kubernetes preflight failed before execution intent; explicit local fallback requested')
            local_config = replace(config, level=SandboxLevel.LOCAL, scope=SandboxScope.SESSION)
            return self.acquire(local_config, logger_, host_tools_exist, cancellation_scope=cancellation_scope)
        connection.logger = _make_smolagents_logger(logger_)
        pool_key = 'kubernetes:' + config.owner.key
        lease = KubernetesKernelLease(connection, logger_, receive_timeout_seconds=config.timeout_seconds,
                                      run_lifecycle=config.run_lifecycle,
                                      shared_task=environment is not None and environment.task_workspace is not None)
        lease._cancellation_scope = cancellation_scope
        lease._callback_registry = config.callback_registry
        lease._callback_endpoint = config.callback_endpoint
        try:
            self._check_system_startup_cancelled(cancellation_scope)
            if host_tools_exist:
                if config.callback_registry is None or config.callback_endpoint is None:
                    raise RuntimeError('Kubernetes sandbox requires the fixed owner callback route')
                lease = _install_host_tool_bridge(lease, logger_, config.host_tool_timeout_seconds, cancellation_scope)
            if environment is not None and environment.task_workspace is not None:
                lease._task_network_enabled = config.network_disabled is False
                lease._task_restricted = config.network_proxy is not None
                lease._confine_task(environment.task_workspace)
                lease._task_state = config.task_state
                lease._validate_task = environment._validate
            lease = _wrap_executor(lease, config, logger_)
            lease._nexent_sandbox_config = config
            lease._nexent_pool_key = pool_key
            with self._lock:
                self._check_system_startup_cancelled(cancellation_scope)
                self._in_use[id(lease)] = pool_key
                self._lease_owners[id(lease)] = connection
                self._executors[id(lease)] = lease
                self._last_touch[id(lease)] = _now()
            return lease
        except BaseException:
            lease.cleanup()
            raise

    def release(self, executor: Any, logger_: logging.Logger) -> None:
        """
        Return an executor to the pool for reuse.

        For ``scope=SESSION`` this immediately destroys the container.
        For ``scope=SYSTEM`` this returns it to the idle pool.
        """
        if executor is None:
            return

        ex_id = id(executor)
        with self._lock:
            shared_container = self._lease_owners.pop(ex_id, None)
            pool_key = self._in_use.pop(ex_id, None)
            self._executors.pop(ex_id, None)
            self._last_touch.pop(ex_id, None)

        if shared_container is not None:
            self._destroy_executor(executor, logger_)
            logger_.debug("Released Jupyter kernel lease; shared container remains running")
            return

        if pool_key is None:
            self._destroy_executor(executor, logger_)
            return

        config = getattr(executor, "_nexent_sandbox_config", None)
        if config and config.scope == SandboxScope.SESSION:
            self._destroy_executor(executor, logger_)
            return

        with self._lock:
            self._pools.setdefault(pool_key, []).append(executor)
            self._last_touch[ex_id] = _now()
        logger_.debug("Returned sandbox to pool (key=%s)", pool_key)

    def release_immediate(self, executor: Any, logger_: logging.Logger) -> None:
        """
        Immediately destroy an executor without returning it to the pool.

        Use this in error paths where reuse is unsafe (e.g. execution error
        may have left malicious state in the container).
        """
        ex_id = id(executor)
        with self._lock:
            shared_container = self._lease_owners.pop(ex_id, None)
            pool_key = self._in_use.pop(ex_id, None)
            self._executors.pop(ex_id, None)
            self._last_touch.pop(ex_id, None)
        self._destroy_executor(executor, logger_)
        if getattr(executor, '_nexent_backend', None) == 'kubernetes':
            # A concurrent acquisition may already borrow this owner even when
            # it has not published its kernel. Per-invocation release cannot delete it.
            return
        if shared_container is not None:
            with self._lock:
                if (self._has_environment_reference(shared_container)
                        or any(owner is shared_container for owner in self._lease_owners.values())):
                    logger_.info("Preserving shared sandbox with other active leases")
                    return
                if self._system_containers.get(pool_key) is shared_container:
                    self._system_containers.pop(pool_key, None)
            self._destroy_executor(shared_container, logger_)

    def shutdown(self, logger_: logging.Logger) -> None:
        """
        Permanently shut down the pool manager and destroy all pooled containers.

        Call this during application shutdown.
        """
        self._stop_evict.set()
        if self._evict_execution is not None:
            _get_sandbox_thread_manager().cancel(
                self._evict_execution.execution_id,
                reason="sandbox pool shutting down",
                wait_timeout=10,
            )

        with self._lock:
            all_executors: list[Any] = []
            for pool in self._pools.values():
                all_executors.extend(pool)
            all_executors.extend(self._executors.values())
            all_executors.extend(self._system_containers.values())
            environments = tuple(self._environment_leases.values())
            session_groups = {
                group for executor in self._executors.values()
                if isinstance(
                    group := getattr(executor, "_nexent_session_container_group", None),
                    _SessionDockerContainerGroup,
                )
            }
            session_groups.update(
                environment._session_container_group for environment in environments
                if environment._session_container_group is not None
            )
            self._pools.clear()
            self._system_containers.clear()
            self._in_use.clear()
            self._lease_owners.clear()
            self._executors.clear()
            self._last_touch.clear()

        for environment in environments:
            try:
                environment._close_for_shutdown()
            except Exception as exc:
                logger_.warning("Sandbox environment cleanup failed: %s", type(exc).__name__)
        for ex in {id(ex): ex for ex in all_executors}.values():
            self._destroy_executor(ex, logger_)
        for group in session_groups:
            try:
                group.close_for_shutdown()
            except Exception as exc:
                logger_.warning("Session sandbox cleanup failed: %s", type(exc).__name__)
        logger_.info("SandboxPoolManager shut down")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _build_executor(
        self,
        config: SandboxConfig,
        logger_: logging.Logger,
        host_tools_exist: bool = False,
        session_container_group: Optional[_SessionDockerContainerGroup] = None,
        cancellation_scope: Optional[RunCancellationScope] = None,
    ) -> Any:
        """Construct and (for docker) eagerly start a container."""
        level = config.level

        if level == SandboxLevel.LOCAL:
            imports = config.extra_kwargs.get("additional_authorized_imports", [])
            return _wrap_executor(
                _make_local_executor(imports),
                config,
                logger_,
            )

        if level == SandboxLevel.DOCKER:
            return self._build_docker_executor(
                config,
                logger_,
                host_tools_exist,
                session_container_group=session_container_group,
                cancellation_scope=cancellation_scope,
            )

        if level == SandboxLevel.WASM:
            if host_tools_exist:
                raise RuntimeError(
                    "WASM sandbox does not support host tool callbacks; use Docker or LOCAL"
                )
            return self._build_wasm_executor(config, logger_)

        raise ValueError(f"Unsupported SandboxLevel: {config.level}")

    def _recover_docker_container(
        self,
        config: SandboxConfig,
        logger_: logging.Logger,
        host_tools_exist: bool,
    ) -> Optional[Any]:
        """Recover a healthy Docker sandbox left by a previous runtime process."""
        from requests.exceptions import SSLError

        tls_client = None
        try:
            import docker

            client = docker.from_env()
            containers = [
                item for item in client.containers.list(all=True, filters={"name": SANDBOX_CONTAINER_NAME})
                if item.name == SANDBOX_CONTAINER_NAME
            ]
            if not containers:
                logger_.debug("No persisted sandbox container named %s found", SANDBOX_CONTAINER_NAME)
                return None

            container = containers[0]
            container.reload()
            labels = container.labels or {}
            if container.name != SANDBOX_CONTAINER_NAME or labels.get("com.nexent.sandbox") != "runtime":
                raise SandboxBackendUnavailableError("Cannot confirm SYSTEM sandbox ownership; container preserved")
            require_tls_container(container)
            if container.status in _STOPPED_DOCKER_STATES:
                return None
            if container.status != "running":
                raise SandboxBackendUnavailableError("Cannot confirm SYSTEM sandbox state; container preserved")

            workspace_identity = _docker_workspace_identity(config)
            workspace_mount = workspace_identity[1]
            mounts = container.attrs["Mounts"]
            if isinstance(workspace_mount, DockerWorkspaceMount):
                matches = labels.get("com.nexent.workspace") == workspace_mount.mount_id and any(
                    workspace_mount.matches_mount(mount) for mount in mounts
                )
            elif workspace_mount is not None:
                source, target = workspace_mount
                if Path(source).is_absolute():
                    bind = DockerWorkspaceMount(source, PurePosixPath(target))
                    matches = any(bind.matches_mount(mount) for mount in mounts)
                else:
                    matches = any(
                        mount.get("Type") == "volume"
                        and mount.get("Name") == source
                        and mount.get("Destination") == target
                        and mount.get("RW") is True
                        for mount in mounts
                    )
            else:
                matches = mounts == [] and "com.nexent.workspace" not in labels
            if not matches:
                raise SandboxBackendUnavailableError(
                    "Running SYSTEM sandbox workspace does not match configuration; container preserved. "
                    "Drain active runs and explicitly stop it before recreating."
                )
            _validate_recovered_docker_config(container, config)
            _validate_system_network_mode(container, config)
            _check_managed_docker_network(config, container)

            networks = (container.attrs.get("NetworkSettings") or {}).get("Networks") or {}
            containerized_runtime = _is_containerized_runtime()
            if containerized_runtime and SANDBOX_NETWORK_NAME not in networks:
                raise SandboxBackendUnavailableError("Missing SYSTEM sandbox control network; container preserved")
            if not config.network_disabled and "bridge" not in networks:
                raise SandboxBackendUnavailableError("Running SYSTEM sandbox lacks the requested egress network")

            connection_port = SANDBOX_JUPYTER_PORT if containerized_runtime else _published_sandbox_port(container)
            try:
                tls_client = load_container_tls(container)
            except Exception as exc:
                raise SandboxTLSRecoveryError(
                    "Cannot load the running sandbox's TLS identity; container preserved. "
                    "Drain active runs and explicitly stop it before recreating."
                ) from exc

            selected_host = None
            kernels = None
            for candidate_host in (_sandbox_connection_hosts(container) if containerized_runtime else ["127.0.0.1"]):
                base_url = f"https://{candidate_host}:{connection_port}"
                try:
                    response = tls_client.http.get(f"{base_url}/api/kernels", timeout=3)
                    response.raise_for_status()
                    candidate_kernels = response.json()
                    if isinstance(candidate_kernels, list):
                        selected_host = candidate_host
                        kernels = candidate_kernels
                        break
                except SSLError as exc:
                    raise SandboxTLSRecoveryError(
                        "Running sandbox TLS verification failed; container preserved. "
                        "Drain active runs and explicitly stop it before recreating."
                    ) from exc
                except Exception:
                    continue
            if selected_host is None or kernels is None:
                raise RuntimeError("Jupyter kernel API is unavailable on host or nexent network address")
            recovered = _RecoveredDockerExecutor(
                container,
                logger_,
                selected_host,
                config.extra_kwargs.get("additional_imports", []),
                port=connection_port,
                tls_client=tls_client,
            )
            recovered._nexent_sandbox_config = replace(config, extra_kwargs=dict(config.extra_kwargs))
            recovered._nexent_workspace_identity = workspace_identity
            recovered._close_proxy = _bind_docker_proxy(config, container)
            tls_client = None
            recovered._nexent_kernel_count = len(kernels)
            logger_.info(
                "Recovered persisted Docker sandbox container %s (url=%s, active_kernels=%d)",
                container.short_id,
                recovered.base_url,
                len(kernels),
            )
            return recovered
        except (SandboxTLSMigrationRequired, SandboxTLSRecoveryError, SandboxBackendUnavailableError):
            raise
        except Exception as exc:
            raise SandboxBackendUnavailableError(
                "Cannot verify persisted Docker SYSTEM sandbox; container preserved"
            ) from exc
        finally:
            if tls_client is not None:
                tls_client.close()

    def _remove_stale_docker_containers(self, config: SandboxConfig, logger_: logging.Logger) -> None:
        """Remove only Nexent-owned containers conflicting with the stable system name."""
        try:
            import docker

            client = docker.from_env()
            for container in client.containers.list(all=True, filters={"name": SANDBOX_CONTAINER_NAME}):
                if container.name != SANDBOX_CONTAINER_NAME:
                    continue
                container.reload()
                if container.name == SANDBOX_CONTAINER_NAME and (container.labels or {}).get(
                    "com.nexent.sandbox"
                ) == "runtime":
                    require_tls_container(container)
                    if container.status not in _STOPPED_DOCKER_STATES:
                        raise SandboxBackendUnavailableError("SYSTEM sandbox is not stopped; container preserved")
                    # Docker refuses a non-forced removal if the container restarted after inspect.
                    container.remove()
                    logger_.info("Removed stale persisted sandbox container %s", container.short_id)
        except (SandboxTLSMigrationRequired, SandboxBackendUnavailableError):
            raise
        except Exception as exc:
            raise SandboxBackendUnavailableError("Cannot safely clear the stopped SYSTEM sandbox") from exc

    def _build_session_docker_executor(
        self,
        config: SandboxConfig,
        logger_: logging.Logger,
        container_run_kwargs: dict[str, Any],
    ) -> Any:
        group = self._build_session_docker_group(config, logger_, container_run_kwargs)
        executor = None
        try:
            executor = self._lease_session_docker_kernel(config, logger_, group)
            self._log_session_owner(group.container_executor, logger_)
            return executor
        except BaseException:
            if executor is not None:
                executor.cleanup()
            group.close_if_unused()
            raise

    @staticmethod
    def _log_session_owner(owner, logger_):
        logger_.info(
            "Sandbox CREATED scope=session container_id=%s (url=%s)", owner.container.short_id, owner.base_url,
        )

    def _build_session_docker_group(
        self,
        config: SandboxConfig,
        logger_: logging.Logger,
        container_run_kwargs: dict[str, Any],
        cancellation_scope: RunCancellationScope | None = None,
    ) -> _SessionDockerContainerGroup:
        """Create a SESSION owner and wait for its gateway without creating a kernel."""
        import docker

        workspace_identity = _docker_workspace_identity(config)
        client = docker.from_env()
        run_kwargs = dict(container_run_kwargs)
        _apply_legacy_docker_seccomp_compatibility(client, run_kwargs, logger_)
        container_name = f"{SANDBOX_SESSION_CONTAINER_PREFIX}-{secrets.token_hex(8)}"
        run_kwargs.update({
            "name": container_name,
            "labels": {**run_kwargs.get("labels", {}), "com.nexent.sandbox": "session", TLS_LABEL: TLS_VERSION},
            "command": _kernel_gateway_command(container_name),
            "detach": True,
            # Kernel Gateway needs a network namespace for its HTTP/WebSocket
            # control plane. Its published endpoint remains constrained to host
            # loopback or to the Nexent Docker network.
            "network_disabled": False,
        })
        if config.network_disabled and not config.isolate_docker_session_network:
            logger_.warning(
                "Docker NetworkDisabled cannot be used for the Jupyter control plane; "
                "the session sandbox is reachable only through its local control endpoint. "
                "Enforce outbound restrictions with the deployment network or firewall."
            )

        containerized_runtime = _is_containerized_runtime()
        if containerized_runtime:
            # The runtime's 127.0.0.1 is not the Docker host. Connect directly
            # over the shared Docker network using this container's unique DNS
            # name and do not publish a host port.
            if not config.isolate_docker_session_network:
                _ensure_sandbox_control_network(client)
            run_kwargs.pop("ports", None)
            if config.network_disabled:
                run_kwargs["network"] = SANDBOX_NETWORK_NAME
            else:
                # Docker's default bridge supplies outbound access. The
                # container is attached to the internal control network after
                # creation so the runtime can still reach Jupyter by DNS name.
                run_kwargs.pop("network", None)
            connection_host = container_name
            connection_port = SANDBOX_JUPYTER_PORT
        else:
            # Let Docker allocate an available host port atomically. Selecting a
            # port in Python before container creation would retain a TOCTOU race.
            run_kwargs["ports"] = {
                f"{SANDBOX_JUPYTER_PORT}/tcp": ("127.0.0.1", None)
            }
            connection_host = "127.0.0.1"
            connection_port = 0

        container = None
        session_network = None
        runtime = None
        owner = None
        tls_client = None
        try:
            self._check_system_startup_cancelled(cancellation_scope)
            if config.isolate_docker_session_network:
                session_network = client.networks.create(
                    f"{container_name}-control", driver="bridge", internal=config.network_disabled,
                    labels={"com.nexent.sandbox.session": container_name},
                )
                if containerized_runtime:
                    runtime = client.containers.get(socket.gethostname())
                    session_network.connect(runtime, aliases=["nexent-runtime"])
                    if config.network_proxy is not None:
                        _docker_proxy_run_options(session_network, runtime, run_kwargs)
                run_kwargs["network"] = session_network.name
            self._check_system_startup_cancelled(cancellation_scope)
            container = client.containers.run(config.docker_image, **run_kwargs)
            self._check_system_startup_cancelled(cancellation_scope)
            if containerized_runtime and not (config.network_disabled or config.isolate_docker_session_network):
                _attach_sandbox_to_control_network(
                    client,
                    container,
                    alias=container_name,
                )
            _check_managed_docker_network(config, container)
            _seed_pnpm_offline_store(container)
            container.reload()
            if not containerized_runtime:
                connection_port = _published_sandbox_port(container)

            tls_client = load_container_tls(container, timeout=max(10, config.timeout_seconds))
            deadline = time.monotonic() + max(10, config.timeout_seconds)
            base_url = f"https://{connection_host}:{connection_port}"
            while time.monotonic() < deadline:
                self._check_system_startup_cancelled(cancellation_scope)
                container.reload()
                if container.status not in (None, "created", "running"):
                    raise RuntimeError(
                        f"Session sandbox container stopped before Jupyter was ready "
                        f"(status={container.status})"
                    )
                try:
                    response = tls_client.http.get(f"{base_url}/api/kernels", timeout=1)
                    response.raise_for_status()
                    if isinstance(response.json(), list):
                        break
                except Exception:
                    pass
                time.sleep(0.5)
            else:
                raise RuntimeError(f"Jupyter kernel API did not become ready at {base_url}")

            owner = _RecoveredDockerExecutor(
                container,
                logger_,
                connection_host,
                config.extra_kwargs.get("additional_imports", []),
                port=connection_port,
                tls_client=tls_client,
            )
            tls_client = None
            if session_network is not None:
                owner._session_network = session_network, runtime
                session_network = None
            owner._nexent_sandbox_config = config
            owner._nexent_workspace_identity = workspace_identity
            owner._close_proxy = _bind_docker_proxy(config, container)
            self._check_system_startup_cancelled(cancellation_scope)
            return _SessionDockerContainerGroup(owner)
        except BaseException:
            if tls_client is not None:
                tls_client.close()
            if owner is not None:
                owner.cleanup()
            elif container is not None:
                try:
                    container.remove(force=True)
                except Exception:
                    pass
            if session_network is not None:
                _remove_session_network(session_network, runtime, logger_)
            raise

    def _lease_session_docker_kernel(
        self,
        config: SandboxConfig,
        logger_: logging.Logger,
        container_group: _SessionDockerContainerGroup,
    ) -> Any:
        """Lease an isolated kernel from an agent-tree session container."""
        if config.require_internal_docker_network or config.isolate_docker_session_network:
            self._check_docker_environment_config(container_group.container_executor, config)
            _check_managed_docker_network(config, container_group.container_executor.container)
        if not self._is_alive(container_group.container_executor):
            raise RuntimeError("Shared session sandbox container is not running")
        executor = _SessionDockerExecutor(
            container_group,
            logger_,
            receive_timeout_seconds=config.timeout_seconds,
        )
        try:
            executor.installed_packages = executor.install_packages(
                executor.additional_imports
            )
        except Exception:
            executor.cleanup()
            raise
        executor._nexent_session_container_group = container_group
        return executor

    def _build_system_docker_executor(
        self,
        config: SandboxConfig,
        logger_: logging.Logger,
        container_run_kwargs: dict[str, Any],
        cancellation_scope: Optional[RunCancellationScope] = None,
    ) -> Any:
        """Create a shared Docker sandbox and connect over host or container networking."""
        import docker

        workspace_identity = _docker_workspace_identity(config)
        client = docker.from_env()
        run_kwargs = dict(container_run_kwargs)
        run_kwargs["command"] = _kernel_gateway_command()
        run_kwargs["labels"] = {
            **run_kwargs.get("labels", {}),
            TLS_LABEL: TLS_VERSION,
            _SYSTEM_NETWORK_LABEL: _system_network_mode(config).value,
        }
        _apply_legacy_docker_seccomp_compatibility(client, run_kwargs, logger_)
        containerized_runtime = _is_containerized_runtime()
        if containerized_runtime:
            run_kwargs.pop("ports", None)
            if config.network_proxy is not None:
                network = _ensure_sandbox_control_network(client)
                _docker_proxy_run_options(network, client.containers.get(socket.gethostname()), run_kwargs)
        else:
            run_kwargs["network"] = "bridge"
            run_kwargs["network_disabled"] = False
            run_kwargs["ports"] = {
                f"{SANDBOX_JUPYTER_PORT}/tcp": ("127.0.0.1", None)
            }
            if config.network_disabled:
                logger_.warning(
                    "Native system sandbox uses bridge networking for the Jupyter control endpoint; "
                    "the published port is loopback-only, but outbound network isolation is not enforced"
                )
        run_kwargs["detach"] = True
        logger_.info(
            "Sandbox create requested: scope=system runtime_containerized=%s image=%s "
            "policy_network_disabled=%s network=%s network_mode=%s "
            "docker_network_disabled=%s ports=%s",
            containerized_runtime,
            config.docker_image,
            config.network_disabled,
            run_kwargs.get("network"),
            run_kwargs.get("network_mode"),
            run_kwargs.get("network_disabled", False),
            run_kwargs.get("ports"),
        )
        self._check_system_startup_cancelled(cancellation_scope)
        container = client.containers.run(config.docker_image, **run_kwargs)
        tls_client = None
        try:
            self._check_system_startup_cancelled(cancellation_scope)
            if containerized_runtime and not config.network_disabled:
                _attach_sandbox_to_control_network(
                    client,
                    container,
                    alias=SANDBOX_CONTAINER_NAME,
                )
            _check_managed_docker_network(config, container)
            container.reload()
            host_config = container.attrs.get("HostConfig", {})
            network_settings = container.attrs.get("NetworkSettings", {})
            logger_.info(
                "Sandbox container inspected: scope=system container_id=%s name=%s "
                "network_mode=%s configured_bindings=%s effective_ports=%s networks=%s",
                container.short_id,
                container.name,
                host_config.get("NetworkMode"),
                host_config.get("PortBindings"),
                network_settings.get("Ports"),
                sorted(network_settings.get("Networks", {})),
            )
            _seed_pnpm_offline_store(container)
            connection_port = SANDBOX_JUPYTER_PORT if containerized_runtime else _published_sandbox_port(container)
            tls_client = load_container_tls(
                container, timeout=max(10, config.timeout_seconds),
                check_cancelled=lambda: self._check_system_startup_cancelled(cancellation_scope),
            )
            deadline = time.monotonic() + max(10, config.timeout_seconds)
            selected_host = None
            last_probe_errors: dict[str, str] = {}
            while time.monotonic() < deadline:
                self._check_system_startup_cancelled(cancellation_scope)
                container.reload()
                for candidate_host in (_sandbox_connection_hosts(container) if containerized_runtime else ["127.0.0.1"]):
                    base_url = f"https://{candidate_host}:{connection_port}"
                    try:
                        response = tls_client.http.get(f"{base_url}/api/kernels", timeout=1)
                        response.raise_for_status()
                        if isinstance(response.json(), list):
                            selected_host = candidate_host
                            break
                        last_probe_errors[base_url] = "Kernel API response is not a list"
                    except Exception as exc:
                        last_probe_errors[base_url] = f"{type(exc).__name__}: {exc}"
                        continue
                if selected_host is not None:
                    break
                self._stop_evict.wait(0.5)
            self._check_system_startup_cancelled(cancellation_scope)
            if selected_host is None:
                logger_.error(
                    "Sandbox gateway failed: scope=system container_id=%s "
                    "effective_ports=%s last_probe_errors=%s",
                    container.short_id,
                    container.attrs.get("NetworkSettings", {}).get("Ports"),
                    last_probe_errors,
                )
                raise RuntimeError("Jupyter kernel API did not become ready")
            logger_.info(
                "Sandbox gateway ready: scope=system container_id=%s endpoint=https://%s:%s/api/kernels",
                container.short_id,
                selected_host,
                connection_port,
            )
            executor = _RecoveredDockerExecutor(
                container,
                logger_,
                selected_host,
                config.extra_kwargs.get("additional_imports", []),
                port=connection_port,
                tls_client=tls_client,
            )
            executor._nexent_sandbox_config = replace(config, extra_kwargs=dict(config.extra_kwargs))
            executor._nexent_workspace_identity = workspace_identity
            executor._close_proxy = _bind_docker_proxy(config, container)
            tls_client = None
            logger_.info(
                "Sandbox CREATED scope=system container_id=%s (url=%s, network=%s)",
                container.short_id,
                executor.base_url,
                sorted(network_settings.get("Networks", {})),
            )
            return executor
        except Exception:
            if tls_client is not None:
                tls_client.close()
            try:
                container.remove(force=True)
            except Exception:
                pass
            raise

    def _build_docker_executor(
        self,
        config: SandboxConfig,
        logger_: logging.Logger,
        host_tools_exist: bool = False,
        session_container_group: Optional[_SessionDockerContainerGroup] = None,
        cancellation_scope: Optional[RunCancellationScope] = None,
        *,
        environment_only: bool = False,
    ) -> Any:
        """Construct a Docker executor with Nexent hardening."""
        if config.require_internal_docker_network or config.network_proxy is not None:
            if not _is_containerized_runtime():
                raise SandboxBackendUnavailableError("No verified internal sandbox network is available for the host Runtime")
            if config.failure_policy != "error":
                raise SandboxBackendUnavailableError("Docker offline network policy forbids local fallback")
            if config.network_proxy is not None and config.scope == SandboxScope.SESSION and not config.isolate_docker_session_network:
                raise SandboxBackendUnavailableError("Restricted Docker sessions require a dedicated internal network")
        if (config.require_internal_docker_network or config.isolate_docker_session_network) and _is_containerized_runtime():
            _require_no_runtime_forwarding()
        try:
            from nexent.core.agents.sandbox.compatibility import DockerExecutor
            from nexent.utils.docker_logging import bounded_docker_log_config

            if DockerExecutor is None:
                raise ImportError("DockerExecutor is unavailable")
            log_config = bounded_docker_log_config()
        except ImportError:
            if config.failure_policy == "error" or config.isolate_docker_session_network:
                raise RuntimeError("Docker sandbox FAILED phase=dependency; local fallback is disabled")
            logger_.error(
                "DockerExecutor requires smolagents[docker]. "
                "Install it with: uv pip install 'smolagents[docker]'. "
                "Falling back to LocalPythonExecutor."
            )
            return _wrap_executor(
                _make_local_executor(config.extra_kwargs.get("additional_authorized_imports", [])),
                config,
                logger_,
            )

        network_mode = "host bridge" if host_tools_exist else ("none" if config.network_disabled else "bridge")
        container_run_kwargs = {
            "log_config": log_config,
            "mem_limit": f"{config.memory_limit_mb}m",
            "cpu_period": _DOCKER_CPU_PERIOD,
            "cpu_quota": int(config.cpu_quota * _DOCKER_CPU_PERIOD),
            "network_disabled": (
                config.network_disabled and not host_tools_exist
                if config.scope != SandboxScope.SYSTEM
                else False
            ),
        }
        # Docker Desktop on Windows supplies the Windows host address. Its
        # Linux bridge gateway reaches the VM, which does not serve Runtime callbacks.
        # ExtraHosts is fixed at creation. A SESSION sibling or a later lease on
        # a pre-acquired online SYSTEM owner can be the first to use host tools.
        needs_gateway = host_tools_exist or config.scope == SandboxScope.SESSION or not config.network_disabled
        if (needs_gateway and session_container_group is None
                and not _is_containerized_runtime() and not Path().resolve().drive):
            import docker

            docker_client = docker.from_env()
            container_run_kwargs["extra_hosts"] = {
                "host.docker.internal": _docker_bridge_gateway(docker_client)
            }
        if not config.network_disabled:
            container_environment = dict(container_run_kwargs.get("environment") or {})
            container_environment.update(_ONLINE_PACKAGE_ENV)
            container_run_kwargs["environment"] = container_environment
        mapping = config.docker_workspace()
        if mapping is not None:
            from docker.types import Mount

            if not config.docker_workspace_source:
                Path(mapping.source).mkdir(parents=True, exist_ok=True)
            container_run_kwargs["mounts"] = [Mount(
                source=mapping.source, target=str(mapping.target), type="bind",
            )]
            container_run_kwargs["labels"] = {"com.nexent.workspace": mapping.mount_id}
        elif legacy_workspace := _legacy_docker_workspace(config):
            source, target = legacy_workspace
            if not config.extra_kwargs.get("workspace_volume_name"):
                Path(target).mkdir(parents=True, exist_ok=True)
            container_run_kwargs["volumes"] = {source: {"bind": target, "mode": "rw"}}
        if config.scope == SandboxScope.SYSTEM:
            try:
                import docker

                docker_client = docker.from_env()
                if _is_containerized_runtime():
                    _ensure_sandbox_control_network(docker_client)
                container_run_kwargs.update({
                    "name": SANDBOX_CONTAINER_NAME,
                    "labels": {**container_run_kwargs.get("labels", {}), "com.nexent.sandbox": "runtime"},
                    "command": _kernel_gateway_command(),
                })
                if _is_containerized_runtime() and config.network_disabled:
                    container_run_kwargs["network"] = SANDBOX_NETWORK_NAME
                else:
                    container_run_kwargs.pop("network", None)
            except Exception as exc:
                if config.failure_policy == "error":
                    raise RuntimeError("Docker sandbox FAILED phase=network_setup") from exc
                logger_.warning("Could not prepare Docker network %s: %s", SANDBOX_NETWORK_NAME, exc)

        if (
            host_tools_exist and config.network_disabled and config.scope != SandboxScope.SYSTEM
            and not config.isolate_docker_session_network
        ):
            logger_.warning(
                "Docker network isolation is relaxed to bridge mode so sandbox code can call "
                "token-authenticated Nexent host tools"
            )

        try:
            if config.scope == SandboxScope.SYSTEM:
                executor = self._build_system_docker_executor(
                    config,
                    logger_,
                    container_run_kwargs,
                    cancellation_scope=cancellation_scope,
                )
            elif environment_only:
                return self._build_session_docker_group(config, logger_, container_run_kwargs, cancellation_scope)
            else:
                if session_container_group is None:
                    executor = self._build_session_docker_executor(
                        config,
                        logger_,
                        container_run_kwargs,
                    )
                else:
                    executor = self._lease_session_docker_kernel(
                        config,
                        logger_,
                        session_container_group,
                    )
            if config.scope == SandboxScope.SESSION:
                executor._nexent_sandbox_config = config
                executor._cancellation_scope = cancellation_scope
            executor._nexent_backend = "docker"
            logger_.debug(
                "DockerExecutor created (image=%s, mem=%dm, network=%s)",
                config.docker_image,
                config.memory_limit_mb,
                network_mode,
            )
        except (FuturesCancelledError, SandboxBackendUnavailableError):
            raise
        except Exception as exc:
            if config.failure_policy == "error" or config.isolate_docker_session_network:
                logger_.exception("Docker sandbox FAILED phase=create_or_connect: %s", exc)
                raise RuntimeError("Docker sandbox unavailable; local fallback is disabled") from exc
            logger_.error(
                "DockerExecutor construction failed: %s. "
                "Falling back to LocalPythonExecutor.",
                exc,
            )
            return _wrap_executor(
                _make_local_executor(config.extra_kwargs.get("additional_authorized_imports", [])),
                config,
                logger_,
            )

        if config.scope == SandboxScope.SYSTEM:
            return executor
        try:
            if host_tools_exist:
                executor = _install_host_tool_bridge(
                    executor,
                    logger_,
                    request_timeout_seconds=config.host_tool_timeout_seconds,
                    cancellation_scope=cancellation_scope,
                )
            return _wrap_executor(executor, config, logger_)
        except BaseException:
            try:
                executor.cleanup()
            except Exception:
                logger_.exception("Failed to release the Docker kernel after bridge setup failed")
            raise

    def _build_wasm_executor(
        self, config: SandboxConfig, logger_: logging.Logger
    ) -> Any:
        """Construct a smolagents WasmExecutor."""
        try:
            from nexent.core.agents.sandbox.compatibility import WasmExecutor
        except ImportError:
            logger_.error(
                "WasmExecutor requires smolagents[wasm]. "
                "Install it with: uv pip install 'smolagents[wasm]'. "
                "Falling back to LocalPythonExecutor."
            )
            return _wrap_executor(
                _make_local_executor(config.extra_kwargs.get("additional_authorized_imports", [])),
                config,
                logger_,
            )

        try:
            executor = WasmExecutor(
                additional_imports=config.extra_kwargs.get("additional_imports", []),
                logger=_make_smolagents_logger(logger_),
                timeout=config.timeout_seconds,
            )
            executor._nexent_sandbox_config = config
            executor._nexent_backend = "wasm"
        except Exception as exc:
            logger_.error(
                "WasmExecutor construction failed: %s. "
                "Falling back to LocalPythonExecutor.",
                exc,
            )
            return _wrap_executor(
                _make_local_executor(config.extra_kwargs.get("additional_authorized_imports", [])),
                config,
                logger_,
            )

        return _wrap_executor(executor, config, logger_)

    def _is_alive(self, executor: Any) -> bool:
        """Return True if the underlying container is still running."""
        container = getattr(executor, "container", None)
        if container is None:
            return True  # Local executor — always "alive"
        try:
            container.reload()
            return container.status == "running"
        except Exception:
            return False

    def _destroy_executor(self, executor: Any, logger_: logging.Logger) -> None:
        """Synchronously destroy a single executor."""
        cleanup_executor(executor, logger_, timeout=10.0)

    def _start_evictor(self) -> None:
        """Launch the background idle-eviction thread."""
        def _evict_loop(cancel_event) -> None:
            while (
                not cancel_event.is_set()
                and not self._stop_evict.wait(timeout=self._idle_ttl_seconds / 2)
            ):
                self._evict_idle(logger)
                self._clean_stale(logger)

        manager = _get_sandbox_thread_manager()
        self._evict_execution = manager.register_service(
            ManagedThreadSpec(
                task_name="sandbox-pool-evictor",
                owner="runtime",
                lane="background-service",
                close_hook=self._stop_evict.set,
            ),
            _evict_loop,
        )
        manager.start_service(self._evict_execution.execution_id)
        self._evict_thread = self._evict_execution.thread_ref()

    def _evict_idle(self, logger_: logging.Logger) -> None:
        """Remove containers idle for longer than idle_ttl_seconds."""
        deadline = _now() - self._idle_ttl_seconds
        with self._lock:
            for image, pool in list(self._pools.items()):
                survivors = []
                for ex in pool:
                    if self._last_touch.get(id(ex), 0) < deadline:
                        self._destroy_executor(ex, logger_)
                        logger_.debug("Evicted idle sandbox (image=%s)", image)
                    else:
                        survivors.append(ex)
                self._pools[image] = survivors

    def _clean_stale(self, logger_: logging.Logger) -> None:
        """Remove dead containers from all pools."""
        self._reconcile_executions()
        with self._lock:
            for image, pool in list(self._pools.items()):
                survivors = []
                for ex in pool:
                    if self._is_alive(ex):
                        survivors.append(ex)
                    else:
                        self._destroy_executor(ex, logger_)
                        logger_.debug("Removed stale sandbox from pool (image=%s)", image)
                self._pools[image] = survivors


def _wrap_executor(executor: Any, config: SandboxConfig, logger_: logging.Logger) -> Any:
    """Apply shell guard and diagnostic wrapper to an executor (except LOCAL)."""
    if config.level == SandboxLevel.LOCAL:
        return executor
    if getattr(type(executor), "_nexent_kernel_lease", False):
        executor._nexent_shell_policy = config.shell_policy
        executor._nexent_allow_package_installs = not config.network_disabled
        executor._nexent_online_user_site = not config.network_disabled
        return executor
    executor = _install_shell_guard(
        executor,
        config.shell_policy,
        logger_,
        allow_package_installs=not config.network_disabled,
    )
    if config.level == SandboxLevel.DOCKER and not config.network_disabled:
        executor = _install_online_user_site(executor)
    executor = _wrap_with_diagnostics(executor, logger_)
    return executor


def _now() -> float:
    import time
    return time.time()


# ----------------------------------------------------------------------
# Legacy factory (backwards-compatible entry point from sandbox-design.md §7)
# ----------------------------------------------------------------------


def build_python_executor(
    config: SandboxConfig,
    logger_: logging.Logger,
    worker_agents_exist: bool = False,
    host_tools_exist: bool = False,
    session_container_group: Optional[_SessionDockerContainerGroup] = None,
    cancellation_scope: Optional[RunCancellationScope] = None,
    *,
    session: SandboxSession | None = None,
    check_policy: Callable[[Any], SandboxWorkspace | None] | None = None,
) -> Any:
    """Build a Python executor from trusted sandbox configuration.

    Both Agent cores acquire executors here. The local initialization phase
    measures allocation through readiness in SandboxPoolManager.

    Args:
        config: sandbox configuration.
        logger_: logger instance.
        worker_agents_exist: Deprecated compatibility flag; worker orchestration
            is proxied to the Runtime process.
        host_tools_exist: Whether Python needs the existing host callback bridge.
        session_container_group: Legacy internal Docker SESSION container group.
        cancellation_scope: Run cancellation checked during startup and execution.
        session: Shared trusted Docker SESSION holder for Python and direct
            execution. Acquiring through it never falls back to local execution.
        check_policy: Optional verifier for a shared session or a pinned SYSTEM environment.
    """
    from nexent.monitor.phase_capture import trace_phase

    if check_policy is None:
        check_policy = config.task_verifier
    with trace_phase(
        "agent.sandbox.initialize",
        input_value={"level": config.level.value, "scope": config.scope.value},
    ) as phase:
        logger_.info(
            "Sandbox requested_backend=%s scope=%s workspace_mode=%s failure_policy=%s image=%s",
            config.level.value, config.scope.value, config.workspace_mode, config.failure_policy, config.docker_image,
        )
        if config.level == SandboxLevel.KUBERNETES:
            if config.runtime_backend is None:
                raise SandboxBackendUnavailableError('Kubernetes sandbox execution requires the T02 trusted Runtime backend')
            if (config.scope != SandboxScope.SYSTEM or not isinstance(config.owner, SandboxOwner)
                    or not isinstance(config.system_profile, SystemSandboxProfile)):
                raise ValueError('Kubernetes execution requires a trusted SYSTEM owner/profile')
            config.system_profile.validate_config(config)
        if session is not None and (
            config.level != SandboxLevel.DOCKER or config.scope != SandboxScope.SESSION
            or session_container_group is not None
        ):
            raise ValueError("A shared session requires Docker SESSION without a legacy container group")
        if check_policy is not None and session is None and (
            config.scope != SandboxScope.SYSTEM or session_container_group is not None
            or config.level not in (SandboxLevel.DOCKER, SandboxLevel.KUBERNETES)
        ):
            raise ValueError("The kernel policy verifier requires a trusted SYSTEM or shared Docker session")

        pool = SandboxPoolManager.get_instance()
        if session is not None or check_policy is not None:
            strict_config = replace(config, failure_policy="error")
            with pool.acquire_environment(
                strict_config, logger_, session=session, cancellation_scope=cancellation_scope,
                check_policy=check_policy, host_tools_exist=host_tools_exist,
            ) as environment, _launch_task_kernel(strict_config, environment, logger_, host_tools_exist):
                if session is not None:
                    executor = pool.acquire(
                        strict_config, logger_, host_tools_exist,
                        session_container_group=environment.session_container_group,
                        cancellation_scope=cancellation_scope,
                    )
                else:
                    acquire_kernel = (
                        pool._acquire_kubernetes_kernel if config.level == SandboxLevel.KUBERNETES
                        else pool._acquire_shared_docker_kernel
                    )
                    executor = acquire_kernel(
                        strict_config, logger_, host_tools_exist, cancellation_scope, environment=environment,
                    )
                try:
                    if session is not None and config.task_state is not None:
                        # A SESSION container can still bind the shared workspace tree.
                        executor._task_network_enabled = config.network_disabled is False
                        executor._confine_task(environment.task_workspace)
                        executor._task_state = config.task_state
                        executor._validate_task = environment._validate
                    environment.connection  # Confirm generation and policy before handing out the kernel.
                except BaseException:
                    pool.release_immediate(executor, logger_)
                    raise
        else:
            options = {}
            if config.scope == SandboxScope.SESSION and session_container_group is not None:
                options["session_container_group"] = session_container_group
            executor = pool.acquire(
                config, logger_, host_tools_exist, cancellation_scope=cancellation_scope, **options,
            )
        backend = getattr(executor, "_nexent_backend", "unknown")
        phase.set_output({"backend": backend, "fallback": backend == "local" and config.level != SandboxLevel.LOCAL})
        return executor


def release_python_executor(executor: Any, logger_: logging.Logger) -> None:
    """
    Return an executor to its pool (or destroy it for SESSION scope).

    Call this in the ``finally`` block of ``agent_run_with_observer``::

        finally:
            from .sandbox import release_python_executor, _sync_outputs_to_minio
            executor = getattr(self.agent, "python_executor", None)
            scope = getattr(self, "_sandbox_scope", None)

            if executor is not None and scope is not None and scope != "session":
                # sync outputs before destroying
                ...

            release_python_executor(executor, self.logger)
            if hasattr(self.agent, "python_executor"):
                self.agent.python_executor = None
    """
    if executor is None:
        return
    pool = SandboxPoolManager.get_instance()
    pool.release(executor, logger_)


__all__ = ['Any', 'BaseHTTPRequestHandler', 'Context', 'Enum', 'FuturesCancelledError', 'FuturesTimeoutError',
 'IntEnum', 'ManagedTaskSpec', 'ManagedThreadSpec', 'Optional', 'Path', 'RunCancellationScope',
 'SANDBOX_CONTAINER_NAME', 'SANDBOX_JUPYTER_PORT', 'SANDBOX_NETWORK_NAME', 'SANDBOX_PNPM_STORE_PATH',
 'SANDBOX_PNPM_STORE_SOURCE', 'SANDBOX_SESSION_CONTAINER_PREFIX', 'SandboxConfig', 'SandboxLevel',
 'SandboxPoolManager', 'SandboxScope', 'SandboxSkillScriptRunner', 'SandboxTLSClient',
 'SandboxTLSMigrationRequired', 'SandboxTLSRecoveryError', 'SandboxWorkspace', 'ShellPolicy',
 'SimpleNamespace', 'TLS_BOOTSTRAP', 'TLS_CERTIFICATE', 'TLS_DIRECTORY', 'TLS_LABEL', 'TLS_VERSION',
 'ThreadingHTTPServer', 'ast', 'base64', 'build_python_executor', 'cleanup_executor', 'closing',
 'contextmanager', 'copy_context', 'dataclass', 'field', 'get_current_thread_manager',
 'get_default_thread_manager', 'hashlib', 'hmac', 'io', 'ipaddress', 'json', 'load_container_tls',
 'logger', 'logging', 'mimetypes', 're', 'release_python_executor', 'require_tls_container', 'secrets',
 'shlex', 'socket', 'tarfile', 'threading', 'time', 'urlsplit', 'validate_container_root', '_LogLevel',
 '_AgentLoggerAdapter', '_make_smolagents_logger', '_make_code_output', '_make_local_executor']
