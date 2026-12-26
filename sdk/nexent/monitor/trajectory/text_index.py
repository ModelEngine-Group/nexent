# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Bounded, process-local seek points for decoded JSON string byte ranges."""

import os
from array import array
from bisect import bisect_right
from functools import lru_cache
from threading import Lock

STRIDE = 1024 * 1024
_MAX_POINTS = 4096


def file_stamp(fd):
    """Treat an unavailable file identity as a cache miss."""
    try:
        stat = os.fstat(fd)
    except (OSError, TypeError, ValueError):
        return None
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


class TextIndex:
    """Pair decoded offsets with physical positions just before a whole character."""

    def __init__(self):
        self._lock = Lock()
        self._decoded = array("Q")
        self._raw = array("Q")
        self._stride = STRIDE
        self.next_point = STRIDE

    def record(self, decoded, raw):
        with self._lock:
            # A concurrent reader can have extended the index since lookup.
            if decoded < self.next_point:
                return self.next_point
            if len(self._decoded) == _MAX_POINTS:
                self._decoded = self._decoded[1::2]
                self._raw = self._raw[1::2]
                self._stride *= 2
            self._decoded.append(decoded)
            self._raw.append(raw)
            self.next_point = (decoded // self._stride + 1) * self._stride
            return self.next_point

    def publish(self, completed):
        """Adopt a private index only when it extends an existing prefix."""
        with self._lock:
            if completed.next_point > self.next_point:
                self._decoded, self._raw = completed._decoded, completed._raw
                self._stride, self.next_point = completed._stride, completed.next_point

    def locate(self, offset, start):
        with self._lock:
            pos = bisect_right(self._decoded, offset) - 1
            if pos < 0:
                return 0, start
            return self._decoded[pos], self._raw[pos]


# At most 64 * 4,096 pairs of uint64 positions (~4 MiB), no contents or handles.
@lru_cache(maxsize=64)
def text_index(stamp, start, end):
    return TextIndex()
