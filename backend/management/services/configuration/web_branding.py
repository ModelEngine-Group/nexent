# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read and update the current branding files on the project configuration volume."""

import fcntl
import hashlib
import json
import os
import shutil
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO


LOCALES = {"zh": "locales/zh/custom.json", "en": "locales/en/custom.json"}
SYSTEM_LOGO = "modelengine-logo.png"
OPTIONAL_IMAGES = ("home-logo.png", "home-logo.jpg", "browser-tab-logo.png", "browser-tab-logo.jpg")
ASSETS = (SYSTEM_LOGO, "modelengine-logo2.png", *OPTIONAL_IMAGES, *LOCALES.values())
HOME_LOGO_LIMIT = 200 * 1024


@dataclass(frozen=True)
class BrandingAsset:
    content: bytes
    media_type: str


def upload_limit(value) -> int:
    try:
        amount = float(value or 10)
    except (TypeError, ValueError):
        return 10
    return min(100, max(10, int(amount))) if amount.is_integer() else 10


def _read_locale(path: Path, *, repair_from: Path | None = None) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, dict):
            return value
        raise ValueError("Expected a JSON object")
    except ValueError as exc:
        if repair_from is not None:
            return _read_locale(repair_from)
        raise OSError(f"Invalid project branding configuration: {path}") from exc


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
        if key in {"homeLogo", "tabLogo", "FILE_UPLOAD_SIZE_LIMIT", "DISABLE_FILE_PREVIEW"}:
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
        home_name = ""
    for field, name in (("logo", "modelengine-logo2.png"), ("logo2", SYSTEM_LOGO)):
        if field in uploads:
            with (directory / name).open("wb") as output:
                shutil.copyfileobj(uploads[field], output)
    return home_name


class BrandingStore:
    def __init__(self, root: Path, defaults: Path, limit: int, disable_preview: bool = False):
        self.root = root.resolve()
        self.defaults = defaults
        self.limit = limit
        self.disable_preview = disable_preview
        self.pending = self.root / ".nexent-branding-write"

    def _path(self, name: str) -> Path:
        path = self.root / name
        if not path.resolve().is_relative_to(self.root) or (path.exists() and not path.is_file()):
            raise OSError(f"Invalid project branding file: {name}")
        return path

    def _source(self, name: str) -> Path:
        path = self._path(name)
        if path.is_file():
            return path
        if name in OPTIONAL_IMAGES:
            return self._source(SYSTEM_LOGO)
        return self.defaults / name

    def _finish_write(self) -> None:
        # The marker exists only while fixed files are being replaced. Undo an interrupted save.
        expected = {Path("in-progress")}
        for area in ("new", "before"):
            for name in ASSETS:
                path = Path(area, name)
                expected.add(path)
                expected.update(path.parents)
        if self.pending.is_symlink() or not self.pending.is_dir() or any(
            entry.is_symlink() or entry.relative_to(self.pending) not in expected for entry in self.pending.rglob("*")
        ):
            raise OSError("Unexpected contents in the temporary branding directory")
        if (self.pending / "in-progress").exists():
            for name in ASSETS:
                original = self.pending / "before" / name
                if original.is_file():
                    os.replace(original, self._path(name))
                elif original.is_dir():
                    self._path(name).unlink(missing_ok=True)
        shutil.rmtree(self.pending)

    @contextmanager
    def _lock(self, mode: int) -> Iterator[None]:
        self.root.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, mode)
            if self.pending.exists():
                if mode == fcntl.LOCK_SH:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                if self.pending.exists():
                    self._finish_write()
            yield
        finally:
            os.close(fd)

    def asset(self, name: str) -> BrandingAsset:
        if name not in ASSETS:
            raise FileNotFoundError("Unknown branding asset")
        with self._lock(fcntl.LOCK_SH):
            path = self._source(name)
            if name in LOCALES.values():
                data = _read_locale(path)
                data["FILE_UPLOAD_SIZE_LIMIT"] = self.limit
                data["DISABLE_FILE_PREVIEW"] = self.disable_preview
                return BrandingAsset(json.dumps(data, ensure_ascii=False).encode("utf-8"),
                                     "application/json; charset=utf-8")
            return BrandingAsset(path.read_bytes(), "image/jpeg" if path.suffix == ".jpg" else "image/png")

    def _replace_files(self, staged: Path, names: list[str]) -> None:
        for name in names:
            target = self._path(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            original = self.pending / "before" / name
            original.parent.mkdir(parents=True, exist_ok=True)
            if target.is_file():
                shutil.copy2(target, original)
            else:
                original.mkdir()  # This target did not exist before the save.
        marker = self.pending / "in-progress"
        marker.touch()
        for name in names:
            source = staged / name
            if source.is_file():
                os.replace(source, self._path(name))
            else:
                self._path(name).unlink(missing_ok=True)
        marker.unlink()

    def publish(self, locales: dict, uploads: Mapping[str, BinaryIO], *, remove_home=False) -> None:
        with self._lock(fcntl.LOCK_EX):
            self.pending.mkdir()
            try:
                staged = self.pending / "new"
                staged.mkdir()
                home = _write_images(staged, uploads, remove_home)
                for locale, name in LOCALES.items():
                    original = _read_locale(self._source(name), repair_from=self.defaults / name)
                    data = _merge_locale(original, locales[locale], locale)
                    if home is not None:
                        data["homeLogo"] = home
                    data["FILE_UPLOAD_SIZE_LIMIT"] = self.limit
                    data["DISABLE_FILE_PREVIEW"] = self.disable_preview
                    _write_json(staged / name, data)
                names = [name for name in ASSETS if (staged / name).is_file()]
                if home == "":
                    names.extend(("home-logo.png", "home-logo.jpg"))
                self._replace_files(staged, names)
            finally:
                self._finish_write()


def configured_store() -> BrandingStore:
    from contracts.constants.environment import (
        DISABLE_FILE_PREVIEW,
        FILE_UPLOAD_SIZE_LIMIT,
        PROJECT_CONFIG_DIR,
    )

    defaults = Path(__file__).resolve().parents[4] / "frontend/public"
    return BrandingStore(PROJECT_CONFIG_DIR, defaults, upload_limit(FILE_UPLOAD_SIZE_LIMIT),
                         disable_preview=DISABLE_FILE_PREVIEW)
