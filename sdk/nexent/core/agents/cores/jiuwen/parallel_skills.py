# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Execute one parallel Skill call in a private copy of the Docker run workspace."""

import hashlib
import json
import os
import shlex
import shutil
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from uuid import uuid4

from nexent.core.agents.resources.provider import AgentResources
from nexent.core.agents.resources.workspace import _WORKSPACE_UPLOAD_EXCLUDED_DIRS
from nexent.core.agents.sandbox.execution import SandboxSkillScriptRunner
from nexent.core.concurrency.cancellation import RunTerminated
from nexent.core.tools.upload_to_s3_tool import _open_upload_file


def _workspace_files(root):
    for directory, subdirectories, names in os.walk(root):
        subdirectories[:] = [name for name in subdirectories if name not in _WORKSPACE_UPLOAD_EXCLUDED_DIRS
                             and name != "skills"]
        for name in (*subdirectories, *names):
            path = Path(directory) / name
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise ValueError("Parallel Skill workspaces require regular files and directories")
        for name in names:
            yield Path(directory) / name


def _with_workspace(config, workspace, run_id):
    return config.model_copy(update={
        "params": {**(config.params or {}), "workspace_path": str(workspace)},
        "metadata": {**(config.metadata or {}), "run_id": run_id},
    })


def _script_params(params, parent_root, workspace):
    if not params:
        return params
    arguments = shlex.split(params)
    for index, argument in enumerate(arguments):
        flag, separator, value = argument.partition("=") if argument.startswith("-") else ("", "", argument)
        if value == parent_root or value.startswith(parent_root.rstrip("/") + "/"):
            arguments[index] = f"{flag}{separator}{workspace}{value[len(parent_root):]}"
    return shlex.join(arguments)


class ParallelSkillScripts:
    """Preserve the parent's inputs and publish only files changed by this invocation."""

    def __init__(self, resources, executor, script_config, upload_config):
        self.resources = resources
        self.executor = executor
        self.script_config = script_config
        self.upload_config = upload_config
        self._snapshot_lock = Lock()

    def __call__(self, scope, **arguments):
        parent = self.resources
        sandbox = parent.sandbox_config
        parent_workspace = Path(parent.workspace_path).resolve(strict=True)
        run_id = uuid4().hex
        workspace = parent_workspace.parent / run_id
        resources = AgentResources(
            parent.observer, [], scope.stop_event, cancellation_scope=scope, sandbox_config=sandbox,
            user_id=parent.user_id, tenant_id=parent.tenant_id,
            workspace_path=str(workspace), workspace_run_id=run_id,
        )
        container = self.executor.container
        resources.agent = SimpleNamespace(python_executor=self.executor, tools={})
        runner = SandboxSkillScriptRunner(
            self.executor, timeout_seconds=int(sandbox.timeout_seconds), workspace_path=str(workspace),
            workspace_mapping=resources.workspace_mapping, network_enabled=not sandbox.network_disabled,
        )
        tool = resources.create_tool(_with_workspace(self.script_config, workspace, run_id))
        uploader = resources.create_tool(_with_workspace(self.upload_config, workspace, run_id))
        resources.agent.tools["upload_to_s3"] = uploader
        initial = {}
        changed = set()
        declared_uploads = []

        def check_cancelled():
            if scope.cancelled:
                raise RunTerminated("Parallel Skill call was cancelled")

        def after_script(_result):
            check_cancelled()
            resources._pull_file_workspace_from_sandbox(strict=True)
            for path in _workspace_files(workspace):
                relative = path.relative_to(workspace)
                if relative.parts[0] == "inputs":
                    continue
                with _open_upload_file(path, workspace) as stream:
                    if initial.get(relative) != hashlib.file_digest(stream, "sha256").digest():
                        changed.add(str(path))
                        continue
                resources._workspace_uploaded_paths.add(os.path.normcase(str(path)))

        tool.bind_execution_backend(runner, on_complete=after_script)
        if tool.artifact_uploader is not None:
            def upload_declared(artifacts):
                check_cancelled()
                uploads = resources._upload_skill_artifacts(
                    [artifact for artifact in artifacts if artifact.get("absolute_path") in changed]
                )
                declared_uploads.extend(uploads)
                return uploads

            tool.artifact_uploader = upload_declared
        workspace.mkdir()
        try:
            (workspace / "inputs").mkdir()
            (workspace / "outputs").mkdir()
            with self._snapshot_lock:
                check_cancelled()
                parent._pull_file_workspace_from_sandbox(strict=True)
                for path in _workspace_files(parent_workspace):
                    relative = path.relative_to(parent_workspace)
                    target = workspace / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with _open_upload_file(path, parent_workspace) as source, target.open("xb") as output:
                        shutil.copyfileobj(source, output)
                    if relative.parts[0] != "inputs":
                        with target.open("rb") as snapshot:
                            initial[relative] = hashlib.file_digest(snapshot, "sha256").digest()
            resources._push_file_workspace_to_sandbox([container])
            check_cancelled()
            if parent.workspace_mapping is not None:
                parent_path = str(parent.workspace_mapping.container_root)
                child_path = str(resources.workspace_mapping.container_root)
            else:
                parent_path, child_path = str(parent_workspace), str(workspace)
            if arguments.get("params"):
                arguments["params"] = _script_params(arguments["params"], parent_path, child_path)
            result = tool.execute(**arguments, raise_execution_errors=True)
            check_cancelled()
            # The script workspace was already synchronized before inspecting its outputs.
            resources.agent.python_executor = None
            resources._finalize_file_workspace()
            uploads = [*declared_uploads, *resources._workspace_uploads]
            if uploads:
                payload = tool._parse_result_payload(result) or {"output": result}
                payload["artifacts"] = [
                    {key: file[key] for key in ("object_name", "name", "size", "url", "mime_type")} for file in uploads
                ]
                return json.dumps(payload, ensure_ascii=False)
            return result
        finally:
            runner.cleanup()
            resources._cleanup_file_workspace(containers=[container])
