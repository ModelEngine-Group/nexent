# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""The vendored fallback and published SDK build payload must be byte-identical."""

import hashlib
import importlib.util
import io
import json
import tarfile
from pathlib import Path
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[4]
CATALOG_ROOT = ROOT / "sdk/nexent/core/model_service/profiles"


def test_reviewed_fallback_is_pinned_and_complete():
    manifest = tomllib.loads((CATALOG_ROOT / "manifest.toml").read_text())
    assert manifest["source_schema_ref"] == "models_dev_catalog_v1"
    assert manifest["upstream_url"] == "https://models.dev/catalog.json"
    assert hashlib.sha256((CATALOG_ROOT / "catalog.json").read_bytes()).hexdigest() == manifest["upstream_sha256"]
    assert len(manifest["selection"]["model"]) == 28
    assert len(manifest["selection"]["provider_model"]) == 39
    assert "Copyright (c) 2025 models.dev" in (CATALOG_ROOT / "LICENSE").read_text()


@pytest.fixture
def setup_module_under_test():
    file = ROOT / "sdk/setup.py"
    spec = importlib.util.spec_from_file_location("sdk_catalog_build", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("download", ["valid", "unavailable", "invalid", "oversize", "missing snapshot",
                                          "invalid snapshot"])
def test_build_prefers_checked_release_and_falls_back(monkeypatch, download, setup_module_under_test):
    module = setup_module_under_test
    data = (CATALOG_ROOT / "catalog.json").read_bytes()
    manifest = tomllib.loads((CATALOG_ROOT / "manifest.toml").read_text())
    source = (
        module.SNAPSHOT_PREFIX + json.dumps(data.decode()) + ")\n"
    ).encode()
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz") as tar:
        if download == "missing snapshot":
            member = tarfile.TarInfo("package/dist/snapshot.js")
            member.type = tarfile.DIRTYPE
            tar.addfile(member)
        else:
            if download == "invalid snapshot":
                source = b"export const data = null;\n"
            member = tarfile.TarInfo("package/dist/snapshot.js")
            member.size = len(source)
            tar.addfile(member, io.BytesIO(source))
    payload = archive.getvalue()
    manifest["upstream_archive_sha256"] = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(module.tomllib, "loads", lambda _: manifest)

    def open_release(url, *, timeout):
        assert url == manifest["upstream_archive_url"] and timeout > 0
        if download == "unavailable":
            raise OSError("offline")
        return io.BytesIO(b"bad" if download == "invalid" else payload)

    if download == "oversize":
        monkeypatch.setattr(module, "MAX_ARCHIVE_BYTES", len(payload) - 1)
    monkeypatch.setattr(module, "urlopen", open_release)
    packaged, downloaded = module.catalog_for_build(CATALOG_ROOT)
    assert packaged == data
    assert downloaded is (download == "valid")


@pytest.mark.parametrize("editable", [False, True])
def test_build_command_materializes_snapshot_only_for_wheels(monkeypatch, tmp_path, editable,
                                                           setup_module_under_test):
    from setuptools import Distribution

    module = setup_module_under_test
    destination = tmp_path / module.PROFILE_PATH / "catalog.json"
    destination.parent.mkdir(parents=True)
    monkeypatch.setattr(module.build_py, "run", lambda _: None)
    monkeypatch.setattr(module, "catalog_for_build", lambda _: (b'{"providers":{},"models":{}}', False))
    command = module.BuildWithModelCatalog(Distribution())
    command.build_lib = str(tmp_path)
    command.editable_mode = editable
    command.run()
    if editable:
        assert not destination.exists()
    else:
        assert json.loads(destination.read_bytes()) == {"providers": {}, "models": {}}
