# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Linux filesystem and TCP policy for the shared task bootstrap."""

from __future__ import annotations

import ctypes
import os
import re
import sys
from contextlib import ExitStack
from pathlib import PurePosixPath


MOUNT = PurePosixPath("/mnt/nexent/workdir")
# Linux x86-64 and arm64 use the same syscall numbers and structure layout.
_OPENAT2 = 437
_CREATE_RULESET, _ADD_RULE, _RESTRICT_SELF = 444, 445, 446
_READ_FILE, _READ_DIR = 1 << 2, 1 << 3
_WRITE_FILE, _REMOVE_DIR, _REMOVE_FILE = 1 << 1, 1 << 4, 1 << 5
_MAKE_DIR, _MAKE_REG, _REFER = 1 << 7, 1 << 8, 1 << 13
_EXECUTE, _TRUNCATE = 1, 1 << 14
_NO_XDEV, _NO_SYMLINKS, _BENEATH = 0x01, 0x04, 0x08
_PR_SET_NO_NEW_PRIVS, _PR_SET_DUMPABLE = 38, 4


class _OpenHow(ctypes.Structure):
    _fields_ = [("flags", ctypes.c_uint64), ("mode", ctypes.c_uint64), ("resolve", ctypes.c_uint64)]


class _PathBeneath(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("access", ctypes.c_uint64), ("fd", ctypes.c_int32)]


def _checked(result: int) -> int:
    if result < 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    return result


def _syscall(number, *args):
    return _checked(ctypes.CDLL(None, use_errno=True).syscall(number, *args))


def check_support(uid: int, abi: int) -> None:
    if uid <= 0 or abi < 3:
        raise PermissionError("Non-root execution and Landlock ABI 3 required")


def check_identity() -> int:
    if sys.platform != "linux" or os.uname().machine not in ("x86_64", "aarch64"):
        raise PermissionError("Unsupported platform")
    if len(set(os.getresuid())) != 1 or os.geteuid() == 0:
        raise PermissionError("Invalid execution identity")
    libc = ctypes.CDLL(None, use_errno=True)
    _checked(libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0))
    _checked(libc.prctl(_PR_SET_DUMPABLE, 0, 0, 0, 0))
    with open("/proc/self/status", encoding="ascii") as status:
        for line in status:
            if line.startswith(("CapEff:", "CapPrm:")) and int(line.split()[1], 16):
                raise PermissionError("Privileged process")
    abi = _syscall(_CREATE_RULESET, None, 0, 1)
    check_support(os.geteuid(), abi)
    return abi


def run_parts(path, run_id):
    root = PurePosixPath(path)
    parts = root.relative_to(MOUNT).parts
    if (str(root) != path or len(parts) not in (2, 3)
            or not re.fullmatch(r"[0-9a-f]{32}", parts[-1]) or parts[-1] != run_id
            or any(not re.fullmatch(r"[a-zA-Z0-9-][a-zA-Z0-9._-]{0,254}", part) for part in parts[:-1])):
        raise ValueError("Invalid run path")
    return parts


def _pin(parent: int, path: str, *, directory=False) -> int:
    flags = os.O_PATH | os.O_CLOEXEC | (os.O_DIRECTORY if directory else 0)
    how = _OpenHow(flags, 0, _BENEATH | _NO_SYMLINKS | _NO_XDEV)
    return _syscall(_OPENAT2, parent, os.fsencode(path), ctypes.byref(how), ctypes.sizeof(how))


def _protected(fd: int) -> None:
    info = os.fstat(fd)
    if info.st_uid != 0 or info.st_mode & 0o022:
        raise PermissionError("Unprotected workspace ancestor")


def open_run(parts, stack: ExitStack) -> int:
    # Only the mount itself may cross a filesystem boundary.
    how = _OpenHow(os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC, 0, _NO_SYMLINKS)
    parent = _syscall(_OPENAT2, -100, os.fsencode(MOUNT), ctypes.byref(how), ctypes.sizeof(how))
    stack.callback(os.close, parent)
    _protected(parent)
    for part in parts:
        parent = _pin(parent, part, directory=True)
        stack.callback(os.close, parent)
        _protected(parent)
    return parent


def restrict(grants: dict[str, int], abi: int, *, listing: bool, rights=None, tcp_ports=None) -> None:
    # Handle every filesystem right through TRUNCATE, plus IOCTL_DEV since ABI 5.
    fs = (1 << (16 if abi >= 5 else 15)) - 1
    # The single-process Shell needs only filesystem rules. For opaque code,
    # also handle CONNECT_TCP and allow only the existing host callback.
    connect_tcp = 1 << 1
    handled = ctypes.c_uint64(fs) if tcp_ports is None else (ctypes.c_uint64 * 2)(fs, connect_tcp)
    ruleset = _syscall(_CREATE_RULESET, ctypes.byref(handled), ctypes.sizeof(handled), 0)
    try:
        for port in tcp_ports or ():
            rule = (ctypes.c_uint64 * 2)(connect_tcp, port)
            _syscall(_ADD_RULE, ruleset, 2, ctypes.byref(rule), 0)
        if rights is None:
            rights = {fd: _READ_DIR if listing else _READ_FILE for fd in grants.values()}
        for fd, access in rights.items():
            rule = _PathBeneath(access, fd)
            _syscall(_ADD_RULE, ruleset, 1, ctypes.byref(rule), 0)
        _syscall(_RESTRICT_SELF, ruleset, 0)
    finally:
        os.close(ruleset)
