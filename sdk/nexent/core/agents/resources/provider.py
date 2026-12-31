# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.


from __future__ import annotations

import logging
import os
import re
import time
from collections import deque
from datetime import datetime, timezone
from functools import wraps
from threading import Event, Lock
from typing import Any, Callable, Dict, List

from nexent.core.agents.contracts.config import ModelConfig
from nexent.core.agents.resources.child_owner import SubagentResources
from nexent.core.agents.resources.tools import ToolResources
from nexent.core.agents.resources.workspace import WorkspaceResources
from nexent.core.concurrency.cancellation import RunTerminated
from nexent.core.utils.observer import MessageObserver


logger = logging.getLogger(__name__)


class SandboxExecutionFacts:
    """Bounded per-agent evidence from actual workers, independent of tool payloads."""

    def __init__(self, call_id: Callable[[], str | None] | None = None):
        self._call_id = call_id
        self._lock = Lock()
        self._calls = deque(maxlen=24)

    def bind_runtime_tool(self, tool, config):
        """Time host-side operations without admitting lookalike or remote bindings."""
        if config.source not in {"builtin", "local"} or config.class_name not in {
            "UploadToS3Tool", "DownloadFromS3Tool", "ReadSkillMdTool", "ReadSkillConfigTool",
        }:
            return tool
        from nexent.core.tools.download_from_s3_tool import DownloadFromS3Tool
        from nexent.core.tools.read_skill_config_tool import ReadSkillConfigTool
        from nexent.core.tools.read_skill_md_tool import ReadSkillMdTool
        from nexent.core.tools.upload_to_s3_tool import UploadToS3Tool

        if type(tool) not in (UploadToS3Tool, DownloadFromS3Tool, ReadSkillMdTool, ReadSkillConfigTool):
            return tool
        forward = tool.forward
        name = type(tool).name

        @wraps(forward)
        def timed(*args, **kwargs):
            started = time.time()
            try:
                return forward(*args, **kwargs)
            finally:
                self.record(name, "runtime", started)

        tool.forward = timed
        return tool

    def record(self, name: str, backend: str, started: float) -> None:
        ended = time.time()
        if backend not in ("runtime", "docker", "kubernetes"):
            backend = "unknown"
        call_id = self._call_id() if self._call_id else None
        line = f"{name} actual_backend={backend}"
        if isinstance(call_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,96}", call_id):
            line += f" call_id={call_id}"
        else:
            call_id = None
        if backend == "runtime":
            line += f" runtime_pid={os.getpid()} sandbox_pod=not_used kernel_id=not_used sandbox_pid=not_used"
        elif name == "run_skill_script":
            line += " kernel_id=not_used (separate process)"
        start = datetime.fromtimestamp(started, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        end = datetime.fromtimestamp(ended, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        line += f" start_utc={start} end_utc={end}"
        with self._lock:
            self._calls.append((started, line, call_id))
        logger.info("Tool execution %s", line)

    def call_notes(self) -> dict[str, str]:
        """Return unambiguous associations only, even if a provider repeats an ID."""
        by_id = {}
        with self._lock:
            for _, line, call_id in self._calls:
                if call_id is not None:
                    by_id[call_id] = line if call_id not in by_id else None
        return {key: value for key, value in by_id.items() if value is not None}

    def model_note(self, python_executor, *, attached_call_ids=()) -> str:
        attached_call_ids = set(attached_call_ids)
        with self._lock:
            facts = [line for _, line, call_id in sorted(self._calls, key=lambda row: row[0])
                     if call_id not in attached_call_ids]
        python_backend = getattr(python_executor, "_nexent_backend", None)
        if python_backend in ("docker", "kubernetes"):
            facts.append(f"Python executor actual_backend={python_backend}.")
        if not facts and not attached_call_ids:
            return ""
        return (
            "Verified execution records for this agent. When asked for execution details, "
            "copy actual_backend as the location and start_utc/end_utc as UTC start/end times for each call. "
            "Runtime runs outside the sandbox. Distinguish runtime_pid from sandbox_pid. "
            "Use unknown only for fields missing from both the records and the tool output.\n"
            + "\n".join(facts)
        )


class AgentResources(ToolResources, WorkspaceResources, SubagentResources):
    """Run-local resource state shared by execution-core adapters."""

    def __init__(self, observer: MessageObserver,
                 model_config_list: List[ModelConfig],
                 stop_event: Event,
                 mcp_tool_collection=None,
                 redis_client=None,
                 sandbox_config=None,
                 minio_client=None,
                 conversation_id=None,
                 user_id=None,
                 tenant_id=None,
                 workspace_path=None,
                 workspace_run_id=None,
                 minio_files=None,
                 cancellation_scope=None,
                 user_context=None,
                 tool_fastpath_enabled=True,
                 tool_fastpath_allowed_tools=None, child_invocation_factory=None, runtime_lifecycle=None):
        """
        Initialize the shared run-scoped resources.

        Args:
            observer: MessageObserver instance
            model_config_list: List of model configurations
            stop_event: Threading event for stop control
            mcp_tool_collection: Optional MCP tool collection
            redis_client: Redis client for plan persistence
            sandbox_config: Optional SandboxConfig for sandbox isolation.
                When None, uses LocalPythonExecutor (backwards-compatible).
            minio_client: Optional MinIO client for output file sync.
                Required when sandbox_config.auto_sync_outputs is True.
            conversation_id: Optional conversation id for plan persistence.
            user_id: Optional user id for plan persistence.
            tenant_id: Optional tenant id for file isolation.
            workspace_path: Run-scoped host workspace path.
            workspace_run_id: Opaque run id used to validate cleanup scope.
            minio_files: Authorized files attached to the current request.
            cancellation_scope: Optional run-scoped cancellation registry.
            user_context: Optional caller user context (tenant/user/groups)
                passed through to tools for tool-side authorization.
            tool_fastpath_enabled: Enable restricted local actions before Docker initialization.
            tool_fastpath_allowed_tools: Approved official implementation IDs.
        """
        if not isinstance(observer, MessageObserver):
            raise TypeError("Create Observer Object with MessageObserver")

        self._child_invocation_factory = child_invocation_factory
        self._resources_closed = False
        self.core_run_info = None
        self.observer = observer
        self.model_config_list = model_config_list
        self.stop_event = stop_event
        self._sandbox_skill_cleanup_owner = self
        self.cancellation_scope = cancellation_scope
        self.mcp_tool_collection = mcp_tool_collection
        self.redis_client = redis_client
        self.sandbox_config = sandbox_config
        self.runtime_lifecycle = runtime_lifecycle or getattr(sandbox_config, 'run_lifecycle', None)
        self.tool_fastpath_enabled = tool_fastpath_enabled
        self.tool_fastpath_allowed_tools = tool_fastpath_allowed_tools
        self.minio_client = minio_client
        self.conversation_id = conversation_id
        self.user_id = user_id
        self.tenant_id = tenant_id
        self.workspace_path = workspace_path
        self.workspace_mapping = None
        if sandbox_config is not None and sandbox_config.workspace_mode == "bind" and workspace_path:
            from nexent.core.agents.sandbox.config import SandboxLevel

            if sandbox_config.level in (SandboxLevel.DOCKER, SandboxLevel.KUBERNETES):
                self.workspace_mapping = sandbox_config.bind_workspace().for_run(workspace_path)
        self.workspace_run_id = workspace_run_id
        self.minio_files = list(minio_files or [])
        self.user_context = dict(user_context or {})
        self._workspace_uploads: List[Dict[str, Any]] = []
        self._workspace_uploaded_paths: set[str] = set()
        self._sandbox_executors: List[Any] = []
        self._sandbox_skill_runners: List[Any] = []
        self._owned_sandbox_session = None
        self._sandbox_script_lock = Lock()
        self._sandbox_script_environment = None
        self._sandbox_script_container = None
        self._sandbox_script_runner = None
        self._tool_fastpath_executors: List[Any] = []
        self._subagent_invocations: Dict[Event, Any] = {}
        self._subagent_invocations_lock = Lock()
        self._subagent_invocations_closed = False

        self.agent = None

    def _run_sandbox_session(self, run_info=None, inherited=None):
        from nexent.core.agents.sandbox.config import SandboxLevel, SandboxScope

        config = self.sandbox_config
        if config is None or config.level != SandboxLevel.DOCKER or config.scope != SandboxScope.SESSION:
            return None
        shared = inherited or getattr(run_info, "_sandbox_run_session", None) or self._owned_sandbox_session
        if shared is None:
            from nexent.core.agents.sandbox.run_session import RunSandboxSession

            shared = self._owned_sandbox_session = RunSandboxSession()
            if run_info is not None:
                run_info._sandbox_run_session = shared
        return shared

    def _bind_sandbox_skill_scripts(
        self, tools, *, facts, session=None, parallel=False, host_tools_exist=False, check_cancelled=None,
    ):
        from nexent.core.tools.run_skill_script_tool import RunSkillScriptTool

        check = check_cancelled or self._check_sandbox_cancelled
        state = getattr(self.sandbox_config, "task_state", None)

        def execute(**arguments):
            if state is None:
                return run_script(arguments)
            with state.reserve(write=True):
                result = run_script(arguments)
                after_script(result)
                return result

        def run_script(arguments):
            check()
            runner = self._get_sandbox_script_runner(session, parallel, host_tools_exist)
            started = time.time()
            try:
                result = runner(**arguments, check_cancelled=check)
            except BaseException:
                if state is not None and runner.execution_pending:
                    state.freeze()
                raise
            facts.record("run_skill_script", runner.execution_backend, started)
            return result

        def after_script(_result):
            with self._sandbox_script_lock:
                check()
                self._pull_file_workspace_from_sandbox(strict=True)

        for tool in tools:
            if type(tool) is RunSkillScriptTool:
                tool.bind_execution_backend(execute, on_complete=after_script if state is None else None)

    def _get_sandbox_script_runner(self, session, parallel, host_tools_exist):
        from nexent.core.agents.sandbox.config import SandboxLevel
        from nexent.core.agents.sandbox.execution import SandboxPoolManager, SandboxSkillScriptRunner
        from nexent.core.agents.sandbox_contracts import SandboxBackendUnavailableError

        config = self.sandbox_config
        if (config is None or config.level not in {SandboxLevel.DOCKER, SandboxLevel.KUBERNETES}
                or not self.workspace_path):
            raise SandboxBackendUnavailableError("Skill execution requires an isolated run workspace")
        if config.level == SandboxLevel.KUBERNETES and (self.workspace_mapping is None or config.workspace_access is None):
            raise SandboxBackendUnavailableError("Kubernetes Skill execution requires an authorized workspace")

        with self._sandbox_script_lock:
            self._check_sandbox_cancelled()
            if self._resources_closed:
                raise RunTerminated("Skill execution resources have closed")
            if self._sandbox_script_runner is not None:
                self._sandbox_script_environment.connection
                return self._sandbox_script_runner
            holder = None if session is None else session.hold(
                config, logger, cancellation_scope=self.cancellation_scope, host_tools_exist=host_tools_exist,
            )
            lease = SandboxPoolManager.get_instance().acquire_environment(
                config, logger, session=holder, cancellation_scope=self.cancellation_scope,
                host_tools_exist=host_tools_exist,
            )
            try:
                owner = lease.connection
                container = None
                options = {
                    "timeout_seconds": config.timeout_seconds,
                    "workspace_path": self.workspace_path,
                    "network_enabled": not config.network_disabled,
                    "workspace_mapping": self.workspace_mapping,
                }
                if config.level == SandboxLevel.KUBERNETES:
                    from nexent.core.agents.sandbox_kubernetes_runner import KubernetesSkillScriptRunner

                    self._push_file_workspace_to_sandbox()
                    runner = KubernetesSkillScriptRunner(
                        owner, workspace_access=config.workspace_access, environment_lease=lease,
                        run_lifecycle=self.runtime_lifecycle, **options,
                    )
                else:
                    container = owner.container
                    if not any(item.id == container.id for item in self._sandbox_containers()):
                        self._push_file_workspace_to_sandbox(containers=[container])
                    runner = SandboxSkillScriptRunner(
                        owner, environment_lease=lease, pin_staged_skills=parallel, **options,
                    )
                self._check_sandbox_cancelled()
            except BaseException:
                lease.close()
                raise

            self._sandbox_scope = config.scope.value
            self._sandbox_script_environment = lease
            self._sandbox_script_container = container
            self._sandbox_script_runner = runner
            self._sandbox_skill_runners.append(runner)
            logger.info("Sandbox direct Skill environment acquired scope=%s backend=%s", config.scope.value, config.level.value)
            return runner

    def close(self, *, publish_outputs=True):
        """Drain children before tearing down owned workspace and executors."""
        if self._resources_closed:
            return
        self._close_subagent_invocations()
        info = getattr(self, "core_run_info", None)
        root = getattr(info, "run_role", None) == "root"
        state = getattr(info.sandbox_config, "task_state", None) if root else None
        if state is not None and state.root is info:
            state.close()
            if info._retain_workspace or info.stop_event.is_set():
                publish_outputs = False
            binding = getattr(info, "_sandbox_commands", None)
            if binding is not None and not binding.active(info):
                publish_outputs = False
        if not publish_outputs:
            # A delegation-only parent has no local executor to set its scope.
            scope = getattr(self, "_sandbox_scope", None) or getattr(self.sandbox_config, "scope", None)
            containers = self._sandbox_containers() if scope == "system" else []
            self._cleanup_sandbox()
            self._cleanup_file_workspace(containers=containers)
            self._resources_closed = True
            return
        try:
            self._finalize_file_workspace()
        finally:
            try:
                self._cleanup_file_workspace()
            finally:
                self._cleanup_sandbox()
                self._resources_closed = True
