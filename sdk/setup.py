# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Package the official models.dev JSON with a verified offline fallback."""

import hashlib
import io
import json
import tarfile
import tomllib
from pathlib import Path
from urllib.request import urlopen

from setuptools import setup
from setuptools.command.build_py import build_py


PROFILE_PATH = Path("nexent/core/model_service/profiles")
MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
SNAPSHOT_PREFIX = 'const data = /* @__PURE__ */ JSON.parse('


def _check_digest(data: bytes, expected: str) -> bytes:
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("models.dev checksum mismatch")
    return data


def _download_snapshot(manifest: dict) -> bytes:
    with urlopen(manifest["upstream_archive_url"], timeout=20) as response:
        archive = response.read(MAX_ARCHIVE_BYTES + 1)
    if len(archive) > MAX_ARCHIVE_BYTES:
        raise ValueError("models.dev archive exceeds size limit")
    _check_digest(archive, manifest["upstream_archive_sha256"])
    # Extract the published JSON string without executing the generated JS module.
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as package:
        source = package.extractfile("package/dist/snapshot.js")
        if source is None:
            raise ValueError("models.dev package has no snapshot")
        with source:
            for line in io.TextIOWrapper(source, encoding="utf-8"):
                if line.startswith(SNAPSHOT_PREFIX) and line.rstrip().endswith(")"):
                    data = json.loads(line.rstrip()[len(SNAPSHOT_PREFIX):-1]).encode("utf-8")
                    return _check_digest(data, manifest["upstream_sha256"])
    raise ValueError("models.dev package has no published JSON payload")


def catalog_for_build(profile_dir: Path) -> tuple[bytes, bool]:
    manifest = tomllib.loads((profile_dir / "manifest.toml").read_text(encoding="utf-8"))
    try:
        return _download_snapshot(manifest), True
    except (OSError, ValueError, KeyError, tarfile.TarError):
        fallback = (profile_dir / "catalog.json").read_bytes()
        return _check_digest(fallback, manifest["upstream_sha256"]), False


class BuildWithModelCatalog(build_py):
    def run(self):
        super().run()
        # Editable builds use the checked-in snapshot in the source tree.
        if self.editable_mode:
            return
        data, downloaded = catalog_for_build(PROFILE_PATH)
        target = Path(self.build_lib) / PROFILE_PATH / "catalog.json"
        target.write_bytes(data)
        origin = "official release" if downloaded else "verified fallback"
        self.announce(f"Packaged models.dev catalog from {origin}", level=2)


if __name__ == "__main__":
    setup(cmdclass={"build_py": BuildWithModelCatalog})
