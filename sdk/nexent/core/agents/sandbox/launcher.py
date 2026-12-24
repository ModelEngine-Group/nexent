# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Linux workspace launcher. Invoke with the image Python in isolated mode."""

from __future__ import annotations

import ctypes
import json
import os
import re
import select
import signal
import stat
import subprocess
import sys
from contextlib import ExitStack
from pathlib import PurePosixPath


if __name__ == "__main__" and not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
    sys.exit(125)
if not __package__:
    sys.path.insert(0, "/usr/local/libexec/nexent")
    from command_spec import MAX_CONTENT_BYTES, NATIVE, OUTPUT_LIMIT, VERSION, prepare_command
else:
    from .command_spec import MAX_CONTENT_BYTES, NATIVE, OUTPUT_LIMIT, VERSION, prepare_command


MOUNT = PurePosixPath("/mnt/nexent/workdir")
FILE_LIMIT = 1024 * 1024
TOTAL_LIMIT = 4 * FILE_LIMIT
ENTRY_LIMIT = 1024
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


def harden_process(*, keep_input=False) -> int:
    abi = check_identity()
    os.environ.clear()
    os.chdir("/")
    for name in os.listdir("/proc/self/fd"):
        fd = int(name)
        if fd > 2:
            os.closerange(fd, fd + 1)
    if not keep_input:
        os.closerange(0, 1)
    return abi


def run_parts(path, run_id):
    root = PurePosixPath(path)
    parts = root.relative_to(MOUNT).parts
    if (str(root) != path or len(parts) not in (2, 3)
            or not re.fullmatch(r"[0-9a-f]{32}", parts[-1]) or parts[-1] != run_id
            or any(not re.fullmatch(r"[a-zA-Z0-9-][a-zA-Z0-9._-]{0,254}", part) for part in parts[:-1])):
        raise ValueError("Invalid run path")
    return parts


def parse_request(payload: str, *, allow_mutations=False):
    if len(payload) > 65536:
        raise ValueError("Request too large")
    request = json.loads(payload)
    if not isinstance(request, dict) or type(request.get("version")) is not int:
        raise ValueError("Invalid command envelope")
    mutation = "size" in request and allow_mutations
    fields = {"version", "root", "run_id", "command", "args"}
    if mutation:
        fields.update({"size", "mode"})
    if set(request) != fields or request["version"] != VERSION:
        raise ValueError("Invalid workspace version")
    parts = run_parts(request["root"], request["run_id"])
    write = request["command"] == "write_file"
    if mutation and (type(request["size"]) is not int or not 0 <= request["size"] <= MAX_CONTENT_BYTES
                     or (not write and request["size"] != 0)):
        raise ValueError("Invalid input size")
    command = prepare_command(request["command"], request["args"], mode=request.get("mode"),
                              content="" if write else None)
    if command.mutating != mutation:
        raise PermissionError("Invalid operation version")
    return parts, command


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


def open_grants(parts, command, stack: ExitStack) -> dict[str, int]:
    parent = open_run(parts, stack)
    grants = {}
    for name in {path.split("/", 1)[0] for path in command.paths}:
        fd = _pin(parent, name, directory=True)
        stack.callback(os.close, fd)
        if name not in ("outputs", "tmp"):
            _protected(fd)
        grants[name] = fd
    return grants


def restrict(grants: dict[str, int], abi: int, *, listing: bool, rights=None, tcp_ports=None) -> None:
    # Handle every filesystem right through TRUNCATE, plus IOCTL_DEV since ABI 5.
    fs = (1 << (16 if abi >= 5 else 15)) - 1
    # The command launcher needs only filesystem rules. For opaque code,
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


def _open_object(grants, path, *, directory=False):
    area, _, relative = path.partition("/")
    pinned = _pin(grants[area], relative or ".", directory=directory)
    try:
        info = os.fstat(pinned)
        if not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            raise PermissionError("Unsafe file type")
        # Reopen the same inode only after validating its type. Never open a device or FIFO for I/O.
        flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK | (os.O_DIRECTORY if directory else 0)
        return os.open(f"/proc/self/fd/{pinned}", flags)
    finally:
        os.close(pinned)


def read_text(grants, path: str, remaining: int) -> bytes:
    limit = min(FILE_LIMIT, remaining)
    with os.fdopen(_open_object(grants, path), "rb") as stream:
        if os.fstat(stream.fileno()).st_size > limit:
            raise ValueError("File too large")
        data = stream.read(limit + 1)
        if len(data) > limit or b"\0" in data:
            raise ValueError("Invalid text input")
        return data


def _listing(grants, path, options):
    fd = _open_object(grants, path, directory=True)
    try:
        rows = []
        with os.scandir(fd) as entries:
            for index, entry in enumerate(entries):
                if index >= ENTRY_LIMIT:
                    raise ValueError("Too many entries")
                if entry.name.startswith(".") and "-a" not in options:
                    continue
                item = _pin(fd, entry.name)
                try:
                    info = os.fstat(item)
                finally:
                    os.close(item)
                if not stat.S_ISDIR(info.st_mode) and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
                    raise PermissionError("Unsafe directory entry")
                if not entry.name.isprintable():
                    raise ValueError("Invalid entry name")
                detail = f"{stat.filemode(info.st_mode)} {info.st_size} " if "-l" in options else ""
                rows.append((entry.name, detail))
        return "".join(detail + name + "\n" for name, detail in sorted(rows))
    finally:
        os.close(fd)


def _program_rights(command, stack):
    """Only the selected ELF, its loader and required shared objects."""
    arch = os.uname().machine
    lib = f"/lib/{arch}-linux-gnu"
    loader = "/lib64/ld-linux-x86-64.so.2" if arch == "x86_64" else "/lib/ld-linux-aarch64.so.1"
    paths = [NATIVE[command.command], loader, lib + "/libc.so.6"]
    if command.command == "grep":
        paths.append(lib + "/libpcre2-8.so.0")
    rights = {}
    for index, path in enumerate(paths):
        try:
            fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
        except FileNotFoundError as exc:
            raise MissingProgram from exc
        stack.callback(os.close, fd)
        _protected(fd)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise PermissionError("Invalid image dependency")
        rights[fd] = _READ_FILE | (_EXECUTE if index < 2 else 0)
    return rights


class MissingProgram(Exception):
    pass


def _native(argv, data, control):
    # The child gets a bounded snapshot, no workspace paths or inherited control FD.
    with os.fdopen(os.memfd_create("input"), "w+b") as source:
        source.write(data)
        source.seek(0)
        with subprocess.Popen(argv, stdin=source, stdout=subprocess.PIPE, close_fds=True,
                              env={"LC_ALL": "C"}) as child:
            output = bytearray()
            try:
                readers = [child.stdout] if control is None else [child.stdout, control]
                while True:
                    ready, _, _ = select.select(readers, [], [])
                    if control in ready:
                        if os.read(control, 1):
                            raise CancelledChange
                        readers.remove(control)
                        continue
                    chunk = os.read(child.stdout.fileno(), OUTPUT_LIMIT)
                    if not chunk:
                        break
                    # Continue draining, even after truncation, to obtain a real exit.
                    output.extend(chunk[:OUTPUT_LIMIT + 1 - len(output)])
                return bytes(output), child.wait()
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()


def read_command(command, grants, *, control=0, abi=None, programs=None):
    name = command.command
    output = bytearray()
    remaining = TOTAL_LIMIT
    files = []
    for path in command.paths:
        if name == "ls":
            row = _listing(grants, path, command.options).encode()
            output.extend(row[:OUTPUT_LIMIT + 1 - len(output)])
            continue
        data = read_text(grants, path, remaining)
        data.decode("utf-8")
        remaining -= len(data)
        files.append((path, data))

    if programs:
        # Stack an image-only policy before exec. No operand access survives.
        restrict({}, abi, listing=False, rights=programs)
    if name == "cat":
        files = [("", b"".join(data for _, data in files))]
    code = int(name == "grep")
    totals = []
    for path, data in files:
        chunk, status = _native(command.native_argv(path), data, control)
        if not command.succeeded(status):
            raise OSError("Native query failed")
        code = min(code, status)
        if name == "wc":
            counts = [int(value) for value in chunk.split()]
            totals = [a + b for a, b in zip(totals or [0] * len(counts), counts, strict=True)]
            chunk = (" ".join(map(str, counts)) + f" {path}\n").encode()
        elif name in ("head", "tail") and len(files) > 1:
            chunk = (b"\n" if output else b"") + f"==> {path} <==\n".encode() + chunk
        output.extend(chunk[:OUTPUT_LIMIT + 1 - len(output)])
    if totals and len(files) > 1:
        output.extend((" ".join(map(str, totals)) + " total\n").encode())
    return output[:OUTPUT_LIMIT].decode("utf-8", errors="ignore"), len(output) > OUTPUT_LIMIT, code


class PartialChange(OSError):
    """One or more changes may have reached storage."""


class UncertainChange(OSError):
    """Publication or cleanup needs an independent check of the original workspace."""


class CancelledChange(Exception):
    """The caller withheld its single publication decision."""


def _read_exact(count):
    result = bytearray()
    while len(result) < count:
        chunk = os.read(0, count - len(result))
        if not chunk:
            raise ValueError("Incomplete input")
        result.extend(chunk)
    return bytes(result)


def _write_all(fd, data):
    remaining = memoryview(data)
    while remaining:
        count = os.write(fd, remaining)
        if count <= 0:
            raise OSError("Incomplete write")
        remaining = remaining[count:]


def _rename_new(source, name, target, destination):
    # Never emulate RENAME_NOREPLACE with a check followed by rename.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    _checked(rename(source, os.fsencode(name), target, os.fsencode(destination), 1))


def _same_object(parent, name, pinned):
    current = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if not os.path.samestat(current, os.fstat(pinned)) or (stat.S_ISREG(current.st_mode) and current.st_nlink != 1):
        raise PermissionError("Target changed")


def _atomic_write(parent, name, data, *, overwrite=False, pinned=None):
    temporary = ".nexent-write-" + os.urandom(16).hex()
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
    committed = False
    try:
        try:
            _write_all(fd, data)
            os.fsync(fd)
            _same_object(parent, temporary, fd)
        finally:
            # Delayed write errors can surface on close. Never publish first.
            os.close(fd)
        if overwrite:
            _same_object(parent, name, pinned)
            os.replace(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
        else:
            _rename_new(parent, temporary, parent, name)
        committed = True
    finally:
        if not committed:
            try:
                os.unlink(temporary, dir_fd=parent)
            except OSError as exc:
                raise UncertainChange from exc


def _append(pinned, data):
    fd = os.open(f"/proc/self/fd/{pinned}", os.O_WRONLY | os.O_APPEND)
    try:
        try:
            if os.fstat(fd).st_size + len(data) > FILE_LIMIT:
                raise ValueError("Append limit")
            _write_all(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError as exc:
        raise PartialChange from exc


def _hold(stack, parent, name, *, directory=False):
    fd = _pin(parent, name, directory=directory)
    stack.callback(os.close, fd)
    if not directory:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise PermissionError("Unsafe object")
    return fd


def _parent(stack, grants, path):
    area, *parents, name = path.split("/")
    fd = grants[area]
    if parents:
        fd = _hold(stack, fd, "/".join(parents), directory=True)
    return fd, name


def _make_parents(stack, directory, names):
    changed = False
    try:
        for name in names:
            try:
                os.mkdir(name, mode=0o700, dir_fd=directory)
                changed = True
            except FileExistsError:
                pass
            directory = _hold(stack, directory, name, directory=True)
    except OSError as exc:
        if changed:
            raise PartialChange from exc
        raise


def _change(stack, grants, command, abi, content):
    """Grant rights only on pinned parents and files. No name is reopened for data I/O."""
    op, paths, mode = command.command, command.paths, command.mode
    rights = {}
    source = pinned = None
    if op == "mkdir" and "-p" in command.options:
        area, *names = paths[0].split("/")
        target = grants[area]
        rights[target] = _MAKE_DIR
    else:
        target, name = _parent(stack, grants, paths[-1])
        if op in ("rm", "rmdir") or mode in ("overwrite", "append"):
            pinned = _hold(stack, target, name, directory=op == "rmdir")
        if op == "mkdir":
            rights[target] = _MAKE_DIR
        elif op in ("rm", "rmdir"):
            rights[target] = _REMOVE_DIR if op == "rmdir" else _REMOVE_FILE
        elif op == "mv":
            origin, old_name = _parent(stack, grants, paths[0])
            source = _hold(stack, origin, old_name)
            rights[origin] = rights[target] = _REMOVE_FILE | _MAKE_REG | _REFER
        elif mode == "append":
            rights[pinned] = _WRITE_FILE
        elif op in ("touch", "cp", "write_file"):
            rights[target] = _WRITE_FILE | _MAKE_REG | _REMOVE_FILE
            if op == "cp":
                origin, old_name = _parent(stack, grants, paths[0])
                source = _hold(stack, origin, old_name)
                rights[source] = _READ_FILE
        else:
            raise PermissionError("Unsupported mutation")

    restrict(grants, abi, listing=False, rights=rights)
    if op == "cp":
        with open(f"/proc/self/fd/{source}", "rb") as stream:
            content = stream.read(FILE_LIMIT + 1)
            if len(content) > FILE_LIMIT:
                raise ValueError("Copy limit")
    # The only control message is the caller's final one-byte decision. No
    # temporary or destination file exists on timeout while waiting for it.
    os.write(1, b"READY\n")
    if os.read(0, 1) != b"1":
        raise CancelledChange
    os.close(0)
    if op == "mkdir":
        if "-p" in command.options:
            _make_parents(stack, target, names)
        else:
            os.mkdir(name, mode=0o700, dir_fd=target)
    elif op in ("rm", "rmdir"):
        _same_object(target, name, pinned)
        remove = os.rmdir if op == "rmdir" else os.unlink
        remove(name, dir_fd=target)
    elif op == "mv":
        _same_object(origin, old_name, source)
        _rename_new(origin, old_name, target, name)
    elif mode == "append":
        _same_object(target, name, pinned)
        _append(pinned, content)
    else:
        _atomic_write(target, name, content, overwrite=mode == "overwrite", pinned=pinned)


def _timeout(*_args):
    raise TimeoutError


def execute(payload):
    parts, command = parse_request(payload, allow_mutations=True)
    abi = harden_process(keep_input=True)
    with ExitStack() as stack:
        grants = open_grants(parts, command, stack)
        if command.mutating:
            data = _read_exact(json.loads(payload)["size"])
            if b"\0" in data:
                raise ValueError("Invalid text")
            data.decode("utf-8")
            _change(stack, grants, command, abi, data)
            try:
                stack.close()
            except OSError as exc:
                raise UncertainChange from exc
            output, truncated, code = "", False, 0
        else:
            listing = command.command == "ls"
            programs = {} if listing else _program_rights(command, stack)
            rights = {fd: _READ_DIR if listing else _READ_FILE for fd in grants.values()}
            restrict(grants, abi, listing=listing, rights={**rights, **programs})
            output, truncated, code = read_command(command, grants, abi=abi, programs=programs)
    return {"version": VERSION, "abi": abi, "method": command.method,
            "stdout": output, "stdout_truncated": truncated}, code


def main():
    if len(sys.argv) != 2:
        return 125
    signal.signal(signal.SIGTERM, _timeout)
    signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(30)
    try:
        result, code = execute(sys.argv[1])
    except MissingProgram:
        return 126
    except CancelledChange:
        return 130
    except UncertainChange:
        return 5
    except PartialChange:
        return 4
    except TimeoutError:
        return 124
    except FileExistsError:
        return 3
    except FileNotFoundError:
        print("Sandbox path unavailable", file=sys.stderr)
        return 2
    except (ValueError, TypeError, OSError, RecursionError, OverflowError):
        print("Sandbox command rejected", file=sys.stderr)
        return 125
    # Do not map a lost success response to a pre-publication rejection.
    try:
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")), flush=True)
        return code
    except OSError:
        return 5


if __name__ == "__main__":
    sys.exit(main())
