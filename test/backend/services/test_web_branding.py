# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Reading and updating current project branding on the configuration volume."""

import hashlib
import io
import json
import multiprocessing
import os
from pathlib import Path

import pytest

from management.services.configuration.web_branding import BrandingStore, configured_store, upload_limit


PNG = bytes.fromhex("89504e470d0a1a0a") + b"image"
JPG = bytes.fromhex("ffd8ff") + b"image"
ZH = "locales/zh/custom.json"
EN = "locales/en/custom.json"
DEFAULTS = Path(__file__).resolve().parents[3] / "frontend/public"


@pytest.fixture
def store(tmp_path):
    return BrandingStore(tmp_path, DEFAULTS, 25)


def config(store, asset):
    return json.loads(store.asset(asset).content)


@pytest.mark.parametrize(("locale", "missing_locale"), [(ZH, EN), (EN, ZH)])
def test_reads_current_volume_and_only_falls_back_for_missing_assets(store, tmp_path, locale, missing_locale):
    legacy = {"productName": "Existing", "homeTitle": "", "tabLogo": "browser-tab-logo.jpg?v=123456789abc",
              "FILE_UPLOAD_SIZE_LIMIT": 11}
    locale_path = tmp_path / locale
    locale_path.parent.mkdir(parents=True)
    locale_path.write_text(json.dumps(legacy))
    system_logo = tmp_path / "modelengine-logo.png"
    system_logo.write_bytes(PNG)
    (tmp_path / "browser-tab-logo.jpg").write_bytes(JPG)

    assert config(store, locale) == legacy | {"FILE_UPLOAD_SIZE_LIMIT": 25, "DISABLE_FILE_PREVIEW": False}
    expected = json.loads((DEFAULTS / missing_locale).read_text()) | {"FILE_UPLOAD_SIZE_LIMIT": 25, "DISABLE_FILE_PREVIEW": False}
    assert config(store, missing_locale) == expected
    assert store.asset("modelengine-logo2.png").content == (DEFAULTS / "modelengine-logo2.png").read_bytes()
    assert store.asset("browser-tab-logo.jpg").content == JPG
    fallback = store.asset("home-logo.jpg")
    assert fallback.content == PNG and fallback.media_type == "image/png"
    assert json.loads(locale_path.read_text()) == legacy
    assert not (tmp_path / missing_locale).exists()
    assert not (tmp_path / "modelengine-logo2.png").exists()
    assert not (tmp_path / "home-logo.jpg").exists()
    assert not (tmp_path / ".web-branding").exists()

    system_logo.write_bytes(PNG + b"updated externally")
    assert store.asset("home-logo.jpg").content == system_logo.read_bytes()
    locale_path.write_text(json.dumps({"productName": "Updated externally"}))
    assert config(store, locale)["productName"] == "Updated externally"


def test_save_writes_both_locales_and_uploaded_images_in_place(store, tmp_path):
    images = {"logo": io.BytesIO(PNG + b"wordmark"), "logo2": io.BytesIO(PNG + b"system"), "tabLogo": io.BytesIO(JPG)}
    result = store.publish({"zh": {"homeTitle": ""}, "en": {"productName": " Published "}}, images)
    assert result is None
    assert (tmp_path / "modelengine-logo2.png").read_bytes() == PNG + b"wordmark"
    assert (tmp_path / "modelengine-logo.png").read_bytes() == PNG + b"system"
    assert (tmp_path / "home-logo.jpg").read_bytes() == JPG
    assert store.asset("home-logo.jpg").media_type == "image/jpeg"
    zh, en = (json.loads((tmp_path / locale).read_text()) for locale in (ZH, EN))
    assert zh["homeTitle"] == "" and en["productName"] == "Published"
    assert zh["homeLogo"] == en["homeLogo"]
    assert en["homeLogo"] == f"home-logo.jpg?v={hashlib.sha256(JPG).hexdigest()[:12]}"
    assert not (tmp_path / ".web-branding").exists()

    restarted = BrandingStore(tmp_path, DEFAULTS, 42)
    assert config(restarted, ZH)["FILE_UPLOAD_SIZE_LIMIT"] == 42
    assert config(restarted, EN)["FILE_UPLOAD_SIZE_LIMIT"] == 42
    assert config(restarted, EN)["productName"] == "Published"
    assert json.loads((tmp_path / EN).read_text()) == en
    assert restarted.asset("home-logo.jpg").content == JPG
    (tmp_path / "home-logo.png").write_bytes(PNG)
    (tmp_path / "browser-tab-logo.png").write_bytes(PNG + b"tab")
    restarted.publish({"zh": {}, "en": {}}, {}, remove_home=True)
    assert config(restarted, ZH)["homeLogo"] == config(restarted, EN)["homeLogo"] == ""
    assert not (tmp_path / "home-logo.jpg").exists()
    assert not (tmp_path / "home-logo.png").exists()
    assert restarted.asset("home-logo.jpg").content == PNG + b"system"
    assert restarted.asset("browser-tab-logo.png").content == PNG + b"tab"
    assert not (tmp_path / ".web-branding").exists()


def test_legacy_and_cleared_titles_survive_locale_updates(store):
    store.publish({"zh": {"productName": "", "tabTitle": "  旧首页  ", "unknown": "ignored"},
                   "en": {"homeTitle": "A" * 100}}, {})
    zh = config(store, ZH)
    assert zh["homeTitle"] == "旧首页" and zh["productName"] == ""
    assert "unknown" not in zh
    assert config(store, EN)["homeTitle"] == "A" * 100

    store.publish({"zh": {"homeTitle": "", "tabTitle": "Ignored"}, "en": {}}, {})
    assert config(store, ZH)["homeTitle"] == ""
    assert config(store, EN)["homeTitle"] == "A" * 100


def test_validation_happens_before_existing_assets_are_changed(store, tmp_path):
    boundary_image = PNG.ljust(200 * 1024, b"x")
    store.publish({"zh": {}, "en": {}}, {"homeLogo": io.BytesIO(boundary_image)})
    paths = [tmp_path / name for name in (ZH, EN, "home-logo.png")]
    before = [path.read_bytes() for path in paths]
    assert before[-1] == boundary_image
    for changes, image in [
        ({"homeTitle": "New"}, b"not an image"),
        ({"homeTitle": "New"}, b""),
        ({"homeTitle": 123}, PNG),
        ({"homeTitle": "A" * 51}, PNG),
        ({"productName": "A" * 21}, PNG),
        ({"homeTitle": "New"}, boundary_image + b"x"),
    ]:
        with pytest.raises(ValueError):
            store.publish({"zh": changes, "en": {}}, {"homeLogo": io.BytesIO(image)})
        assert [path.read_bytes() for path in paths] == before


def test_failed_file_replacement_restores_preceding_writes(store, tmp_path, monkeypatch):
    store.publish({"zh": {}, "en": {}}, {"homeLogo": io.BytesIO(PNG)})
    tracked = {(tmp_path / name).resolve() for name in (ZH, EN, "home-logo.png", "modelengine-logo2.png")}
    original = {path: path.read_bytes() for path in tracked if path.exists()}
    replace_file = os.replace
    updated = []

    def fail_second_replace(source, destination, *args, **kwargs):
        if Path(destination).resolve() in tracked:
            updated.append(Path(destination))
            if len(updated) == 2:
                raise OSError("Simulated storage failure")
        return replace_file(source, destination, *args, **kwargs)

    monkeypatch.setattr(os, "replace", fail_second_replace)
    with pytest.raises(OSError):
        store.publish({"zh": {"productName": "Unpublished"}, "en": {"homeTitle": "Unpublished"}},
                      {"homeLogo": io.BytesIO(PNG + b"changed"), "logo": io.BytesIO(PNG)})
    assert len(updated) >= 2
    assert {path: path.read_bytes() for path in tracked if path.exists()} == original
    assert not (tmp_path / ".web-branding").exists()


def test_next_reader_recovers_after_the_writer_process_exits(store, tmp_path):
    previous = {"productName": "Saved"}
    store.publish({"zh": previous, "en": previous}, {})
    original_files = {path.relative_to(tmp_path) for path in tmp_path.rglob("*")}

    def interrupt_save():
        replace_file = os.replace
        targets = [(tmp_path / name).resolve() for name in (ZH, EN)]
        writes = 0

        def exit_at_second_write(source, destination):
            nonlocal writes
            if Path(destination).resolve() in targets:
                writes += 1
                if writes == 2:
                    os._exit(23)
            return replace_file(source, destination)

        os.replace = exit_at_second_write
        changes = {"productName": "Interrupted"}
        store.publish({"zh": changes, "en": changes}, {})

    writer = multiprocessing.get_context("fork").Process(target=interrupt_save)
    writer.start()
    writer.join(timeout=10)
    if writer.is_alive():
        writer.kill()
        writer.join()
        pytest.fail("Writer did not reach the simulated interruption")
    assert writer.exitcode == 23
    assert {json.loads((tmp_path / name).read_text())["productName"] for name in (ZH, EN)} == {"Saved", "Interrupted"}

    reopened = BrandingStore(tmp_path, DEFAULTS, 25)
    assert all(config(reopened, name)["productName"] == "Saved" for name in (ZH, EN))
    assert {path.relative_to(tmp_path) for path in tmp_path.rglob("*")} == original_files


def test_file_preview_flag_is_injected_on_read_and_env_wins_over_volume(tmp_path):
    path = tmp_path / ZH
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"productName": "Existing", "DISABLE_FILE_PREVIEW": True}))

    # The missing locale falls back to the repo defaults, which do not carry the flag.
    disabled = BrandingStore(tmp_path, DEFAULTS, 25, disable_preview=True)
    assert json.loads(disabled.asset(EN).content)["DISABLE_FILE_PREVIEW"] is True
    assert json.loads(path.read_text())["DISABLE_FILE_PREVIEW"] is True  # reads never rewrite the volume

    default = BrandingStore(tmp_path, DEFAULTS, 25)
    assert config(default, ZH)["DISABLE_FILE_PREVIEW"] is False  # the served value follows the store flag


def test_admin_save_cannot_override_the_file_preview_flag(store, tmp_path):
    path = tmp_path / ZH
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"productName": "Existing", "DISABLE_FILE_PREVIEW": True}))

    store.publish({"zh": {"DISABLE_FILE_PREVIEW": True}, "en": {}}, {})
    assert config(store, ZH)["DISABLE_FILE_PREVIEW"] is False
    assert json.loads(path.read_text())["DISABLE_FILE_PREVIEW"] is False


def test_configured_store_wires_the_file_preview_flag(monkeypatch, tmp_path):
    import contracts.constants.environment as environment

    monkeypatch.setattr(environment, "DISABLE_FILE_PREVIEW", True)
    monkeypatch.setattr(environment, "FILE_UPLOAD_SIZE_LIMIT", "30")
    monkeypatch.setattr(environment, "PROJECT_CONFIG_DIR", tmp_path)
    wired = configured_store()
    assert wired.disable_preview is True
    assert wired.limit == 30
    assert wired.root == tmp_path.resolve()

    monkeypatch.setattr(environment, "DISABLE_FILE_PREVIEW", False)
    assert configured_store().disable_preview is False


@pytest.mark.parametrize("invalid", [b"{", b"[]", b"\xff"])
def test_reads_preserve_malformed_locale_and_admin_save_repairs_it(store, tmp_path, invalid):
    path = tmp_path / EN
    path.parent.mkdir(parents=True)
    path.write_bytes(invalid)
    with pytest.raises(OSError):
        store.asset(EN)
    assert path.read_bytes() == invalid
    assert not (tmp_path / ZH).exists()
    changes = {"homeTitle": "Restored home", "productName": "Restored brand"}
    store.publish({"zh": {}, "en": changes}, {})
    saved = json.loads(path.read_text())
    assert {key: saved[key] for key in changes} == changes
    repaired = config(store, EN)
    assert repaired == saved | {"FILE_UPLOAD_SIZE_LIMIT": 25, "DISABLE_FILE_PREVIEW": False}


def test_old_snapshot_directory_is_ignored_and_preserved(store, tmp_path):
    state = tmp_path / ".web-branding"
    old = state / "versions" / ("0" * 32)
    stale_locale = old / EN
    stale_locale.parent.mkdir(parents=True)
    stale_locale.write_text(json.dumps({"productName": "Snapshot"}))
    (old / "upload-limit").write_text("25")
    (state / "current").write_text(old.name)
    (old / "modelengine-logo.png").write_bytes(PNG + b"snapshot")

    def old_files():
        return {path.relative_to(state): path.read_bytes() for path in state.rglob("*") if path.is_file()}

    before = old_files()
    assert config(store, EN)["productName"] == "Nexent"
    assert store.asset("modelengine-logo.png").content == (DEFAULTS / "modelengine-logo.png").read_bytes()
    store.publish({"zh": {}, "en": {"productName": "Current"}}, {})
    assert config(store, EN)["productName"] == "Current"
    assert old_files() == before


@pytest.mark.parametrize("relative", ["existing.txt", "new/locales/en/existing.txt"])
def test_unrelated_file_in_temporary_directory_is_preserved(store, relative):
    unrelated = store.pending / relative
    unrelated.parent.mkdir(parents=True)
    unrelated.write_bytes(b"keep")
    with pytest.raises(OSError):
        store.publish({"zh": {}, "en": {}}, {})
    assert unrelated.read_bytes() == b"keep"


@pytest.mark.parametrize("relative", ["modelengine-logo.png", "locales/en"])
def test_symlinks_outside_volume_are_rejected_for_reads_and_saves(tmp_path, relative):
    volume = tmp_path / "volume"
    store = BrandingStore(volume, DEFAULTS, 25)
    link = volume / relative
    link.parent.mkdir(parents=True)
    outside = tmp_path / "outside"
    if relative == "locales/en":
        outside.mkdir()
        protected = outside / "custom.json"
        protected.write_bytes(b"{}")
        asset_name = EN
    else:
        protected = outside
        protected.write_bytes(PNG)
        asset_name = relative
    before = protected.read_bytes()
    link.symlink_to(outside)
    with pytest.raises(OSError):
        store.asset(asset_name)
    with pytest.raises(OSError):
        store.publish({"zh": {}, "en": {}}, {"logo2": io.BytesIO(PNG + b"edit")})
    assert protected.read_bytes() == before
    assert link.is_symlink()
    assert not (volume / ZH).exists()


@pytest.mark.parametrize("name", ["other.json", "../config.json"])
def test_unknown_asset_is_unavailable(store, name):
    with pytest.raises(FileNotFoundError):
        store.asset(name)


@pytest.mark.parametrize(("value", "expected"), [
    (None, 10), ("bad", 10), ("20.5", 10), ("NaN", 10), ("Infinity", 10),
    ("5", 10), ("20.0", 20), ("100", 100), ("101", 100),
])
def test_upload_limit(value, expected):
    assert upload_limit(value) == expected
