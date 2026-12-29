# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Offline image selection regressions for the five SHW Docker cases."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import docker
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "automation"))
from shared.shell_images import LABEL, resolve_shell_image


def image(flavor, user="sandbox"):
    return SimpleNamespace(id=flavor + user, labels={LABEL: flavor}, attrs={"Os": "linux", "Config": {"User": user}})


@pytest.fixture
def engine(monkeypatch):
    for key in ("NEXENT_SHW_LIGHTWEIGHT_IMAGE", "NEXENT_SHW_FULL_IMAGE",
                "NEXENT_SANDBOX_LEASE_TEST_IMAGE", "NEXENT_SANDBOX_DOCKER_IMAGE"):
        monkeypatch.delenv(key, raising=False)
    client = Mock()
    client.api.images.return_value = []
    return client


def test_explicit_variant_then_shared_then_default(engine, monkeypatch):
    monkeypatch.setenv("NEXENT_SHW_FULL_IMAGE", "custom:full")
    monkeypatch.setenv("NEXENT_SANDBOX_LEASE_TEST_IMAGE", "lease:light")
    engine.images.get.side_effect = lambda ref: image("lightweight" if ref == "lease:light" else "full")
    assert resolve_shell_image(engine, "sandbox-full")[0] == "custom:full"
    assert resolve_shell_image(engine, "sandbox")[0] == "lease:light"
    monkeypatch.delenv("NEXENT_SHW_FULL_IMAGE")
    assert resolve_shell_image(engine, "sandbox-full")[0] == "nexent/nexent-sandbox-full:v2.9.1"
    engine.api.images.assert_not_called()


def test_missing_release_uses_matching_cache_without_pull(engine):
    ref = "nexent/nexent-sandbox:develop"
    engine.api.images.return_value = [
        {"Id": "x", "Created": 2, "RepoTags": ["other/project:latest"]},
        {"Id": "y", "Created": 1, "RepoTags": [ref]},
    ]
    engine.images.get.side_effect = [docker.errors.ImageNotFound("missing"), image("lightweight")]
    assert resolve_shell_image(engine, "sandbox")[0] == ref
    engine.images.pull.assert_not_called()


@pytest.mark.parametrize("candidate", [image("full"), image("lightweight", "root"), image("")])
def test_incompatible_cache_blocks_instead_of_passing(engine, candidate):
    engine.images.get.return_value = candidate
    with pytest.raises(pytest.skip.Exception, match="BLOCKED_BY_DEPENDENCY:.*nexent-sandbox"):
        resolve_shell_image(engine, "sandbox")
    engine.containers.create.assert_not_called()


def test_landlock_rejects_existing_launcher_and_removes_probes(engine, monkeypatch):
    monkeypatch.setenv("NEXENT_SHW_FULL_IMAGE", "custom:current")
    current, legacy = image("full"), image("full")
    current.id = "current"
    engine.images.get.side_effect = [current, legacy]
    first, second = Mock(), Mock()
    first.get_archive.return_value = (Mock(), {})
    second.get_archive.side_effect = docker.errors.NotFound("no launcher")
    engine.containers.create.side_effect = [first, second]
    assert resolve_shell_image(engine, "sandbox-full", legacy=True)[1] is legacy
    for probe in (first, second):
        probe.remove.assert_called_once_with(v=True)


def test_docker_fault_is_not_a_missing_image(engine):
    engine.images.get.side_effect = docker.errors.APIError("daemon unavailable")
    with pytest.raises(docker.errors.APIError):
        resolve_shell_image(engine, "sandbox")
