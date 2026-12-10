# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify the Management component that supplies and persists the Web locale configuration."""

import json

import pytest

from contracts.constants import environment
from management.services.configuration.web_branding import BrandingStore, configured_store
from shared.config import repo_root


CASE = "UT-FE-AUTO-B8AD6F5D0866704A"
pytestmark = [pytest.mark.case_id(CASE), pytest.mark.stage("D1")]
LOCALES = ("locales/zh/custom.json", "locales/en/custom.json")


@pytest.mark.parametrize(("configured", "limit"), [(None, 10), ("150", 100), ("5", 10), ("abc", 10), ("27", 27)])
def test_served_limits_and_read_only_defaults(monkeypatch, tmp_path, configured, limit):
    monkeypatch.setattr(environment, "FILE_UPLOAD_SIZE_LIMIT", configured)
    monkeypatch.setattr(environment, "PROJECT_CONFIG_DIR", tmp_path)
    store = configured_store()
    for name in LOCALES:
        packaged = json.loads((repo_root() / "frontend/public" / name).read_bytes())
        assert json.loads(store.asset(name).content) == packaged | {"FILE_UPLOAD_SIZE_LIMIT": limit}
    assert not list(tmp_path.iterdir())


def test_save_both_locales_and_repair_corrupt_file(monkeypatch, tmp_path):
    monkeypatch.setattr(environment, "FILE_UPLOAD_SIZE_LIMIT", "48")
    monkeypatch.setattr(environment, "PROJECT_CONFIG_DIR", tmp_path)
    store = configured_store()
    before = {name: (store.defaults / name).read_bytes() for name in LOCALES}
    store.publish({"zh": {"productName": "产品"}, "en": {"productName": "Product"}}, {})
    for name, title in zip(LOCALES, ("产品", "Product")):
        expected = json.loads(before[name]) | {"productName": title, "FILE_UPLOAD_SIZE_LIMIT": 48}
        assert json.loads((tmp_path / name).read_bytes()) == json.loads(configured_store().asset(name).content) == expected
    (tmp_path / LOCALES[0]).write_text("{invalid", encoding="utf-8")
    with pytest.raises(OSError, match="Invalid project branding configuration"):
        store.asset(LOCALES[0])
    # The other locale still comes from its own persisted file.
    assert json.loads(store.asset(LOCALES[1]).content)["productName"] == "Product"
    store.publish({"zh": {"productName": "修复名称"}, "en": {}}, {})
    assert json.loads(store.asset(LOCALES[0]).content) == json.loads(before[LOCALES[0]]) | {
        "productName": "修复名称", "FILE_UPLOAD_SIZE_LIMIT": 48,
    }
    assert not store.pending.exists()
    assert before == {name: (store.defaults / name).read_bytes() for name in LOCALES}


def test_missing_project_and_packaged_locale(tmp_path):
    store = BrandingStore(tmp_path / "project", tmp_path / "missing-defaults", 10)
    with pytest.raises(FileNotFoundError):
        store.asset(LOCALES[0])
    assert not list(store.root.iterdir())
