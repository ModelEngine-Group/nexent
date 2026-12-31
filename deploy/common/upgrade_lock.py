# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Serialize Docker upgrade and rollback across processes and deployment directories."""

from contextlib import suppress
from datetime import datetime, timezone
import json
from pathlib import Path
import socket
import sys
from uuid import uuid4


def _owner(directory):
    path = directory / "owner.json"
    if not directory.is_dir() or directory.is_symlink() or directory.resolve() != directory:
        raise RuntimeError(f"Invalid upgrade lock directory: {directory}")
    if path.is_file() and not path.is_symlink():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    # The owner may still be writing its record. Never reclaim on a read failure.
    return {}


def acquire(root, operation, pid):
    directory = root / ".nexent-upgrade.lock.d"
    owner = {"operation": operation, "pid": pid, "hostname": socket.gethostname(),
             "started_at": datetime.now(timezone.utc).isoformat(), "token": uuid4().hex}
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError:
        current = _owner(directory)
        details = {key: current.get(key) for key in ("operation", "hostname", "pid", "started_at")}
        raise RuntimeError(
            f"Another Nexent upgrade or rollback is in progress. Lock: {directory} "
            f"Owner: {json.dumps(details) if current else 'unknown'}. "
            "Remove a stale lock only after confirming all related tasks have stopped."
        ) from None

    path = directory / "owner.json"
    created = False
    try:
        with path.open("x", encoding="utf-8") as output:
            created = True
            json.dump(owner, output)
    except BaseException:
        # Do not delete a file that prevented exclusive creation.
        with suppress(OSError):
            if created:
                path.unlink()
            directory.rmdir()
        raise
    return owner["token"]


def release(root, token):
    directory = root / ".nexent-upgrade.lock.d"
    if not token or _owner(directory).get("token") != token:
        raise RuntimeError(f"Upgrade lock ownership changed. Check {directory} before retrying.")
    (directory / "owner.json").unlink()
    directory.rmdir()


if __name__ == "__main__":
    command, data_root, value = sys.argv[1:]
    try:
        root = Path(data_root).resolve(strict=True)
        if command == "acquire":
            sys.stdout.write(acquire(root, "upgrade", int(value)))
        elif command == "release":
            release(root, value)
        else:
            sys.exit("Expected acquire or release")
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(f"Upgrade lock error: {error}")
