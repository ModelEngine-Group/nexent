# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify the exact legacy Skill source backfill and its repeatability."""

import sqlite3
from contextlib import closing
from pathlib import Path


def _migration_sql(path):
    """Read the original SQL section from the v2.10 release bundle."""
    text = path.with_name("v2.10.0_merged_migrations.sql").read_text(encoding="utf-8")
    marker = f"-- Source migration: {path.name}\n"
    section = text.split(marker, 1)[1].split("-- Source migration: ", 1)[0]
    return section.split("\n", 1)[1]


MIGRATION = (
    Path(__file__).resolve().parents[3]
    / "deploy/sql/migrations/v2.9.2_004_normalize_custom_skill_source.sql"
)


def test_migration_normalizes_only_exact_legacy_skill_sources():
    rows = [
        (1, "tenant-a", "自定义", "N"),
        (2, "tenant-b", "官方", "N"),
        (3, "tenant-b", "导入", "N"),
        (4, "tenant-a", "自定义", "Y"),
        (5, "tenant-b", "官方", "Y"),
        (6, "tenant-a", "导入", "Y"),
        (7, "tenant-a", "custom", "N"),
        (8, "tenant-a", "official", "N"),
        (9, "tenant-a", "import", "N"),
        (10, "tenant-a", "repository", "N"),
        (11, "tenant-a", "upload", "N"),
        (12, "tenant-a", "自定义扩展", "N"),
        (13, "tenant-a", "非官方", "N"),
        (14, "tenant-a", "导入副本", "N"),
        (15, "tenant-a", None, "N"),
    ]
    expected = [
        (1, "tenant-a", "custom", "N"),
        (2, "tenant-b", "official", "N"),
        (3, "tenant-b", "import", "N"),
        (4, "tenant-a", "custom", "Y"),
        (5, "tenant-b", "official", "Y"),
        (6, "tenant-a", "import", "Y"),
        *rows[6:],
    ]
    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("ATTACH DATABASE ':memory:' AS nexent")
        database.execute(
            "CREATE TABLE nexent.ag_skill_info_t "
            "(skill_id INTEGER PRIMARY KEY, tenant_id TEXT, source TEXT, delete_flag TEXT)"
        )
        database.executemany("INSERT INTO nexent.ag_skill_info_t VALUES (?, ?, ?, ?)", rows)
        migration = _migration_sql(MIGRATION)
        database.executescript(migration)

        assert database.total_changes == len(rows) + 6
        assert database.execute("SELECT * FROM nexent.ag_skill_info_t ORDER BY skill_id").fetchall() == expected

        database.executescript(migration)

        assert database.total_changes == len(rows) + 6
        assert database.execute("SELECT * FROM nexent.ag_skill_info_t ORDER BY skill_id").fetchall() == expected
