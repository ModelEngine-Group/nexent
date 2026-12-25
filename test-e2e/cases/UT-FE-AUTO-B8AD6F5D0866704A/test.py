# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify the Management component that supplies and persists the Web locale configuration."""

import json
import os
import sys
import threading
from contextlib import contextmanager

try:
    import fcntl  # noqa: F401
except ModuleNotFoundError:  # Branding imports POSIX file locking at module import.
    fcntl = type(sys)("fcntl")
    fcntl.LOCK_SH, fcntl.LOCK_EX, fcntl.LOCK_UN = 1, 2, 8

    def _unavailable_flock(*_args, **_kwargs):
        raise RuntimeError("Branding file locking is unavailable on this platform")

    fcntl.flock = _unavailable_flock
    sys.modules["fcntl"] = fcntl

import pytest

from contracts.constants import environment
from management.services.configuration.web_branding import BrandingStore, configured_store
from shared.config import repo_root


CASE = "UT-FE-AUTO-B8AD6F5D0866704A"
pytestmark = [pytest.mark.case_id(CASE), pytest.mark.stage("D1")]
LOCALES = ("locales/zh/custom.json", "locales/en/custom.json")


@pytest.fixture(autouse=True)
def _windows_directory_lock(monkeypatch):
    """Windows has no os.O_DIRECTORY/flock; keep lock coverage on POSIX."""
    if os.name != "nt":
        return
    from management.services.configuration.web_branding import BrandingStore

    lock = threading.RLock()

    @contextmanager
    def _lock(self, mode):
        with lock:
            self.root.mkdir(parents=True, exist_ok=True)
            if self.pending.exists():
                self._finish_write()
            yield

    monkeypatch.setattr(BrandingStore, "_lock", _lock)


@pytest.mark.parametrize(("configured", "limit"), [(None, 10), ("150", 100), ("5", 10), ("abc", 10), ("27", 27)])
def test_served_limits_and_read_only_defaults(monkeypatch, tmp_path, configured, limit):
    monkeypatch.setattr(environment, "FILE_UPLOAD_SIZE_LIMIT", configured)
    monkeypatch.setattr(environment, "DISABLE_FILE_PREVIEW", False)
    monkeypatch.setattr(environment, "PROJECT_CONFIG_DIR", tmp_path)
    store = configured_store()
    for name in LOCALES:
        packaged = json.loads((repo_root() / "frontend/public" / name).read_bytes())
        assert json.loads(store.asset(name).content) == packaged | {
            "FILE_UPLOAD_SIZE_LIMIT": limit,
            "DISABLE_FILE_PREVIEW": False,
        }
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("disabled", [False, True])
def test_file_preview_switch_is_injected_on_read_and_save(monkeypatch, tmp_path, disabled):
    monkeypatch.setattr(environment, "FILE_UPLOAD_SIZE_LIMIT", "27")
    monkeypatch.setattr(environment, "DISABLE_FILE_PREVIEW", disabled)
    monkeypatch.setattr(environment, "PROJECT_CONFIG_DIR", tmp_path)
    store = configured_store()
    for name in LOCALES:
        packaged = json.loads((repo_root() / "frontend/public" / name).read_bytes())
        assert json.loads(store.asset(name).content) == packaged | {
            "FILE_UPLOAD_SIZE_LIMIT": 27,
            "DISABLE_FILE_PREVIEW": disabled,
        }
    assert not list(tmp_path.iterdir())

    store.publish({"zh": {"productName": "产品"}, "en": {"productName": "Product"}}, {})
    for name, title in zip(LOCALES, ("产品", "Product")):
        expected = json.loads((repo_root() / "frontend/public" / name).read_bytes()) | {
            "productName": title,
            "FILE_UPLOAD_SIZE_LIMIT": 27,
            "DISABLE_FILE_PREVIEW": disabled,
        }
        assert json.loads((tmp_path / name).read_text(encoding="utf-8")) == expected
        assert json.loads(store.asset(name).content) == expected


def test_save_both_locales_and_repair_corrupt_file(monkeypatch, tmp_path):
    monkeypatch.setattr(environment, "FILE_UPLOAD_SIZE_LIMIT", "48")
    monkeypatch.setattr(environment, "DISABLE_FILE_PREVIEW", False)
    monkeypatch.setattr(environment, "PROJECT_CONFIG_DIR", tmp_path)
    store = configured_store()
    before = {name: (store.defaults / name).read_bytes() for name in LOCALES}
    store.publish({"zh": {"productName": "产品"}, "en": {"productName": "Product"}}, {})
    for name, title in zip(LOCALES, ("产品", "Product")):
        expected = json.loads(before[name]) | {
            "productName": title, "FILE_UPLOAD_SIZE_LIMIT": 48, "DISABLE_FILE_PREVIEW": False,
        }
        assert json.loads((tmp_path / name).read_bytes()) == json.loads(configured_store().asset(name).content) == expected
    (tmp_path / LOCALES[0]).write_text("{invalid", encoding="utf-8")
    with pytest.raises(OSError, match="Invalid project branding configuration"):
        store.asset(LOCALES[0])
    # The other locale still comes from its own persisted file.
    assert json.loads(store.asset(LOCALES[1]).content)["productName"] == "Product"
    store.publish({"zh": {"productName": "修复名称"}, "en": {}}, {})
    assert json.loads(store.asset(LOCALES[0]).content) == json.loads(before[LOCALES[0]]) | {
        "productName": "修复名称", "FILE_UPLOAD_SIZE_LIMIT": 48, "DISABLE_FILE_PREVIEW": False,
    }
    assert not store.pending.exists()
    assert before == {name: (store.defaults / name).read_bytes() for name in LOCALES}


def test_missing_project_and_packaged_locale(tmp_path):
    store = BrandingStore(tmp_path / "project", tmp_path / "missing-defaults", 10)
    with pytest.raises(FileNotFoundError):
        store.asset(LOCALES[0])
    assert not list(store.root.iterdir())
