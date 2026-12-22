# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Agent-visible entry points for isolated workspace operations."""

import json

from smolagents.tools import Tool

from nexent.core.agents.sandbox.command_execution import execute_command
from nexent.core.agents.sandbox.commands import CommandContext
from nexent.core.agents.sandbox.tool_policy import commands_enabled, mutations_enabled
from nexent.core.utils.observer import ProcessType


class RunSandboxCommandTool(Tool):
    name = "run_sandbox_command"
    description = (
        "Read files in the current sandbox workspace using ls, head, tail, cat, grep (fixed text) or wc. "
        "Pass arguments separately with paths relative to inputs, outputs, tmp or authorized skills. "
        "No shell syntax. Returns JSON with status, exit code and bounded output. "
        "Respect the user's attempt limit. Denied attempts count. Never retry denied or unknown operations."
    )
    inputs = {
        "command": {"type": "string", "description": "One of ls, head, tail, cat, grep, wc."},
        "args": {"type": "array", "items": {"type": "string"},
                 "description": "Individual options and operands, for example ['-n', '3', 'inputs/data.txt']."},
    }
    output_type = "string"

    def __init__(self, info, registration):
        if (not commands_enabled(info) or registration.name != self.name
                or registration not in info.agent_config.tools):
            raise PermissionError("Sandbox command tool is not authorized")
        self._info = info
        super().__init__()

    def _execute(self, command, args, **kwargs):
        info = self._info
        observer = info.observer
        call_id = observer.current_tool_call_id
        receipts = []

        def authorize(owner, operation):
            return (not info.stop_event.is_set() and commands_enabled(info)
                    and (not operation.mutating or mutations_enabled(info)))

        context = CommandContext(info.sandbox_config, authorize, info.cancellation_scope, info._sandbox_run_session)
        result = execute_command(context, command, args, timeout_seconds=info.tool_call_timeout_seconds,
                                 call_id=call_id, on_receipt=receipts.append, **kwargs)
        if call_id and receipts:
            receipt = receipts[0]
            details = {"phase": receipt.phase, "status": result["status"]}
            if receipt.instance:
                details.update(level=receipt.level, scope=receipt.scope, instance=receipt.instance,
                               elapsed_ms=receipt.elapsed_ms, exit_code=receipt.exit_code)
                if result["status"] == "success":
                    details.update(command=command, method=receipt.method)
                if "mutation" in result:
                    details["mutation"] = result["mutation"]
            observer.add_message(info.agent_config.name, ProcessType.SANDBOX_EXECUTION,
                                 json.dumps(details, separators=(",", ":")), tool_call_id=call_id)
        return json.dumps(result, ensure_ascii=False, separators=(",", ":"))

    def forward(self, command: str, args: list[str]) -> str:
        return self._execute(command, args)


class RunWritableSandboxCommandTool(RunSandboxCommandTool):
    description = (
        RunSandboxCommandTool.description +
        " Also create directories with mkdir [-p], create empty files with touch, cp or mv without replacement, "
        "rm a file, rmdir an empty directory, or write_file with mode and UTF-8 content (up to 64 KiB). "
        "For appending use write_file with mode='append'. Only outputs/ and tmp/ are writable. "
        "Create only requested files. Do not save helper scripts unless asked. "
        "Never repeat a committed write, even if stdout is empty."
    )
    inputs = {
        **RunSandboxCommandTool.inputs,
        "command": {"type": "string", "description": (
            "ls, head, tail, cat, grep, wc, mkdir, touch, cp, mv, rm, rmdir or write_file."
        )},
        "args": {
            **RunSandboxCommandTool.inputs["args"],
            "description": (
                "Individual options and operands. For write_file pass exactly one path, "
                "e.g. ['outputs/report.txt']. Put the text in content, never in args."
            ),
        },
        "mode": {"type": "string", "nullable": True, "description": "Only for write_file. create, overwrite or append."},
        "content": {"type": "string", "nullable": True, "description": "Only for write_file. Literal UTF-8 text."},
    }

    def forward(self, command: str, args: list[str], content: str | None = None, mode: str | None = None) -> str:
        return self._execute(command, args, content=content, mode=mode)
