# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Time and size based log rotation for both standalone and shared services."""

import logging
import re
from collections.abc import Iterator
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path


class HybridRotatingFileHandler(TimedRotatingFileHandler):
    """A handler that rotates on both time and size, whichever comes first.

    Rotation is triggered when EITHER:
      - The configured interval (LOG_ROTATION_INTERVAL days at midnight) has elapsed, OR
      - The current file exceeds LOG_MAX_BYTES.

    This avoids the common issue where a large log file grows unbounded between
    two rotation time windows.
    """

    def __init__(
        self,
        filename: str | Path,
        interval: int = 1,
        backupCount: int = 0,
        maxBytes: int = 0,
        **kwargs,
    ):
        self._max_bytes = maxBytes
        super().__init__(filename, interval=interval, backupCount=backupCount, **kwargs)

    def shouldRollover(self, record: logging.LogRecord) -> int:
        """Return > 0 if rollover needed, 0 otherwise."""
        # Check time-based rollover first (inherited from TimedRotatingFileHandler)
        time_check = super().shouldRollover(record)
        if time_check:
            return time_check

        # Check size-based rollover
        if self._max_bytes <= 0:
            return 0

        try:
            pos = self.stream.tell()
            if pos >= self._max_bytes:
                return 1
        except Exception:
            pass

        return 0

    def doRollover(self):
        self.mode = "a"
        super().doRollover()


class SequencedHybridRotatingFileHandler(HybridRotatingFileHandler):
    """Retain distinct archives when midnight rotation also triggers on size."""

    _archive_suffix = re.compile(r"\d{4}-\d{2}-\d{2}\.\d{12}", re.ASCII)

    def _existing_archives(self) -> Iterator[tuple[str, Path]]:
        log = Path(self.baseFilename)
        prefix = f"{log.name}."
        for archive in log.parent.iterdir():
            if archive.name.startswith(prefix) and archive.is_file():
                yield archive.name.removeprefix(prefix), archive

    def rotation_filename(self, default_name: str) -> str:
        prefix = f"{default_name.rsplit('.', 1)[1]}."
        previous = max(
            (int(suffix.removeprefix(prefix)) for suffix, _ in self._existing_archives()
             if suffix.startswith(prefix) and self._archive_suffix.fullmatch(suffix)),
            default=0,
        )
        return f"{default_name}.{previous + 1:012d}"

    def getFilesToDelete(self) -> list[str]:
        if self.backupCount <= 0:
            return []

        legacy = []
        dated = []
        for suffix, archive in self._existing_archives():
            if suffix.isascii() and suffix.isdecimal():
                legacy.append((int(suffix), archive))
            elif self._archive_suffix.fullmatch(suffix):
                dated.append(archive)

        # Older size-only backups used .1 for the newest file.
        ordered = [archive for _, archive in sorted(legacy, reverse=True)] + sorted(dated)
        return [str(archive) for archive in ordered[:-self.backupCount]]
