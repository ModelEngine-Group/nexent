# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compact OTLP metadata between read steps without retaining body previews."""

import json
import zlib

from nexent.monitor.trajectory.bodies import ArchivedText
from nexent.monitor.trajectory.reader import TEXT_REFERENCE_BYTES, Text


def _pack(value, bodies):
    # Wrap source arrays so archive data can never masquerade as a text reference.
    if isinstance(value, list):
        return [[_pack(item, bodies) for item in value]]
    if isinstance(value, dict):
        return {key: _pack(item, bodies) for key, item in value.items()}
    if isinstance(value, ArchivedText):
        bodies.append(value)
        return [len(bodies) - 1, None]
    if isinstance(value, Text):
        return [value, value.start, value.end, value.byte_count, value.char_count, value.digest]
    return value


def _unpack(value, bodies):
    if isinstance(value, dict):
        return {key: _unpack(item, bodies) for key, item in value.items()}
    if not isinstance(value, list):
        return value
    if len(value) == 1:
        return [_unpack(item, bodies) for item in value[0]]
    if len(value) == 2:
        return bodies[value[0]]
    preview, start, end, byte_count, char_count, digest = value
    return Text(preview, start=start, end=end, byte_count=byte_count, char_count=char_count, digest=digest)


class SpanIndex:
    """Decode one span at a time for each pass of the existing subtree projection."""

    def __init__(self, check, attributes):
        self.check = check
        self.attributes = attributes
        self.records = {}

    def __contains__(self, key):
        return key in self.records

    def __setitem__(self, key, pair):
        span, _ = pair
        bodies = []
        encoded = json.dumps(_pack(span, bodies), ensure_ascii=False, separators=(",", ":")).encode()
        packed = zlib.compress(encoded, level=1)
        self.check(retained=len(packed) + len(key.encode()) * 4 + 256 + len(bodies) * TEXT_REFERENCE_BYTES * 2)
        self.records[key] = (packed, bodies)

    def __getitem__(self, key):
        self.check()
        packed, bodies = self.records[key]
        span = _unpack(json.loads(zlib.decompress(packed)), bodies)
        return span, self.attributes(span.get("attributes", []))

    def items(self):
        for key in self.records:
            yield key, self[key]

    def values(self):
        for key in self.records:
            yield self[key]
