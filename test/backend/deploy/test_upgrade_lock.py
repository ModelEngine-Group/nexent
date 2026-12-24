# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Portable recovery entrypoints and Docker directory lock ownership."""

import importlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from .test_workbench_publication import BASH, REPO

COMMON = REPO / "deploy/common"
LOCK = ".nexent-upgrade.lock.d"


@pytest.fixture()
def locks(monkeypatch):
    monkeypatch.syspath_prepend(str(COMMON))
    return importlib.import_module("upgrade_lock")


@pytest.mark.parametrize("platform,command", [("docker", "docker"), ("k8s", "kubectl")])
def test_native_python_entry_reaches_adapter_without_posix_apis(tmp_path, platform, command):
    script = """
import os, runpy, signal, subprocess, sys
sys.modules['fcntl'] = None
for module, name in ((signal, 'SIGHUP'), (os, 'O_NOFOLLOW'), (os, 'O_NONBLOCK')):
    if hasattr(module, name):
        delattr(module, name)
def stop_at_adapter(args, **kwargs):
    raise RuntimeError('reached ' + args[0])
subprocess.run = stop_at_adapter
sys.path.insert(0, sys.argv[1])
sys.argv = sys.argv[2:]
runpy.run_path(sys.argv[0], run_name='__main__')
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", script, COMMON, COMMON / "rollback.py", "restore", "--rollback", platform],
        cwd=tmp_path, capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 1
    assert result.stderr.strip() == f"Recovery error: reached {command}"


@pytest.mark.parametrize("available", [True, False])
def test_wrapper_handles_unusable_python3_alias(tmp_path, available):
    for name in ("python3", "python"):
        path = tmp_path / name
        body = 'exec "$TEST_INTERPRETER" "$@"' if available and name == "python" else "exit 1"
        path.write_text(f"#!/usr/bin/env bash\n{body}\n", newline="\n")
        path.chmod(0o755)
    env = dict(os.environ, PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}", TEST_INTERPRETER=sys.executable)
    result = subprocess.run([BASH, (REPO / "deploy.sh").as_posix(), "--rollback", "docker", "--help"],
                            env=env, cwd=tmp_path, capture_output=True, text=True, timeout=15)
    if available:
        assert result.returncode == 0 and "--backup-dir" in result.stdout
    else:
        assert result.returncode != 0 and "Python 3.9" in result.stderr


@pytest.mark.parametrize("record", [None, "{", "[]", "{}"])
def test_incomplete_lock_never_allows_takeover_or_release(locks, tmp_path, record):
    directory = tmp_path / LOCK
    directory.mkdir()
    path = directory / "owner.json"
    if record is not None:
        path.write_text(record)
    with pytest.raises(RuntimeError, match="Another Nexent upgrade or rollback"):
        locks.acquire(tmp_path, "upgrade", 42)
    with pytest.raises(RuntimeError, match="ownership changed"):
        locks.release(tmp_path, "other")
    assert directory.is_dir()
    assert (path.read_text() if path.exists() else None) == record


def test_late_release_cannot_remove_a_new_owner(locks, tmp_path):
    first = locks.acquire(tmp_path, "rollback", 42)
    locks.release(tmp_path, first)
    second = locks.acquire(tmp_path, "upgrade", 43)
    path = tmp_path / LOCK / "owner.json"
    saved = json.loads(path.read_text())
    with pytest.raises(RuntimeError, match="ownership changed"):
        locks.release(tmp_path, first)
    with pytest.raises(RuntimeError) as error:
        locks.acquire(tmp_path, "rollback", 44)
    for key in ("operation", "pid", "hostname", "started_at"):
        assert str(saved[key]) in str(error.value)
    assert second not in str(error.value)
    assert json.loads(path.read_text()) == saved
    locks.release(tmp_path, second)
    assert not path.parent.exists()


def test_owner_write_failure_releases_only_our_directory(locks, tmp_path, mocker):
    mocker.patch.object(locks.json, "dump", side_effect=OSError("disk full"))
    with pytest.raises(OSError, match="disk full"):
        locks.acquire(tmp_path, "upgrade", 42)
    assert not (tmp_path / LOCK).exists()


def test_conflicting_file_during_owner_creation_is_preserved(locks, tmp_path, monkeypatch):
    mkdir = Path.mkdir

    def race(directory, *args, **kwargs):
        mkdir(directory, *args, **kwargs)
        (directory / "owner.json").write_text("foreign")

    monkeypatch.setattr(Path, "mkdir", race)
    with pytest.raises(FileExistsError):
        locks.acquire(tmp_path, "upgrade", 42)
    assert (tmp_path / LOCK / "owner.json").read_text() == "foreign"
