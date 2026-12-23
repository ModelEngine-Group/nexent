# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify the exact legacy Skill source backfill and its repeatability."""

import sqlite3
from contextlib import closing
from pathlib import Path

MIGRATION = (
    Path(__file__).resolve().parents[3]
    / "deploy/sql/migrations/v2.9.2_004_normalize_custom_skill_source.sql"
)


def test_migration_normalizes_only_exact_legacy_custom_sources():
    rows = [
        (1, "tenant-a", "自定义", "N"),
        (2, "tenant-b", "自定义", "N"),
        (3, "tenant-b", "自定义", "Y"),
        (4, "tenant-a", "custom", "N"),
        (5, "tenant-a", "official", "N"),
        (6, "tenant-a", "官方", "N"),
        (7, "tenant-a", "导入", "N"),
        (8, "tenant-a", "repository", "N"),
        (9, "tenant-a", "自定义扩展", "N"),
        (10, "tenant-a", None, "N"),
    ]
    expected = [
        (1, "tenant-a", "custom", "N"),
        (2, "tenant-b", "custom", "N"),
        (3, "tenant-b", "custom", "Y"),
        *rows[3:],
    ]
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("ATTACH DATABASE ':memory:' AS nexent")
        database.execute(
            "CREATE TABLE nexent.ag_skill_info_t "
            "(skill_id INTEGER PRIMARY KEY, tenant_id TEXT, source TEXT, delete_flag TEXT)"
        )
        database.executemany("INSERT INTO nexent.ag_skill_info_t VALUES (?, ?, ?, ?)", rows)
        migration = MIGRATION.read_text(encoding="utf-8")
        database.executescript(migration)

        assert database.total_changes == len(rows) + 3
        assert database.execute("SELECT * FROM nexent.ag_skill_info_t ORDER BY skill_id").fetchall() == expected

        database.executescript(migration)

        assert database.total_changes == len(rows) + 3
        assert database.execute("SELECT * FROM nexent.ag_skill_info_t ORDER BY skill_id").fetchall() == expected
