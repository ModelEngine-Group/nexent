# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Inspect a single-image docker save archive without extracting it to disk."""

import hashlib
import json
import re
import tarfile
from pathlib import PurePosixPath

from infrastructure.hosted_image_layers import copy_verified_layer


class ImageArchiveError(ValueError):
    """Invalid or unsupported hosted image archive."""


def inspect_docker_archive(stream, *, architecture: str, max_bytes: int, max_expanded_bytes: int) -> dict:
    """Return metadata verified against the config and uncompressed layer digests."""
    try:
        _bound_archive_headers(stream, max_bytes)
        with tarfile.open(fileobj=stream, mode="r:") as archive:
            return _inspect(archive, architecture, max_bytes, max_expanded_bytes)
    except (tarfile.TarError, OSError, UnicodeError, json.JSONDecodeError, RecursionError,
            KeyError, TypeError, AttributeError) as exc:
        raise ImageArchiveError("invalid_image_archive") from exc


def _bound_archive_headers(stream, max_bytes):
    """Bound extended headers before tarfile reads their declared size into memory."""
    stream.seek(0, 2)
    size = stream.tell()
    if size > max_bytes:
        raise ImageArchiveError("image_too_large")
    stream.seek(0)
    for _ in range(4096):
        header = stream.read(tarfile.BLOCKSIZE)
        if header == bytes(tarfile.BLOCKSIZE):
            stream.seek(0)
            return
        item = tarfile.TarInfo.frombuf(header, "utf-8", "strict")
        if item.size < 0 or (item.type in {tarfile.XHDTYPE, tarfile.XGLTYPE, tarfile.GNUTYPE_LONGNAME,
                                           tarfile.GNUTYPE_LONGLINK} and item.size > 65536):
            raise ImageArchiveError("invalid_archive_entry")
        if item.type == tarfile.GNUTYPE_SPARSE:
            raise ImageArchiveError("invalid_archive_entry")
        next_header = stream.tell() + ((item.size + 511) // 512) * 512
        if next_header > size:
            raise ImageArchiveError("invalid_image_archive")
        stream.seek(next_header)
    raise ImageArchiveError("invalid_archive_entry")


def _inspect(archive, architecture, max_bytes, max_expanded_bytes):
    entries = {}
    expanded_size = 0
    for item in archive:
        name = str(PurePosixPath(item.name))
        if (len(entries) >= 2048 or len(item.name) > 512 or name.startswith("/")
                or ".." in PurePosixPath(name).parts or name in entries
                or (not item.isdir() and not item.isreg()) or item.sparse):
            raise ImageArchiveError("invalid_archive_entry")
        expanded_size += item.size
        if expanded_size > max_bytes:
            raise ImageArchiveError("image_too_large")
        entries[name] = item

    def read_json(name):
        record = entries[name]
        if not record.isreg() or not 0 < record.size <= 2 * 1024 * 1024:
            raise ImageArchiveError("invalid_image_metadata")
        with archive.extractfile(record) as body:
            return body.read()

    manifest = json.loads(read_json("manifest.json"))
    if not isinstance(manifest, list) or len(manifest) != 1:
        raise ImageArchiveError("single_image_required")
    config_bytes = read_json(manifest[0]["Config"])
    config = json.loads(config_bytes)
    if config["os"] != "linux" or config["architecture"] != architecture:
        raise ImageArchiveError("unsupported_image_platform")
    if config["config"].get("Labels", {}).get("io.nexent.hosted.contract") != "v1":
        raise ImageArchiveError("unsupported_image_contract")
    layers = manifest[0]["Layers"]
    expected = config["rootfs"]["diff_ids"]
    if (not isinstance(layers, list) or not isinstance(expected, list)
            or len(layers) != len(expected) or not 0 < len(layers) <= 128):
        raise ImageArchiveError("invalid_image_layers")
    remaining = max_expanded_bytes
    for name, digest in zip(layers, expected):
        if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise ImageArchiveError("invalid_layer_digest")
        layer = entries[name]
        if not layer.isreg():
            raise ImageArchiveError("invalid_image_layers")
        with archive.extractfile(layer) as body:
            try:
                remaining -= copy_verified_layer(body, digest, remaining)
            except ValueError as exc:
                raise ImageArchiveError(str(exc)) from exc
    return {
        "image_id": "sha256:" + hashlib.sha256(config_bytes).hexdigest(),
        "architecture": architecture,
        "declared_contract_version": "v1",
    }
