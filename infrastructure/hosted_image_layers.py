# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify the uncompressed Docker layer identity across archive formats."""

import gzip
import hashlib
import hmac
from contextlib import ExitStack

import zstandard


def copy_verified_layer(stream, expected_diff_id: str, remaining_bytes: int, output=None) -> int:
    signature = stream.read(4)
    stream.seek(0)
    total = 0
    digest = hashlib.sha256()
    with ExitStack() as resources:
        if signature.startswith(b"\x1f\x8b"):
            reader = resources.enter_context(gzip.GzipFile(fileobj=stream))
        elif signature == b"\x28\xb5\x2f\xfd":
            reader = resources.enter_context(zstandard.ZstdDecompressor(max_window_size=131072).stream_reader(
                stream, read_across_frames=True, closefd=False,
            ))
        else:
            reader = stream
        try:
            while chunk := reader.read(min(1024 * 1024, max(1, remaining_bytes - total + 1))):
                total += len(chunk)
                if total > remaining_bytes:
                    raise ValueError("expanded_image_too_large")
                digest.update(chunk)
                if output is not None:
                    output.write(chunk)
        except (OSError, EOFError, zstandard.ZstdError) as exc:
            raise ValueError("invalid_compressed_layer") from exc
    if not hmac.compare_digest("sha256:" + digest.hexdigest(), expected_diff_id):
        raise ValueError("layer_digest_mismatch")
    return total
