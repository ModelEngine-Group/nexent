# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Conservative admission policy for Jiuwen's native tool scheduler."""

from dataclasses import dataclass
from pathlib import Path
from posixpath import normpath
from urllib.parse import unquote, urlsplit

from nexent.core.agents.sandbox.config import SandboxLevel
from nexent.core.model_service.profiles.resolved_profile import ResolvedModelProfile


READ_ONLY_CLASSES = frozenset({
    "ReadFileTool", "ListDirectoryTool", "KnowledgeBaseSearchTool",
    "ReadSkillMdTool", "ReadSkillConfigTool",
})
FILE_TOOL_CLASSES = frozenset({
    "ReadFileTool", "ListDirectoryTool", "CreateFileTool", "DeleteFileTool", "DownloadFromS3Tool", "UploadToS3Tool",
    "CreateDirectoryTool", "DeleteDirectoryTool",
})
# These system tools are injected during preparation. An eligible child keeps
# them when called alone but must not acquire them in a parallel batch.
SERIAL_SYSTEM_CLASSES = frozenset({
    "DownloadFromS3Tool", "UploadToS3Tool",
})


def is_read_only_tool(config):
    return config.source in {"local", "builtin"} and config.class_name in READ_ONLY_CLASSES


def is_parallel_child(config, models):
    """Only native leaf children with known resource effects can overlap."""
    if (config.agent_core != "jiuwen" or config.response_mode != "chat"
            or config.worker_agents or config.external_a2a_agents):
        return False
    if any(not (
        is_read_only_tool(tool)
        or (tool.source == "builtin" and tool.class_name in SERIAL_SYSTEM_CLASSES)
        or (tool.source in {"local", "builtin"} and tool.class_name == "ParallelExecutorTool"
            and tool.name == "parallel_executor")
    ) for tool in config.tools):
        return False
    bound = config.runtime_model_config or next(
        (model for model in models if model.cite_name == config.model_name), None,
    )
    profile = bound.resolved_profile if bound is not None else None
    return isinstance(profile, ResolvedModelProfile) and profile.capabilities.tools.status == "supported"


def child_parallel_mode(config, run):
    """Preserve Python when the deployed Docker policy can provide an owned workspace and kernel."""
    if not is_parallel_child(config, run.model_config_list):
        return None
    if run.sandbox_config is not None and run.sandbox_config.level == SandboxLevel.DOCKER and run.workspace_path:
        return "sandbox"
    if run.sandbox_config is None or run.sandbox_config.level == SandboxLevel.LOCAL:
        return "read_only"
    return None


@dataclass(frozen=True)
class ResourceAccess:
    """Identify one target the call reads or may change."""

    kind: str
    key: object
    write: bool = False
    shared_execution: bool = False

    def conflicts(self, other):
        if self.kind != other.kind or not (self.write or other.write):
            return False
        if self.kind == "workspace":
            if self.shared_execution and other.shared_execution:
                # Independent scripts and child kernels may overlap in the same run.
                return False
            return self.key.is_relative_to(other.key) or other.key.is_relative_to(self.key)
        return self.key == other.key


def remote_endpoint(url):
    """Group aliases of the same configured HTTP destination, ignoring credentials and queries."""
    try:
        endpoint = urlsplit(url)
        if endpoint.scheme in {"http", "https"} and endpoint.hostname:
            return endpoint.scheme, endpoint.hostname.rstrip("."), endpoint.port or (
                443 if endpoint.scheme == "https" else 80
            ), normpath(unquote(endpoint.path) or "/")
    except (AttributeError, TypeError, ValueError):
        pass
    return None


def workspace_access(path, *, write=False, shared_execution=False):
    return ResourceAccess("workspace", Path(path).resolve(), write, shared_execution)


def file_accesses(class_name, tool, arguments, resources):
    """Resolve targets using the authorized tool's own path and storage rules."""
    if class_name == "ListDirectoryTool":
        return (workspace_access(tool._validate_path(arguments.get("directory_path", "."))),)
    if class_name in {"CreateDirectoryTool", "DeleteDirectoryTool"}:
        return (workspace_access(tool._validate_path(arguments["directory_path"]), write=True),)
    if class_name == "DownloadFromS3Tool":
        # Archive exports and Kubernetes sealing operate on the entire workspace.
        if (getattr(resources.sandbox_config, "level", None) == SandboxLevel.KUBERNETES
                or (resources._sandbox_containers() and not resources._uses_shared_file_workspace())):
            return None
        bucket, key = tool._parse_s3_path(arguments["s3_path"])
        path = tool._resolve_local_path(key, arguments.get("local_filename"))
        return (workspace_access(path, write=True),
                ResourceAccess("s3", (bucket or tool.minio_client.default_bucket or "default", key)))
    if class_name == "UploadToS3Tool":
        paths = [Path(path) for path in tool._upload_path_candidates(arguments["file_path"])]
        source = next((path for path in paths if path.is_file()), None)
        if source is None:
            # A miss can trigger a pull that changes other files in the workspace.
            return None
        key = tool._build_s3_key(arguments.get("target_filename") or source.name)
        return (*(workspace_access(path) for path in paths),
                ResourceAccess("s3", (tool.minio_client.default_bucket or "default", key), write=True))
    return (workspace_access(tool._validate_path(arguments["file_path"]), write=class_name != "ReadFileTool"),)
