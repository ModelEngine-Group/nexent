# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Recovery selection for local development upgrades."""

import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture()
def rollback(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "deploy/common"))
    monkeypatch.setenv("HOME", str(tmp_path))
    return importlib.import_module("rollback")


def add_point(base, platform, instance, timestamp):
    point = base / f"upgrade-{platform}-{timestamp}-abcdef"
    (point / "config").mkdir(parents=True)
    meta = {"format": 1, "status": "incomplete", "platform": platform, "instance": instance}
    (point / "config/rollback.json").write_text(json.dumps(meta))
    return point


@pytest.mark.parametrize("platform", ["docker", "k8s"])
def test_latest_skip_is_scoped_and_superseded_by_newer_point(rollback, tmp_path, monkeypatch, platform):
    base = tmp_path / "nexent-backups"
    stamp = rollback.time.strptime("20261224-102030", "%Y%m%d-%H%M%S")
    monkeypatch.setattr(rollback.time, "gmtime", lambda: stamp)
    for _ in range(2):
        rollback.record_skipped_upgrade(platform, "instance")
    marker, = base.iterdir()
    assert json.loads(marker.read_text()) == "20261224-102030"
    with pytest.raises(RuntimeError, match="latest"):
        rollback.latest_point(platform, "instance")
    other = "k8s" if platform == "docker" else "docker"
    for target, identity in ((other, "instance"), (platform, "another")):
        point = add_point(base, target, identity, "20261224-102028")
        assert rollback.latest_point(target, identity)[0] == point
    for timestamp in ("20261224-102029", "20261224-102030"):
        add_point(base, platform, "instance", timestamp)
        with pytest.raises(RuntimeError, match="latest"):
            rollback.latest_point(platform, "instance")
    point = add_point(base, platform, "instance", "20261224-102031")
    assert rollback.latest_point(platform, "instance")[0] == point


@pytest.mark.parametrize("fault", ["broken-link", "00000000-000000", "20261224-1020", {}])
def test_invalid_marker_never_allows_silent_fallback(rollback, tmp_path, fault):
    base = tmp_path / "nexent-backups"
    rollback.record_skipped_upgrade("docker", "instance")
    marker, = base.iterdir()
    add_point(base, "docker", "instance", "20261224-102029")
    if fault == "broken-link":
        marker.unlink()
        marker.symlink_to(tmp_path / "absent")
    else:
        marker.write_text(json.dumps(fault))
    with pytest.raises(RuntimeError):
        rollback.latest_point("docker", "instance")


@pytest.mark.parametrize("tag", ["latest", "latest@sha256:abcd", "dev-latest", "custom"])
def test_capture_rechecks_actual_image_before_using_version_fallback(rollback, tmp_path, tag):
    point = tmp_path / "point"
    (point / "config").mkdir(parents=True)
    (point / "config/VERSION").write_text("v2.9.2")
    adapter = SimpleNamespace(identity=lambda: "test", capture=lambda *_: {"image": f"repo/app:{tag}"})
    if tag.partition("@")[0] == "latest":
        with pytest.raises(RuntimeError, match="latest"):
            rollback.capture(adapter, "k8s", point, tmp_path, "")
    else:
        rollback.capture(adapter, "k8s", point, tmp_path, "")
        assert json.loads((point / "config/rollback.json").read_text())["version"] == "v2.9.2"
