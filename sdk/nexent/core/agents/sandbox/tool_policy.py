# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Bind published tool access to the original Runtime task without owning a sandbox."""

from dataclasses import dataclass
from enum import Enum
from typing import Callable

from nexent.core.agents.sandbox.config import ShellPolicy


def command_network_is_offline(config):
    # Restricted networking disables direct access but still supplies a proxy.
    return config.network_disabled is True and getattr(config, "network_proxy", None) is None


class ShellAccess(Enum):
    READ = "read"
    WRITE = "write"
    PYTHON = "python"


@dataclass(frozen=True)
class CommandAccess:
    access: ShellAccess
    verify: Callable
    workspace_path: str

    @property
    def writable(self):
        return self.access in (ShellAccess.WRITE, ShellAccess.PYTHON)

    @property
    def allows_python(self):
        return self.access is ShellAccess.PYTHON

    def active(self, info):
        config = info.sandbox_config
        tools = [tool for tool in info.agent_config.tools if tool.name == "run_sandbox_command"]
        return (info._sandbox_commands is self and info.run_role == "root"
                and config.task_state is not None and config.task_state.root is info
                and callable(config.task_verifier) and config.shell_policy == ShellPolicy.RESTRICTED
                and config.failure_policy == "error" and command_network_is_offline(config)
                and len(tools) == 1 and tools[0].source == "builtin"
                and tools[0].class_name == "RunSandboxCommandTool" and not tools[0].params and not tools[0].metadata
                and self.verify(info) is True)


def commands_enabled(info):
    binding = getattr(info, "_sandbox_commands", None)
    return isinstance(binding, CommandAccess) and binding.active(info)


def bound_access(info):
    if getattr(info, "_sandbox_commands", None) is None:
        return None
    if not commands_enabled(info):
        raise PermissionError("Published command authority changed")
    return info._sandbox_commands.access


def mutations_enabled(info):
    return (commands_enabled(info) and info._sandbox_commands.writable and info.parallel_child_mode != "read_only"
            and (info.agent_config.sandbox_policy or {}).get("shell_write_enabled") is True)
