# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Skill version reuse and source change detection."""

import os
import sys
from types import SimpleNamespace

import pytest

from contracts.constants import environment
from tools.skill import execution, versions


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


def test_cached_captures_keep_nested_files_and_isolate_callers_and_tenants(source, monkeypatch):
    scripts = source / "scripts"
    scripts.mkdir()
    script = scripts / "sample.py"
    script.write_bytes(b"print(1)")
    other = source.parent.parent / "other" / source.name
    other.mkdir(parents=True)
    (other / "SKILL.md").write_bytes(b"other guide")
    monkeypatch.setattr(versions, "_versions", versions.SkillFileVersions())

    first = versions.capture_cached_skill_files("owner", "notes")
    assert first == {"SKILL.md": b"original", "scripts/sample.py": b"print(1)"}
    first["SKILL.md"] = b"caller mutation"
    removed = first.pop("scripts/sample.py")
    assert versions.capture_cached_skill_files("other", "notes") == {"SKILL.md": b"other guide"}
    assert versions.capture_cached_skill_files("owner", "notes") == {
        "SKILL.md": b"original", "scripts/sample.py": removed,
    }

    script.unlink()
    assert versions.capture_cached_skill_files("owner", "notes") == {"SKILL.md": b"original"}


@pytest.mark.parametrize(("limit", "maximum"), [("_MAX_CACHED_BUNDLES", 2), ("_MAX_CACHED_BYTES", 16)])
def test_cache_evicts_least_recently_used_bundle(source, mocker, monkeypatch, limit, maximum):
    for name in ("reports", "tasks"):
        bundle = source.parent / name
        bundle.mkdir()
        (bundle / "SKILL.md").write_bytes(b"eight!!!")
    monkeypatch.setattr(versions, limit, maximum)
    cache = versions.SkillFileVersions()
    read = mocker.patch.object(versions, "read_skill_directory", wraps=versions.read_skill_directory)

    notes = cache.capture("owner", "notes")
    reports = cache.capture("owner", "reports")
    assert cache.capture("owner", "notes") is notes
    cache.capture("owner", "tasks")
    assert cache.capture("owner", "notes") is notes
    assert cache.capture("owner", "reports") == reports
    assert [call.args[0].name for call in read.call_args_list] == ["notes", "reports", "tasks", "reports"]


@pytest.mark.parametrize(("limit", "error"), [
    ("MAX_SKILL_FILES", "Unsupported skill bundle"),
    ("MAX_SKILL_BYTES", "exceeds the file size limit"),
])
def test_manifest_rejects_oversized_bundle_before_reading(source, mocker, monkeypatch, limit, error):
    (source / "another.md").write_bytes(b"more")
    monkeypatch.setattr(versions, limit, 1)
    read = mocker.patch.object(versions, "read_skill_directory")

    with pytest.raises(ValueError, match=error):
        versions.SkillFileVersions().capture("owner", "notes")

    read.assert_not_called()


@pytest.mark.parametrize("location", ["bundle", "entry"])
def test_capture_does_not_follow_skill_symlinks(source, mocker, monkeypatch, location):
    if location == "bundle":
        original = source.rename(source.with_name("original"))
        link, target = source, original
    else:
        link, target = source / "alias.md", source / "SKILL.md"
    try:
        link.symlink_to(target, target_is_directory=location == "bundle")
    except OSError as error:
        if sys.platform != "win32" or error.winerror != 1314:
            raise
        pytest.skip("Creating a symlink requires Developer Mode or additional privileges on Windows")
    read = mocker.patch.object(versions, "read_skill_directory")

    with pytest.raises(ValueError, match="unavailable|Unsupported skill bundle|contains a link"):
        versions.SkillFileVersions().capture("owner", "notes")
    read.assert_not_called()
    with pytest.raises(ValueError, match="unavailable|contains a link"):
        execution.capture_skill_files("owner", "notes")
    if location == "entry" and sys.platform == "linux":
        monkeypatch.setattr(execution, "sys", SimpleNamespace(platform="win32"))
        with pytest.raises(ValueError, match="contains a link"):
            execution.capture_skill_files("owner", "notes")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="Named pipes require POSIX")
def test_capture_rejects_non_regular_entries(source, monkeypatch):
    os.mkfifo(source / "pipe")

    with pytest.raises(ValueError, match="Unsupported skill bundle"):
        versions.SkillFileVersions().capture("owner", "notes")
    with pytest.raises(ValueError, match="Unsupported skill bundle"):
        execution.capture_skill_files("owner", "notes")
    if sys.platform == "linux":
        monkeypatch.setattr(execution, "sys", SimpleNamespace(platform="win32"))
        with pytest.raises(ValueError, match="Unsupported skill bundle"):
            execution.capture_skill_files("owner", "notes")


def test_portable_reader_preserves_relative_paths(source, monkeypatch):
    scripts = source / "scripts"
    scripts.mkdir()
    (scripts / "example.py").write_bytes(b"print('notes')")
    monkeypatch.setattr(execution, "sys", SimpleNamespace(platform="win32"))

    assert execution.capture_skill_files("owner", "notes") == {
        "SKILL.md": b"original", "scripts/example.py": b"print('notes')",
    }
