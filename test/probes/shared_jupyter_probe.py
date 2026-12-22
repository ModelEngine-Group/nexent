# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run in a disposable sandbox image with no external mounts.

docker run --rm -i --network none --user 0 --tmpfs /mnt/nexent/workdir:mode=755 \\
    IMAGE python - < test/probes/shared_jupyter_probe.py
"""

import json
import os
from contextlib import ExitStack
from pathlib import Path

from jupyter_client import KernelManager


CHECK = """
import sys, threading
from pathlib import Path

done = threading.Event()
threads = set()

def check():
    assert Path("../inputs/marker").read_text() == own
    try:
        Path(peer, "inputs/marker").read_text()
    except PermissionError:
        threads.add(threading.get_ident())
    done.set()

check()
done.clear()
sys.stdout.pub_thread.schedule(check)
assert done.wait(5) and len(threads) == 2, threads
"""


def main():
    mount = Path("/mnt/nexent/workdir")
    assert mount.is_mount() and not any(mount.iterdir())
    roots = {name: mount / name / (name * 32) for name in ("a", "b")}
    for name, root in roots.items():
        (root / "inputs").mkdir(parents=True)
        (root / "inputs/marker").write_text(name)
        for directory in ("outputs", "tmp"):
            (root / directory).mkdir()
            os.chown(root / directory, 1000, 1000)
    os.setgroups([])
    os.setgid(1000)
    os.setuid(1000)
    os.environ["HOME"] = "/home/sandbox"
    with ExitStack() as stack:
        clients = {}
        for name, root in roots.items():
            manager = KernelManager(kernel_name="nexent-task")
            policy = json.dumps(dict(root=str(root), network_enabled=False))
            manager.start_kernel(env=dict(os.environ, KERNEL_NEXENT_TASK=policy))
            stack.callback(manager.shutdown_kernel, now=True)
            client = clients[name] = manager.blocking_client()
            client.start_channels()
            stack.callback(client.stop_channels)
            client.wait_for_ready(timeout=30)
        for own, peer in (("a", "b"), ("b", "a")):
            code = f"own = {own!r}\npeer = {str(roots[peer])!r}\n" + CHECK
            reply = clients[own].execute(code, reply=True, timeout=15)
            assert reply["content"]["status"] == "ok", reply["content"]
            print(own, "main and IOPub isolated")


if __name__ == "__main__":
    main()
