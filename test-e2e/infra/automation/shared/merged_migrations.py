# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read historical source sections out of the consolidated release bundles."""

import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
MERGED = ROOT / "deploy/sql/migrations/v2.9.0_merged_migrations.sql"


def merged_migration_sql(section: str) -> str:
    """Return the named section body, byte-for-byte with the historical file.

    The bundle carries each source's leading copyright line once at the top,
    so the returned body omits that line; SQL semantics are unchanged.
    """
    marker = f"-- Source migration: {section}"
    matches = [
        path.read_text(encoding="utf-8")
        for path in MERGED.parent.glob("*_merged_migrations.sql")
        if marker + "\n" in path.read_text(encoding="utf-8")
    ]
    if len(matches) != 1 or matches[0].count(marker + "\n") != 1:
        raise ValueError(f"Expected one bundled source section: {section}")
    text = matches[0]
    start = text.index(marker)
    end = text.find("-- Source migration: ", start + len(marker))
    block = text[start:] if end == -1 else text[start:end]
    # Drop the two section header lines; keep the body exactly.
    return block.split("\n", 2)[2]


def merged_migration_bytes(section: str) -> bytes:
    """Reconstruct an original source file and verify its recorded checksum."""
    marker = f"-- Source migration: {section}".encode()
    matches = [
        path.read_bytes()
        for path in MERGED.parent.glob("*_merged_migrations.sql")
        if marker + b"\n" in path.read_bytes()
    ]
    if len(matches) != 1 or matches[0].count(marker + b"\n") != 1:
        raise ValueError(f"Expected one bundled source section: {section}")
    raw = matches[0]
    start = raw.index(marker) + len(marker) + 1
    end = raw.find(b"-- Source migration: ", start)
    checksum_line, body = raw[start:end if end != -1 else len(raw)].split(b"\n", 1)
    checksum = checksum_line.removeprefix(b"-- Source SHA-256: ").strip().decode()
    # Consolidation expands psql's relative include at its original execution
    # point. Undo only those marked expansions when checking source identity.
    body = re.sub(
        rb"(?ms)^-- Begin expanded include: ([^\r\n]+)\n.*?^-- End expanded include: \1\n",
        lambda match: b"\\ir " + match[1] + b"\n",
        body,
    )
    header = raw.splitlines()[0]
    for ending in (b"\n", b"\r\n"):
        for separator in (b"\n", b"\n\n", b""):
            if separator and not body.endswith(separator):
                continue
            source = header + ending + (body[:-len(separator)] if separator else body)
            if hashlib.sha256(source).hexdigest() == checksum:
                return source
    raise ValueError(f"Bundled source checksum mismatch: {section}")
