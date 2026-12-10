# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Publish the complete SDK catalog through real internal collaborators."""

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket

import pytest

from nexent.core.model_service.profiles import resolver
from nexent.core.model_service.profiles._models_dev.reader import SourceReadError, load_catalog_json


ROOT = Path(__file__).resolve().parents[3] / "sdk/nexent/core/model_service/profiles"
pytestmark = [pytest.mark.case_id("MODEL-PROFILE-NORMALIZATION-D1-001"), pytest.mark.stage("D1")]


@pytest.fixture(autouse=True)
def no_external_access(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Catalog loading crossed an external boundary")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    getenv = os.getenv

    def reject_environment(key, *args):
        if key == "PYDANTIC_DISABLE_PLUGINS":
            return getenv(key, *args)
        return forbidden(key, *args)

    monkeypatch.setattr(os, "getenv", reject_environment)


@pytest.fixture
def catalog_root(tmp_path):
    root = tmp_path / "profiles"
    shutil.copytree(ROOT, root)
    return root


def _replace_snapshot(root, data):
    target = root / "catalog.json"
    before = hashlib.sha256(target.read_bytes()).hexdigest()
    payload = json.dumps(data).encode()
    target.write_bytes(payload)
    manifest = root / "manifest.toml"
    manifest.write_text(manifest.read_text().replace(before, hashlib.sha256(payload).hexdigest()))


def test_complete_catalog_capabilities_origins_and_immutable_snapshots():
    original = resolver.load_profile_catalog(ROOT)
    again = resolver.load_profile_catalog(ROOT)
    assert (len(original.models), len(original.providers), len(original.provider_models)) == (28, 8, 39)
    assert original.revision == again.revision
    entry = original.provider_models["alibaba-cn/qwen4-max"].source
    origin = entry.field_origins["/capabilities/tools/status"].mapping
    assert origin.source.file_path == "catalog.json"
    assert origin.source.source_path == "tool_call"
    assert entry.capabilities["context"]["combined_window"] == 1_000_000
    assert entry.capabilities["tools"]["status"] == "supported"
    with pytest.raises(TypeError):
        entry.capabilities["context"]["combined_window"] = 1


def test_source_and_rule_changes_affect_revision_and_preserve_original(catalog_root, monkeypatch):
    original = resolver.load_source_catalog(catalog_root)
    snapshot = load_catalog_json(catalog_root)
    snapshot["models"]["alibaba/qwen4-max"]["limit"]["context"] = 999_000
    _replace_snapshot(catalog_root, snapshot)
    changed = resolver.load_source_catalog(catalog_root)
    assert changed.revision != original.revision
    assert changed.models["alibaba/qwen4-max"].capabilities["context"]["combined_window"] == 999_000
    assert original.models["alibaba/qwen4-max"].capabilities["context"]["combined_window"] == 1_000_000
    monkeypatch.setattr(resolver, "SOURCE_MAPPING", replace(resolver.SOURCE_MAPPING, mapping_version=2))
    assert resolver.load_source_catalog(catalog_root).revision != changed.revision


@pytest.mark.parametrize("failure", ["missing_model", "invalid_value", "digest"])
def test_invalid_catalog_never_publishes_partial_results(catalog_root, failure):
    original = resolver.load_source_catalog(catalog_root)
    snapshot = load_catalog_json(catalog_root)
    if failure == "digest":
        (catalog_root / "catalog.json").write_bytes(b"private input")
        category = "SOURCE_DIGEST_MISMATCH"
    else:
        if failure == "missing_model":
            del snapshot["models"]["alibaba/qwen4-max"]
            category = "SOURCE_RECORD_MISSING"
        else:
            snapshot["models"]["alibaba/qwen4-max"]["reasoning"] = "private input"
            category = "SOURCE_VALUE_INVALID"
        _replace_snapshot(catalog_root, snapshot)
    with pytest.raises(SourceReadError, match=category) as error:
        resolver.load_source_catalog(catalog_root)
    assert "private input" not in str(error.value)
    assert len(original.models) == 28
