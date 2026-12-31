# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Shared, dependency-free grammar used by the SDK and isolated image launcher."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath


READ_ONLY = frozenset({"inputs", "skills", ".skills"})
WRITABLE = frozenset({"tmp", "outputs"})


def authorize_path(value: str, *, write: bool) -> PurePosixPath:
    """Authorize a lexical operand. The launcher must still verify the opened object."""
    if (not isinstance(value, str) or not value or len(value) > 4095 or len(value.encode()) > 4095
            or any(not char.isprintable() or char in "\\:*?[]|;&<>$`" for char in value)):
        raise PermissionError("Invalid sandbox path")
    parts = value.split("/")
    if any(part in ("", ".", "..") or len(part.encode()) > 255 for part in parts):
        raise PermissionError("Noncanonical sandbox path")
    if parts[0] not in READ_ONLY | WRITABLE:
        raise PermissionError("Unassigned sandbox path")
    if write and (parts[0] not in WRITABLE or len(parts) == 1):
        raise PermissionError("Protected sandbox path")
    return PurePosixPath(value)


VERSION = 3
NATIVE = {name: "/usr/bin/" + name for name in ("head", "tail", "cat", "grep", "wc")}
OUTPUT_LIMIT = 64 * 1024
MAX_FILES = 16
MAX_COUNT = 10_000
MAX_PATTERN_BYTES = 1024
MAX_CONTENT_BYTES = 64 * 1024
MAX_ARGUMENT_BYTES = 8192

_READ_OPTIONS = {
    "ls": {"-l", "-a"},
    "head": {"-n"},
    "tail": {"-n"},
    "cat": {"-n"},
    "grep": {"-F", "-i", "-n", "-m"},
    "wc": {"-l", "-w", "-c"},
}
_CHANGE_OPTIONS = {
    "mkdir": {"-p"}, "touch": set(), "cp": set(), "mv": set(),
    "rm": set(), "rmdir": set(), "write_file": set(),
}
_COUNT_OPTIONS = {("head", "-n"), ("tail", "-n"), ("grep", "-m")}


@dataclass(frozen=True)
class SandboxCommand:
    command: str
    options: tuple[str, ...]
    paths: tuple[str, ...]
    pattern: str | None = field(default=None, repr=False)
    mode: str | None = None
    content: str | None = field(default=None, repr=False)

    @property
    def mutating(self) -> bool:
        return self.command in _CHANGE_OPTIONS

    @property
    def method(self) -> str:
        return "native" if self.command in NATIVE else "controlled"

    def native_argv(self, path: str) -> list[str]:
        """Read stdin only. The label is display text, never a file operand."""
        argv = [NATIVE[self.command], *self.options]
        if self.command == "grep":
            if len(self.paths) > 1:
                argv.extend(["-H", "--label=" + path])
            argv.extend(["--", self.pattern])
        return argv

    @property
    def argv(self) -> tuple[str, ...] | None:
        """Only read operations have argv. Mutations require descriptor-based operations."""
        if self.mutating:
            return None
        pattern = () if self.pattern is None else (self.pattern,)
        return (self.command, *self.options, "--", *pattern, *self.paths)

    def succeeded(self, exit_code: int) -> bool:
        return type(exit_code) is int and (exit_code == 0 or (self.command == "grep" and exit_code == 1))


def _options(command: str, args: list[str]) -> tuple[tuple[str, ...], list[str]]:
    allowed = _READ_OPTIONS.get(command, _CHANGE_OPTIONS.get(command))
    if allowed is None:
        raise ValueError("Unsupported sandbox command")
    options = []
    index = 0
    while index < len(args) and args[index].startswith("-"):
        flag = args[index]
        index += 1
        if flag == "--":
            break
        if flag not in allowed or flag in options:
            raise ValueError("Unsupported or duplicate command option")
        options.append(flag)
        if (command, flag) in _COUNT_OPTIONS:
            if index == len(args) or not re.fullmatch(r"[1-9][0-9]{0,4}", args[index]) or int(args[index]) > MAX_COUNT:
                raise ValueError("Invalid command count")
            options.append(args[index])
            index += 1
    if command == "grep" and "-F" not in options:
        options.insert(0, "-F")
    return tuple(options), args[index:]


def prepare_command(command: str, args: list[str], *, content: str | None = None,
                    mode: str | None = None) -> SandboxCommand:
    """Validate before acquiring a sandbox. Accept no shell text, target, cwd or environment."""
    if not isinstance(command, str) or not isinstance(args, list) or len(args) > MAX_FILES + 7:
        raise ValueError("Invalid sandbox command")
    if (any(not isinstance(arg, str) or len(arg) > MAX_ARGUMENT_BYTES for arg in args)
            or sum(len(arg.encode()) + 1 for arg in args) > MAX_ARGUMENT_BYTES):
        raise ValueError("Invalid sandbox arguments")
    options, paths = _options(command, args)
    pattern = None
    if command == "grep":
        if not paths or not paths[0] or not paths[0].isprintable() or len(paths[0].encode()) > MAX_PATTERN_BYTES:
            raise ValueError("Expected one bounded literal grep pattern")
        pattern, paths = paths[0], paths[1:]
    if command == "write_file":
        if (mode not in ("create", "overwrite", "append") or not isinstance(content, str)
                or len(content) > MAX_CONTENT_BYTES or "\0" in content or len(content.encode()) > MAX_CONTENT_BYTES):
            raise ValueError("Invalid write_file mode or text")
    elif mode is not None or content is not None:
        raise ValueError("Unexpected command content or mode")

    if command in _READ_OPTIONS:
        if not 1 <= len(paths) <= MAX_FILES or "-" in paths:
            raise ValueError("Explicit workspace operands required")
    elif len(paths) != (2 if command in ("cp", "mv") else 1):
        raise ValueError("Unexpected number of mutation operands")
    for index, path in enumerate(paths):
        if path in ("|", "||", "&", "&&", ";", "<", ">", ">>"):
            raise ValueError("Shell operators are not command operands")
        write = command in _CHANGE_OPTIONS and not (command == "cp" and index == 0)
        relative = authorize_path(path, write=write)
        if command != "ls" and len(relative.parts) == 1:
            raise PermissionError("Expected a file below a workspace directory")
    return SandboxCommand(command, options, tuple(paths), pattern, mode, content)
