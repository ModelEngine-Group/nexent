# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Load one checked models.dev JSON snapshot and the Nexent compatibility data."""

import hashlib
import json
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Literal, Mapping

from pydantic import Field, HttpUrl, ValidationError

from nexent.core.model_service.profiles.contracts import NonBlankString, ProfileContract

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_NAME = "catalog.json"
SourceKind = Literal["model", "provider", "provider_model"]


class SourceReadError(ValueError):
    """Report source failures without including source contents."""

    def __init__(self, category: str, file_path: str, source_kind: str = "manifest"):
        self.category = category
        self.file_path = file_path
        self.source_kind = source_kind
        self.source_path = ""
        self.rule_id = "models_dev_catalog_v1"
        super().__init__(f"{category}: {source_kind}: {file_path}")


class LocalSource(ProfileContract):
    kind: Literal["provider"]
    path: NonBlankString
    content_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    origin: Literal["nexent"]
    source_revision: NonBlankString
    source_url: HttpUrl


class SourceManifest(ProfileContract):
    schema_version: Literal[2]
    source_schema_ref: Literal["models_dev_catalog_v1"]
    upstream_url: Literal["https://models.dev/catalog.json"]
    upstream_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    upstream_revision: NonBlankString
    upstream_archive_url: HttpUrl
    upstream_archive_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    selection: dict[SourceKind, list[NonBlankString]]
    local_sources: list[LocalSource]


class CompatibilityEntry(ProfileContract):
    kind: SourceKind
    key: NonBlankString
    local_entry: bool = False
    omit: list[NonBlankString] = Field(default_factory=list)
    values: dict[str, object] = Field(default_factory=dict)
    retain_fields: dict[Literal["limit", "modalities"], list[NonBlankString]] = Field(default_factory=dict)
    retain_reasoning_options: list[Literal["toggle", "effort", "budget_tokens"]] = Field(default_factory=list)


class Compatibility(ProfileContract):
    revision: NonBlankString
    evidence: NonBlankString
    entries: list[CompatibilityEntry]


@dataclass(frozen=True)
class FieldOrigin:
    source_kind: str
    file_path: str
    source_path: str
    content_sha256: str


@dataclass(frozen=True)
class SourceDocument:
    kind: SourceKind
    key: str
    file_path: str
    content_sha256: str
    data: Mapping[str, object]
    origin: str = "models_dev"
    source_revision: str | None = None
    source_url: str | None = None
    compatibility_fields: frozenset[str] = field(default_factory=frozenset)
    compatibility_sha256: str | None = None


@dataclass(frozen=True)
class SourceInventory:
    upstream_revision: str
    source_schema_ref: str
    manifest_sha256: str
    documents: tuple[SourceDocument, ...]


def _freeze(value: object) -> object:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _read(root: Path, path: str, kind: str) -> bytes:
    try:
        candidate = (root / path).resolve()
        if not candidate.is_relative_to(root):
            raise SourceReadError("SOURCE_PATH_OUTSIDE_ROOT", path, kind)
        return candidate.read_bytes()
    except (OSError, RuntimeError):
        raise SourceReadError("SOURCE_FILE_UNAVAILABLE", path, kind) from None


def _parse(data: bytes, path: str, kind: str) -> dict:
    try:
        return tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise SourceReadError("SOURCE_TOML_INVALID", path, kind) from None


def _fingerprint(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _manifest(data: bytes) -> SourceManifest:
    try:
        return SourceManifest.model_validate(_parse(data, "manifest.toml", "manifest"))
    except ValidationError:
        raise SourceReadError("SOURCE_MANIFEST_INVALID", "manifest.toml") from None


@lru_cache(maxsize=1)
def _bundled_catalog() -> dict:
    return _checked_catalog(ROOT)


def load_catalog_json(root: Path = ROOT) -> dict:
    root = root.resolve()
    return _bundled_catalog() if root == ROOT else _checked_catalog(root)


def _checked_catalog(root: Path) -> dict:
    """Return the published JSON; callers use it as a read-only lookup table."""
    root = root.resolve()
    manifest = _manifest(_read(root, "manifest.toml", "manifest"))
    data = _read(root, SNAPSHOT_NAME, "catalog")
    if _fingerprint(data) != manifest.upstream_sha256:
        raise SourceReadError("SOURCE_DIGEST_MISMATCH", SNAPSHOT_NAME, "catalog")
    try:
        catalog = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        raise SourceReadError("SOURCE_JSON_INVALID", SNAPSHOT_NAME, "catalog") from None
    if not isinstance(catalog, dict) or any(
        not isinstance(catalog.get(key), dict) for key in ("models", "providers")
    ):
        raise SourceReadError("SOURCE_JSON_INVALID", SNAPSHOT_NAME, "catalog")
    return catalog


def _record(catalog: dict, kind: SourceKind, key: str):
    if kind == "model":
        return catalog["models"].get(key)
    provider_key, _, model_key = key.partition("/")
    provider = catalog["providers"].get(provider_key)
    if not isinstance(provider, dict):
        return None
    if kind == "provider":
        return {field: value for field, value in provider.items() if field != "models"}
    models = provider.get("models")
    return models.get(model_key) if isinstance(models, dict) else None


def _compatibility_values(record: dict, exception: CompatibilityEntry) -> dict:
    values = dict(exception.values)
    error = SourceReadError("SOURCE_COMPATIBILITY_INVALID", "compatibility.toml", exception.kind)
    error.source_path = exception.key
    for field, retained_keys in exception.retain_fields.items():
        source = record.get(field)
        replacement = values.get(field, {})
        if not isinstance(source, dict) or not isinstance(replacement, dict):
            raise error
        if not set(retained_keys) <= source.keys() or set(retained_keys) & replacement.keys():
            raise error
        values[field] = {**{key: source[key] for key in retained_keys}, **replacement}
    if exception.retain_reasoning_options:
        source = record.get("reasoning_options")
        replacement = values.get("reasoning_options", [])
        if not isinstance(source, list) or not isinstance(replacement, list):
            raise error
        options = {item.get("type"): item for item in source if isinstance(item, dict)
                   and isinstance(item.get("type"), str)}
        if not set(exception.retain_reasoning_options) <= options.keys():
            raise error
        values["reasoning_options"] = replacement + [options[mode] for mode in exception.retain_reasoning_options]
    return values


def _selected_document(catalog, kind, key, digest, exception, compatibility, compatibility_digest):
    record = _record(catalog, kind, key)
    local = exception is not None and exception.local_entry
    expected_id = key.partition("/")[2] if kind == "provider_model" else key
    category = None
    if record is None and not local:
        category = "SOURCE_RECORD_MISSING"
    elif record is not None and (local or not isinstance(record, dict) or record.get("id") != expected_id):
        category = "SOURCE_RECORD_INVALID"
    if category:
        error = SourceReadError(category, SNAPSHOT_NAME, kind)
        error.source_path = key
        raise error
    data = dict(record or {})
    overrides = _compatibility_values(data, exception) if exception else {}
    if exception:
        for name in exception.omit:
            data.pop(name, None)
        data.update(overrides)
    if local:
        return SourceDocument(
            kind, key, "compatibility.toml", compatibility_digest, _freeze(data),
            "nexent", compatibility.revision,
        )
    return SourceDocument(
        kind, key, SNAPSHOT_NAME, digest, _freeze(data),
        compatibility_fields=frozenset(overrides),
        compatibility_sha256=compatibility_digest if exception else None,
    )


def read_inventory(root: Path) -> SourceInventory:
    """Read selected records atomically with explicit local overrides."""
    root = root.resolve()
    manifest_bytes = _read(root, "manifest.toml", "manifest")
    manifest = _manifest(manifest_bytes)
    catalog = load_catalog_json(root)
    local_bytes = _read(root, "compatibility.toml", "compatibility")
    local_digest = _fingerprint(local_bytes)
    try:
        compatibility = Compatibility.model_validate(_parse(local_bytes, "compatibility.toml", "compatibility"))
    except ValidationError:
        raise SourceReadError("SOURCE_COMPATIBILITY_INVALID", "compatibility.toml") from None
    exceptions = {(entry.kind, entry.key): entry for entry in compatibility.entries}
    selected = [(kind, key) for kind, keys in manifest.selection.items() for key in keys]
    if len(set(selected)) != len(selected) or len(exceptions) != len(compatibility.entries):
        raise SourceReadError("SOURCE_DUPLICATE", "manifest.toml")
    if not exceptions.keys() <= set(selected):
        raise SourceReadError("SOURCE_COMPATIBILITY_ORPHAN", "compatibility.toml")
    documents = [
        _selected_document(catalog, kind, key, manifest.upstream_sha256, exceptions.get((kind, key)),
                           compatibility, local_digest)
        for kind, key in selected
    ]
    for entry in manifest.local_sources:
        parts = entry.path.split("/")
        if len(parts) != 3 or parts[0] != "providers" or parts[2] != "provider.toml":
            raise SourceReadError("SOURCE_KIND_PATH_MISMATCH", entry.path, entry.kind)
        key = parts[1]
        if (entry.kind, key) in selected:
            raise SourceReadError("SOURCE_DUPLICATE", entry.path, entry.kind)
        selected.append((entry.kind, key))
        data = _read(root, entry.path, entry.kind)
        if _fingerprint(data) != entry.content_sha256:
            raise SourceReadError("SOURCE_DIGEST_MISMATCH", entry.path, entry.kind)
        documents.append(SourceDocument(entry.kind, key, entry.path, entry.content_sha256,
                                        _freeze(_parse(data, entry.path, entry.kind)), "nexent",
                                        entry.source_revision, str(entry.source_url)))
    from nexent.core.model_service.profiles._models_dev.validation import validate_source_document

    for document in documents:
        validate_source_document(document)
    return SourceInventory(manifest.upstream_revision, manifest.source_schema_ref,
                           _fingerprint(manifest_bytes + local_bytes), tuple(documents))
