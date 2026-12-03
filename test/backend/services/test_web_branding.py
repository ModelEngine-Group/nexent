# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Branding defaults, publication and persistence across deployments."""

import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from management.services.configuration.web_branding import BrandingConflict, BrandingStore, upload_limit


PNG = bytes.fromhex("89504e470d0a1a0a") + b"image"
JPG = bytes.fromhex("ffd8ff") + b"image"
ZH = "locales/zh/custom.json"
EN = "locales/en/custom.json"


@pytest.fixture
def store(tmp_path):
    defaults = Path(__file__).resolve().parents[3] / "frontend/public"
    return BrandingStore(tmp_path, defaults, 25)


def config(store, asset=ZH, revision=None):
    result = store.asset(asset, revision)
    return json.loads(result.path.read_bytes())


def test_new_deployment_uses_defaults_and_retains_published_branding(store, tmp_path):
    initial = store.initialize()
    for locale in (EN, ZH):
        expected = json.loads((store.defaults / locale).read_text()) | {"FILE_UPLOAD_SIZE_LIMIT": 25}
        assert config(store, locale) == expected
    fallback = store.asset("home-logo.jpg")
    assert fallback.path.read_bytes() == (store.defaults / "modelengine-logo.png").read_bytes()
    assert fallback.media_type == "image/png"

    current = store.publish({"zh": {"homeTitle": "Published"}, "en": {}}, {"homeLogo": io.BytesIO(JPG)},
                            if_match=f'"{initial}"')
    restarted = BrandingStore(tmp_path, store.defaults, 25)
    assert restarted.initialize() == current
    assert config(restarted)["homeTitle"] == "Published"
    assert config(restarted, EN)["homeLogo"].startswith("home-logo.jpg?v=")
    assert restarted.asset("home-logo.jpg", current).path.read_bytes() == JPG


def test_redeployment_applies_new_upload_limit_on_first_read(store, tmp_path):
    revision = store.publish({"zh": {"homeTitle": ""}, "en": {"productName": "Published"}}, {})
    restarted = BrandingStore(tmp_path, store.defaults, 42)
    assert config(restarted)["FILE_UPLOAD_SIZE_LIMIT"] == 42
    assert config(restarted)["homeTitle"] == ""
    assert config(restarted, EN)["productName"] == "Published"
    assert config(restarted, EN)["FILE_UPLOAD_SIZE_LIMIT"] == 42
    assert config(restarted, EN, revision)["FILE_UPLOAD_SIZE_LIMIT"] == 25


def test_validation_conflict_and_pinned_assets(store):
    initial = store.initialize()
    payload = {"zh": {"productName": " A "}, "en": {"homeTitle": ""}}
    with pytest.raises(ValueError):
        store.publish(payload, {"homeLogo": io.BytesIO(b"not an image")})
    with pytest.raises(ValueError):
        store.publish({"zh": {"productName": "A" * 21}, "en": {}}, {})
    with pytest.raises(ValueError):
        store.publish(payload, {"homeLogo": io.BytesIO(PNG.ljust(200 * 1024 + 1, b"x"))})
    assert store.initialize() == initial
    def edit(_):
        try:
            return store.publish(payload, {"homeLogo": io.BytesIO(PNG.ljust(200 * 1024, b"x"))},
                                 if_match=f'"{initial}"')
        except BrandingConflict:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        versions = list(pool.map(edit, range(2)))
    assert versions.count(None) == 1
    revision = next(version for version in versions if version)
    assert config(store)["productName"] == "A"
    assert config(store, EN)["homeTitle"] == ""
    assert store.asset("home-logo.png", revision).path.stat().st_size == 200 * 1024
    store.publish({"zh": {}, "en": {}}, {}, remove_home=True)
    assert config(store)["homeLogo"] == ""
    assert store.asset("home-logo.png", revision).path.stat().st_size == 200 * 1024
    for unknown in ("../config.json", "private.key"):
        with pytest.raises(FileNotFoundError):
            store.asset(unknown)
    with pytest.raises(FileNotFoundError):
        store.asset(ZH, "missing")


def test_failed_publish_leaves_complete_previous_snapshot(store, monkeypatch):
    initial = store.initialize()
    actual = store.asset(ZH).path.read_bytes()
    def fail_activate(_):
        raise OSError("volume unavailable")
    monkeypatch.setattr(store, "_activate", fail_activate)
    with pytest.raises(OSError):
        store.publish({"zh": {"productName": "Unpublished"}, "en": {}}, {"logo": io.BytesIO(PNG)})
    assert store.asset(EN).revision == initial
    assert store.asset(ZH).path.read_bytes() == actual


@pytest.mark.parametrize(("value", "expected"), [
    (None, 10), ("bad", 10), ("20.5", 10), ("NaN", 10), ("Infinity", 10),
    ("5", 10), ("20.0", 20), ("100", 100), ("101", 100),
])
def test_upload_limit(value, expected):
    assert upload_limit(value) == expected


def test_pruning_preserves_the_previous_release_and_recent_pinned_versions(store):
    obsolete = store.initialize()
    changed = store.publish({"zh": {}, "en": {}}, {})
    for rev in (obsolete, changed):
        os.utime(store.versions / rev, (1, 1))
    recent = store.publish({"zh": {}, "en": {}}, {})
    assert not (store.versions / obsolete).exists()
    assert store.asset(ZH, changed).revision == changed
    store.publish({"zh": {}, "en": {}}, {})
    assert store.asset(ZH, recent).revision == recent
