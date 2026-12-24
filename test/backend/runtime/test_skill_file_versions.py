# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Skill version reuse and source change detection."""

import os

import pytest

from contracts.constants import environment
from tools.skill import versions


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setattr(environment, "CONTAINER_SKILLS_PATH", str(tmp_path))
    root = tmp_path / "owner" / "notes"
    root.mkdir(parents=True)
    (root / "SKILL.md").write_bytes(b"original")
    return root


def test_unchanged_source_reuses_immutable_capture(source, mocker):
    versions_cache = versions.SkillFileVersions()
    read = mocker.patch.object(versions, "read_skill_directory", wraps=versions.read_skill_directory)

    pinned = versions_cache.capture("owner", "notes")
    assert versions_cache.capture("owner", "notes") is pinned
    read.assert_called_once_with(source.resolve())

    guide = source / "SKILL.md"
    stats = guide.stat()
    replacement = source / "replacement"
    replacement.write_bytes(b"replaced")
    os.utime(replacement, ns=(stats.st_atime_ns, stats.st_mtime_ns))
    replacement.replace(guide)

    assert dict(versions_cache.capture("owner", "notes")) == {"SKILL.md": b"replaced"}
    assert dict(pinned) == {"SKILL.md": b"original"}
    assert read.call_count == 2


def test_capture_rejects_a_bundle_changed_during_read(source, monkeypatch):
    versions_cache = versions.SkillFileVersions()
    read = versions.read_skill_directory

    def read_and_change(path):
        contents = read(path)
        (source / "reference.md").write_bytes(b"new")
        return contents

    monkeypatch.setattr(versions, "read_skill_directory", read_and_change)
    with pytest.raises(ValueError, match="changed during capture"):
        versions_cache.capture("owner", "notes")

    monkeypatch.setattr(versions, "read_skill_directory", read)
    assert dict(versions_cache.capture("owner", "notes"))["reference.md"] == b"new"
