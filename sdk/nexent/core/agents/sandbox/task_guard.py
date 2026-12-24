# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Image entry point for a shared task's kernel bootstrap and one-shot Skill."""

import errno
import json
import os
import select
import signal
import stat
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import PurePosixPath


if __package__:
    from . import launcher
else:
    sys.path.insert(0, "/usr/local/libexec/nexent")
    import launcher


def _check_descriptors():
    """Landlock cannot revoke an open file. Reject the whole lease before user code."""
    for name in os.listdir("/proc/self/fd"):
        try:
            mode = os.fstat(int(name)).st_mode
        except OSError as exc:
            # listdir's own descriptor is already gone.
            if exc.errno == errno.EBADF:
                continue
            raise
        if stat.S_ISREG(mode) or stat.S_ISDIR(mode):
            raise PermissionError("Shared task has an open file or directory")


def confine(root: str, *, callback_port=None, network_enabled=False, restricted=False):
    """Constrain this thread and future children. Never grant the shared mount."""
    abi = launcher.check_identity()
    if abi < 4:
        raise PermissionError("Shared tasks require Landlock TCP controls")
    if callback_port is not None and (type(callback_port) is not int or not 1 <= callback_port <= 65535
                                      or callback_port in (8080, 8888)):
        raise PermissionError("Unsafe sandbox callback port")
    parts = launcher.run_parts(root, PurePosixPath(root).name)
    _check_descriptors()
    read = launcher._READ_FILE | launcher._READ_DIR
    write = (read | launcher._WRITE_FILE | launcher._MAKE_REG | launcher._MAKE_DIR |
             launcher._REMOVE_FILE | launcher._REMOVE_DIR | launcher._REFER | launcher._TRUNCATE)
    rights = {}
    with ExitStack() as stack:
        parent = launcher.open_run(parts, stack)
        for name in ("inputs", "outputs", "tmp", "skills", ".cache"):
            try:
                fd = launcher._pin(parent, name, directory=True)
            except FileNotFoundError:
                if name in ("skills", ".cache"):
                    continue
                raise
            stack.callback(os.close, fd)
            if name == "inputs":
                launcher._protected(fd)
            rights[fd] = read if name in ("inputs", "skills") else write

        # Image dependencies are readable/executable, never writable. Exclude
        # home, /proc, global temporary directories and the gateway's files.
        for path in ("/usr", "/opt/nexent", "/etc/fonts", "/dev/null", "/dev/urandom"):
            try:
                fd = os.open(path, os.O_PATH | os.O_CLOEXEC | os.O_NOFOLLOW)
            except FileNotFoundError:
                continue
            stack.callback(os.close, fd)
            if path.startswith("/dev/"):
                rights[fd] = launcher._READ_FILE | (launcher._WRITE_FILE if path == "/dev/null" else 0)
            else:
                launcher._protected(fd)
                rights[fd] = read | launcher._EXECUTE
        ports = () if callback_port is None else (callback_port,)
        if restricted or network_enabled is True:
            # Restricted kernels use the Runtime proxy for DNS and all HTTP(S).
            ports += (19091,) if restricted else (80, 443)
            paths = ("/etc/ssl/certs",)
            if not restricted:
                paths += ("/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf", "/etc/debian_version")
            for path in paths:
                try:
                    fd = os.open(path, os.O_PATH | os.O_CLOEXEC | os.O_NOFOLLOW)
                except FileNotFoundError:
                    continue
                stack.callback(os.close, fd)
                launcher._protected(fd)
                rights[fd] = read if path.endswith("/certs") else launcher._READ_FILE
        launcher.restrict({}, abi, listing=False, rights=rights, tcp_ports=ports)


def start_kernel(connection_file):
    """Apply the policy before importing site packages or starting any IPython threads."""
    import site
    import tempfile
    from pathlib import Path

    policy = json.loads(os.environ.pop("KERNEL_NEXENT_TASK"))
    root = policy["root"]
    # Only the gateway-supplied connection file is needed from outside the task.
    connection = Path(connection_file).read_bytes()
    confine(**policy)
    os.chdir(root + "/outputs")
    tmp = root + "/tmp"
    home = tempfile.mkdtemp(dir=tmp)
    os.environ.update(HOME=home, TMPDIR=tmp, IPYTHONDIR=home, JUPYTER_RUNTIME_DIR=home)
    path = Path(home, "kernel.json")
    path.write_bytes(connection)
    sys.path.extend(site.getsitepackages())
    if policy["network_enabled"]:
        os.environ["PYTHONUSERBASE"] = tmp + "/python-user"
        site.USER_BASE = site.USER_SITE = None
        sys.path.insert(0, site.getusersitepackages())

    from ipykernel.kernelapp import IPKernelApp

    sys._nexent_task_policy = policy
    app = IPKernelApp.instance()
    try:
        app.initialize(["-f", str(path), "--HistoryManager.enabled=False"])
    finally:
        path.unlink(missing_ok=True)
    if policy["network_enabled"]:
        # IPython's default %pip uses a pseudo-terminal. Keep /dev/pts inaccessible.
        app.shell.register_magic_function(_pip, "line", "pip")
    app.start()


def _pip(line):
    import importlib
    import shlex

    result = subprocess.run([sys.executable, "-m", "pip", *shlex.split(line)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    print(result.stdout)
    result.check_returncode()
    importlib.invalidate_caches()


def supervise(argv, seconds):
    """Only this exec owns stdin. Stop its process group on cancellation or EOF."""
    if select.select([0], [], [], 0)[0]:
        return 130
    deadline = time.monotonic() + seconds
    gated = argv[0] == "--confirm-session"
    child = subprocess.Popen(argv[1:] if gated else argv, stdin=subprocess.PIPE if gated else subprocess.DEVNULL,
                             start_new_session=True)
    try:
        # Leave the leader unreaped until killpg, so its ID cannot be recycled.
        while not os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return 124
            if select.select([0], [], [], min(remaining, 0.05))[0]:
                if gated and os.read(0, 1) == b"1":
                    os.write(child.stdin.fileno(), b"1")
                    child.stdin.close()
                    gated = False
                    continue
                return 130
    finally:
        if child.stdin is not None:
            child.stdin.close()
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()
    return child.returncode if child.returncode >= 0 else 128 - child.returncode


if __name__ == "__main__":
    if not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
        sys.exit(125)
    if sys.argv[1] == "--kernel":
        sys.exit(start_kernel(sys.argv[2]))
    workspace = sys.argv[1]
    confine(workspace, network_enabled=os.environ.pop("NEXENT_TASK_NETWORK", "") == "online")
    os.environ["TMPDIR"] = workspace + "/tmp"
    os.chdir(workspace + "/outputs")
    sys.exit(supervise(sys.argv[3:], int(sys.argv[2])))
