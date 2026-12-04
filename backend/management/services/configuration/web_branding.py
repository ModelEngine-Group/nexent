# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Publish complete, immutable project branding snapshots on the configured volume."""

import fcntl
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4


LOCALES = {"zh": "locales/zh/custom.json", "en": "locales/en/custom.json"}
SYSTEM_LOGO = "modelengine-logo.png"
OPTIONAL_IMAGES = ("home-logo.png", "home-logo.jpg", "browser-tab-logo.png", "browser-tab-logo.jpg")
ASSETS = (SYSTEM_LOGO, "modelengine-logo2.png", *OPTIONAL_IMAGES, *LOCALES.values())
HOME_LOGO_LIMIT = 200 * 1024
REVISION = re.compile(r"[0-9a-f]{32}")
logger = logging.getLogger(__name__)


class BrandingConflict(Exception):
    """The editor no longer holds the current version."""


@dataclass(frozen=True)
class BrandingAsset:
    path: Path
    media_type: str
    revision: str


def upload_limit(value) -> int:
    try:
        amount = float(value or 10)
    except (TypeError, ValueError):
        return 10
    return min(100, max(10, int(amount))) if amount.is_integer() else 10


def _read_locale(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _merge_locale(original: dict, changes: dict, locale: str) -> dict:
    if not isinstance(changes, dict):
        raise ValueError("Locale configuration must be an object")
    limits = (20, 50) if locale == "zh" else (50, 100)
    for key, limit in zip(("productName", "homeTitle", "tabTitle"), (*limits, limits[1])):
        if key in changes:
            value = changes[key]
            if not isinstance(value, str) or len(value.strip().encode("utf-16-le", "surrogatepass")) // 2 > limit:
                raise ValueError("Invalid branding title")
    result = original.copy()
    for key in original.keys() & changes.keys():
        if key in {"homeLogo", "tabLogo", "FILE_UPLOAD_SIZE_LIMIT"}:
            continue
        if key in {"productName", "homeTitle", "tabTitle"}:
            result[key] = changes[key].strip()
        elif changes[key]:
            result[key] = changes[key]
    title = changes.get("homeTitle", changes.get("tabTitle"))
    if title is not None:
        result["homeTitle"] = title.strip()
    return result


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_images(directory: Path, uploads: Mapping[str, BinaryIO], remove_home: bool) -> str | None:
    home = uploads.get("homeLogo") or uploads.get("tabLogo")
    home_name = None
    if home is not None:
        data = home.read(HOME_LOGO_LIMIT + 1)
        if len(data) > HOME_LOGO_LIMIT:
            raise ValueError("Homepage logo exceeds 200KB")
        if data.startswith(bytes.fromhex("89504e470d0a1a0a")):
            home_name = "home-logo.png"
        elif data.startswith(bytes.fromhex("ffd8ff")):
            home_name = "home-logo.jpg"
        else:
            raise ValueError("Homepage logo must be PNG or JPEG")
        (directory / home_name).write_bytes(data)
        home_name += "?v=" + hashlib.sha256(data).hexdigest()[:12]
    elif remove_home:
        for name in ("home-logo.png", "home-logo.jpg"):
            (directory / name).unlink(missing_ok=True)
        home_name = ""
    for field, name in (("logo", "modelengine-logo2.png"), ("logo2", SYSTEM_LOGO)):
        if field in uploads:
            with (directory / name).open("wb") as output:
                shutil.copyfileobj(uploads[field], output)
    return home_name


class BrandingStore:
    def __init__(self, root: Path, defaults: Path, limit: int):
        self.defaults = defaults
        self.limit = limit
        self.state = root / ".web-branding"
        self.versions = self.state / "versions"
        self.pointer = self.state / "current"

    @contextmanager
    def _lock(self) -> Iterator[None]:
        self.versions.mkdir(parents=True, exist_ok=True)
        with (self.state / "publish.lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def _current(self) -> str | None:
        try:
            revision = self.pointer.read_text(encoding="ascii").strip()
        except FileNotFoundError:
            return None
        if not REVISION.fullmatch(revision) or not (self.versions / revision).is_dir():
            raise OSError("Invalid project branding version")
        return revision

    def _activate(self, revision: str):
        pending = self.pointer.with_suffix(".new")
        pending.write_text(revision, encoding="ascii")
        os.replace(pending, self.pointer)

    def _prune(self, current: str, previous: str | None):
        # Keep the previous release and allow open pages one day to fetch pinned assets.
        cutoff = time.time() - 86400
        try:
            for entry in self.versions.iterdir():
                if (entry.name not in (current, previous) and REVISION.fullmatch(entry.name)
                        and not entry.is_symlink() and entry.is_dir() and entry.stat().st_mtime < cutoff):
                    shutil.rmtree(entry)
        except OSError:
            logger.warning("Failed to prune superseded branding snapshots", exc_info=True)

    @contextmanager
    def _stage(self, source: Path, revision: str):
        previous = self._current()
        with tempfile.TemporaryDirectory(dir=self.state) as temporary:
            stage = Path(temporary)
            for name in ASSETS:
                if (source / name).is_file():
                    target = stage / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source / name, target)
            yield stage
            version = self.versions / revision
            stage.rename(version)
            try:
                self._activate(revision)
            except OSError:
                shutil.rmtree(version)
                raise
            self._prune(revision, previous)

    def _has_configured_limit(self, revision: str) -> bool:
        return (self.versions / revision / "upload-limit").read_text() == str(self.limit)

    def _initialize_locked(self) -> str:
        current = self._current()
        if current and self._has_configured_limit(current):
            return current
        source = self.versions / current if current else self.defaults
        revision = uuid4().hex
        with self._stage(source, revision) as stage:
            for name in LOCALES.values():
                file = stage / name
                data = _read_locale(file if file.is_file() else self.defaults / name)
                data["FILE_UPLOAD_SIZE_LIMIT"] = self.limit
                _write_json(file, data)
            (stage / "upload-limit").write_text(str(self.limit))
        return revision

    def initialize(self) -> str:
        """Use packaged defaults on first access and retain published customizations."""
        current = self._current()
        if current and self._has_configured_limit(current):
            return current
        with self._lock():
            return self._initialize_locked()

    def asset(self, name: str, revision: str | None = None) -> BrandingAsset:
        if name not in ASSETS:
            raise FileNotFoundError("Unknown branding asset")
        if revision is None:
            revision = self.initialize()
        if not REVISION.fullmatch(revision) or not (self.versions / revision).is_dir():
            raise FileNotFoundError("Unknown branding version")
        directory = self.versions / revision
        path = directory / name
        if not path.is_file():
            fallback = SYSTEM_LOGO if name in OPTIONAL_IMAGES else name
            path = directory / fallback
            if not path.is_file():
                path = self.defaults / fallback
        if not path.is_file():
            raise FileNotFoundError("Branding asset unavailable")
        media_type = {".png": "image/png", ".jpg": "image/jpeg", ".json": "application/json; charset=utf-8"}
        return BrandingAsset(path, media_type[path.suffix], revision)

    def publish(self, locales: dict, uploads: Mapping[str, BinaryIO], *, remove_home=False, if_match=None) -> str:
        with self._lock():
            old = self._initialize_locked()
            if if_match and if_match not in ("*", f'"{old}"'):
                raise BrandingConflict
            revision = uuid4().hex
            with self._stage(self.versions / old, revision) as stage:
                config = {}
                for locale, name in LOCALES.items():
                    file = stage / name
                    original = _read_locale(file if file.is_file() else self.defaults / name)
                    config[locale] = _merge_locale(original, locales[locale], locale)
                home = _write_images(stage, uploads, remove_home)
                for locale, name in LOCALES.items():
                    if home is not None:
                        config[locale]["homeLogo"] = home
                    _write_json(stage / name, config[locale])
                (stage / "upload-limit").write_text(str(self.limit))
            return revision


def configured_store() -> BrandingStore:
    from contracts.constants.environment import FILE_UPLOAD_SIZE_LIMIT, PROJECT_CONFIG_DIR

    defaults = Path(__file__).resolve().parents[4] / "frontend/public"
    return BrandingStore(PROJECT_CONFIG_DIR, defaults, upload_limit(FILE_UPLOAD_SIZE_LIMIT))
