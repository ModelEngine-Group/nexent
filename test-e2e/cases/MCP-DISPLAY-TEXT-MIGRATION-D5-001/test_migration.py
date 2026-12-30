# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Execute the actual display-text migration SQL in a run-owned PostgreSQL container."""

import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from shared.merged_migrations import merged_migration_sql

pytestmark = [pytest.mark.case_id("MCP-DISPLAY-TEXT-MIGRATION-D5-001"), pytest.mark.stage("D5")]

ROOT = Path(__file__).resolve().parents[3]
MIGRATION_SQL = merged_migration_sql((ROOT / "deploy/sql/migrations/v2.10_021_tool_display_text.sql").name)

EXPECTED_TOOLS = {
    "aidp_search", "analyze_audio", "analyze_image", "analyze_text_file", "analyze_video",
    "create_directory", "create_file", "datamate_search", "deepseek_search", "delete_directory",
    "delete_file", "dify_search", "download_from_s3", "exa_search", "get_email",
    "haotian_search", "idata_search", "ind_aidp_search", "knowledge_base_search", "linkup_search",
    "list_directory", "move_item", "mssql_database", "mysql_database", "parallel_executor",
    "postgres_database", "ragflow_search", "read_file", "search_memory", "send_email",
    "store_memory", "tavily_search", "terminal", "upload_to_s3",
}
EXPECTED_COLUMNS = {
    "tool_display_text_id", "tool_id", "tool_name", "locale", "display_name",
    "display_description", "name_source", "description_source", "create_time", "update_time",
    "created_by", "updated_by", "delete_flag",
}
EXPECTED_INDEXES = {
    "idx_tool_display_text_tool_locale_active",
    "idx_tool_display_text_name_locale_active",
}
SCHEMA_SEED = "CREATE SCHEMA IF NOT EXISTS nexent;"


def docker(*args, input_text=None, check=True):
    result = subprocess.run(
        ["docker", *map(str, args)], input=input_text, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=90,
    )
    if check:
        assert result.returncode == 0, result.stdout + result.stderr
    return result


class Postgres:
    def __init__(self, name):
        self.name = name

    def sql(self, statement):
        return docker(
            "exec", "-i", self.name, "psql", "-U", "postgres", "-d", "postgres",
            "-At", "-v", "ON_ERROR_STOP=1", input_text=statement,
        ).stdout.strip()

    def migrate(self):
        return self.sql(MIGRATION_SQL)

    def active_rows(self):
        return json.loads(self.sql("""
            SELECT json_agg(t ORDER BY tool_name, locale)
            FROM nexent.ag_tool_display_text_t t
            WHERE delete_flag = 'N';
        """))

    def seed_snapshot(self):
        return self.sql("""
            SELECT jsonb_agg(to_jsonb(s) ORDER BY tool_name, locale) FROM (
                SELECT tool_name, locale, display_name, display_description,
                       name_source, description_source, xmin::text row_version
                FROM nexent.ag_tool_display_text_t WHERE delete_flag = 'N'
            ) s;
        """)


@pytest.fixture
def postgres():
    docker("image", "inspect", "postgres:15-alpine")
    name = "nexent-display-migration-" + uuid.uuid4().hex[:12]
    container_id = None
    try:
        container_id = docker(
            "run", "--rm", "-d", "--name", name, "--network", "none",
            "--tmpfs", "/var/lib/postgresql/data:rw",
            "--label", "nexent.case=MCP-DISPLAY-TEXT-MIGRATION-D5-001",
            "-e", "POSTGRES_PASSWORD=display-text-migration-test-only", "postgres:15-alpine",
        ).stdout.strip()
        for _ in range(120):
            if docker("exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "postgres", check=False).returncode == 0:
                break
            time.sleep(0.25)
        else:
            pytest.fail("The disposable PostgreSQL container did not become ready")
        pg = Postgres(name)
        pg.sql(SCHEMA_SEED)
        yield pg
    finally:
        if container_id:
            docker("stop", "-t", "1", container_id)


def test_structure_and_seed_coverage(postgres):
    postgres.migrate()
    columns = set(postgres.sql("""
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'nexent' AND table_name = 'ag_tool_display_text_t';
    """).splitlines())
    assert columns == EXPECTED_COLUMNS
    indexes = set(postgres.sql("""
        SELECT indexname FROM pg_indexes
        WHERE schemaname = 'nexent' AND tablename = 'ag_tool_display_text_t';
    """).splitlines())
    assert EXPECTED_INDEXES <= indexes
    rows = postgres.active_rows()
    assert len(rows) == 2 * len(EXPECTED_TOOLS) == 68
    covered = {}
    for row in rows:
        assert row["tool_id"] is None and row["tool_name"], row
        assert row["name_source"] == "seed" and row["description_source"] == "seed" and row["delete_flag"] == "N", row
        assert row["display_name"] and row["display_description"], row
        covered.setdefault(row["tool_name"], set()).add(row["locale"])
    assert set(covered) == EXPECTED_TOOLS
    assert all(locales == {"zh", "en"} for locales in covered.values())


def test_idempotent_replay(postgres):
    postgres.migrate()
    before = postgres.seed_snapshot()
    assert postgres.migrate().splitlines()[-1] == "INSERT 0 0"
    assert postgres.seed_snapshot() == before
    duplicates = postgres.sql("""
        SELECT count(*) FROM (
            SELECT tool_name, locale FROM nexent.ag_tool_display_text_t
            WHERE delete_flag = 'N' GROUP BY tool_name, locale HAVING count(*) > 1
        ) d;
    """)
    assert duplicates == "0"


def test_seed_preserves_manual_row(postgres):
    postgres.migrate()
    postgres.sql("TRUNCATE nexent.ag_tool_display_text_t RESTART IDENTITY;")
    postgres.sql("""
        INSERT INTO nexent.ag_tool_display_text_t
            (tool_name, locale, display_name, display_description, name_source, description_source, created_by, updated_by)
        VALUES ('read_file', 'zh', '自定义读取', '人工描述', 'manual', 'manual', 'editor', 'editor');
    """)
    assert postgres.migrate().splitlines()[-1] == "INSERT 0 67"
    rows = postgres.active_rows()
    assert len(rows) == 68
    manual = [row for row in rows if row["tool_name"] == "read_file" and row["locale"] == "zh"]
    assert len(manual) == 1
    assert manual[0]["name_source"] == "manual"
    assert manual[0]["display_name"] == "自定义读取"
    assert manual[0]["display_description"] == "人工描述"
    english = next(row for row in rows if row["tool_name"] == "read_file" and row["locale"] == "en")
    assert english["name_source"] == "seed"
    assert not any(row["tool_name"] == "read_file" and row["locale"] == "zh" and row["name_source"] == "seed" for row in rows)
