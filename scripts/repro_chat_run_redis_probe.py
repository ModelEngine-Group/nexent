# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Reproduce the role-dependent /chat/run authorization delay on a stalled Redis.

The script serves a local TCP socket that accepts Redis connections but never
replies. It then runs the first-turn Agent authorization gate in isolated
workers for ADMIN and USER roles. The route's grant resolver checks ADMIN
membership before loading the permission table, while USER reaches the
permission revision probe first.

Run it from the repository root with the backend Python environment:
``python scripts/repro_chat_run_redis_probe.py``. Before the fix, USER blocks
until the outer timeout; after the fix, its Redis wait is bounded and the next
check skips Redis altogether.
"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import threading
import time

_TIMEOUT_SECONDS = 8.0


def _run_worker(role: str) -> int:
    from contextlib import nullcontext
    from unittest.mock import patch

    from nexent.authz import table as authz_table
    from permission.authorization import agent_debug, store
    from permission.authorization.grants import GrantAction
    from infrastructure.redis import client as redis_client

    redis_client.REDIS_BACKEND_URL = os.environ["REPRO_REDIS_URL"]
    redis_client._initialized = False
    redis_client._redis_pool = None
    redis_client._redis_client = None

    authz_table.reset()
    authz_table.configure(
        lambda: [
            {
                "user_role": "USER",
                "permission_category": "RESOURCE",
                "permission_type": "agent",
                "permission_subtype": "view",
                "tenant_id": "",
            }
        ]
    )
    authz_table.configure_version_probe(store._permission_revision)

    agent = {
        "agent_id": 1,
        "tenant_id": "tenant-a",
        "created_by": "agent-owner",
        "agent_origin": "CUSTOM",
        "system_key": None,
    }

    def authorize():
        if role == "ADMIN":
            return agent_debug.resolve_agent_grant(
                agent, user_id="machine-user", user_role=role,
            )
        with (
            patch.object(agent_debug, "get_db_session", return_value=nullcontext(object())),
            patch.object(agent_debug.grant_storage, "access", return_value=GrantAction.VIEW),
        ):
            return agent_debug.resolve_agent_grant(
                agent, user_id="machine-user", user_role=role,
            )

    started = time.monotonic()
    result = authorize()
    elapsed = time.monotonic() - started

    second_elapsed = None
    if role != "ADMIN":
        second_started = time.monotonic()
        authorize()
        second_elapsed = time.monotonic() - second_started

    details = f"result={result.value} elapsed={elapsed:.3f}s"
    if second_elapsed is not None:
        details += f" second_call={second_elapsed:.3f}s"
    print(details)
    return 0


def _start_stalled_redis():
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    listener.settimeout(0.2)
    connections = []
    stop = threading.Event()

    def accept_connections():
        while not stop.is_set():
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            connections.append(connection)

    threading.Thread(target=accept_connections, daemon=True).start()
    return listener, connections, stop


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", choices=("ADMIN", "USER"))
    parser.add_argument("--timeout", type=float, default=_TIMEOUT_SECONDS)
    args = parser.parse_args()
    if args.worker:
        return _run_worker(args.worker)

    listener, connections, stop = _start_stalled_redis()
    url = f"redis://127.0.0.1:{listener.getsockname()[1]}/0"
    try:
        for role in ("ADMIN", "USER"):
            before = len(connections)
            started = time.monotonic()
            try:
                completed = subprocess.run(
                    [sys.executable, __file__, "--worker", role],
                    env={**os.environ, "REPRO_REDIS_URL": url},
                    capture_output=True,
                    text=True,
                    timeout=args.timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                print(
                    f"{role}: did not finish within {args.timeout:.1f}s "
                    f"(new_redis_connections={len(connections) - before})"
                )
                continue
            elapsed = time.monotonic() - started
            if completed.returncode != 0:
                print(f"{role}: worker failed rc={completed.returncode}")
                print(completed.stderr[-2000:])
                continue
            print(
                f"{role}: {completed.stdout.strip()} wall={elapsed:.3f}s "
                f"new_redis_connections={len(connections) - before}"
            )
    finally:
        stop.set()
        listener.close()
        for connection in connections:
            connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
