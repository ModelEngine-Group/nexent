# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bounded, immutable copies of Skill file versions for Runtime-owned turns."""

import os
import stat
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from tools.skill.execution import MAX_SKILL_BYTES, MAX_SKILL_FILES, read_skill_directory, skill_path_segment, skill_source_path

_MAX_CACHED_BYTES = 64 * 1024 * 1024
_MAX_CACHED_BUNDLES = 128
SkillFiles = tuple[tuple[str, bytes], ...]
_Manifest = tuple[tuple[str, int, int, int, int, int], ...]


@dataclass(frozen=True)
class LocalSkillFiles:
    owner: str
    description: str | None
    files: SkillFiles


def _manifest(root: Path) -> _Manifest:
    if root.resolve() != root:
        raise ValueError("Skill directory is unavailable")
    entries = []
    directories = [(root, "")]
    total = 0
    while directories:
        directory, prefix = directories.pop()
        with os.scandir(directory) as children:
            for child in children:
                name = prefix + skill_path_segment(child.name)
                # On Windows DirEntry.stat omits the device and inode numbers.
                metadata = (os.stat(child.path, follow_symlinks=False) if os.name == "nt"
                            else child.stat(follow_symlinks=False))
                if getattr(metadata, "st_reparse_tag", 0):
                    raise ValueError("Skill bundle contains a link")
                if stat.S_ISDIR(metadata.st_mode):
                    directories.append((child.path, name + "/"))
                    continue
                if not stat.S_ISREG(metadata.st_mode) or len(entries) >= MAX_SKILL_FILES:
                    raise ValueError("Unsupported skill bundle")
                total += metadata.st_size
                if total > MAX_SKILL_BYTES:
                    raise ValueError("Skill bundle exceeds the file size limit")
                entries.append((name, metadata.st_dev, metadata.st_ino, metadata.st_size,
                                metadata.st_mtime_ns, metadata.st_ctime_ns))
    return tuple(sorted(entries))


class SkillFileVersions:
    def __init__(self):
        self._cache: OrderedDict[Path, tuple[_Manifest, SkillFiles, int]] = OrderedDict()
        self._bytes = 0
        self._lock = Lock()

    def capture(self, tenant_id: str, name: str) -> SkillFiles:
        source = skill_source_path(tenant_id, name)
        manifest = _manifest(source)
        with self._lock:
            cached = self._cache.get(source)
            if cached is not None and cached[0] == manifest:
                self._cache.move_to_end(source)
                return cached[1]

        files = tuple(sorted(read_skill_directory(source).items()))
        if _manifest(source) != manifest:
            raise ValueError("Skill bundle changed during capture")
        size = sum(len(contents) for _, contents in files)
        with self._lock:
            previous = self._cache.pop(source, None)
            if previous:
                self._bytes -= previous[2]
            self._cache[source] = manifest, files, size
            self._bytes += size
            while self._bytes > _MAX_CACHED_BYTES or len(self._cache) > _MAX_CACHED_BUNDLES:
                _, (_, _, released) = self._cache.popitem(last=False)
                self._bytes -= released
        return files


_versions = SkillFileVersions()


def capture_cached_skill_files(tenant_id: str, name: str) -> dict[str, bytes]:
    return dict(_versions.capture(tenant_id, name))
