# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Match Docker Desktop mounts against the Windows paths recorded by Git Bash."""

import importlib
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest


@pytest.fixture()
def adapter(monkeypatch):
    deploy = Path(__file__).resolve().parents[3] / "deploy"
    monkeypatch.syspath_prepend(str(deploy / "common"))
    monkeypatch.syspath_prepend(str(deploy / "docker"))
    return importlib.import_module("rollback_docker")


@pytest.mark.parametrize("source", [
    r"C:\old data", "C:/old data", "/c/old data", "/run/desktop/mnt/host/c/old data", "/host_mnt/c/old data",
])
def test_windows_mount_formats_identify_the_same_storage(adapter, monkeypatch, source):
    monkeypatch.setattr(adapter, "Path", PureWindowsPath)
    items = {
        adapter.DATABASE: {"Mounts": [{"Destination": adapter.PG, "Source": source + "/postgresql/data"}]},
        adapter.CONFIG: {"Mounts": [{"Destination": adapter.SKILLS, "Source": source + "/skills"}]},
    }
    adapter.storage(PureWindowsPath("C:/old data"), items)
    with pytest.raises(RuntimeError, match="PostgreSQL mount mismatch"):
        adapter.storage(PureWindowsPath("D:/old data"), items)


@pytest.mark.parametrize("source", ["/run/desktop/mnt/host/c/data", "/c/./data", "/C/data", "/c/data/"])
def test_linux_bind_paths_require_an_exact_match(adapter, monkeypatch, source):
    monkeypatch.setattr(adapter, "Path", PurePosixPath)
    assert not adapter.matches_bind(source, PurePosixPath("/c/data"))
