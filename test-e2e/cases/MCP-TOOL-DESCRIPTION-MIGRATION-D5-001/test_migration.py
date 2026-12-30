# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Execute the actual tool-description migration SQL in a run-owned PostgreSQL container."""

import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from shared.postgres import run_migrations

pytestmark = [pytest.mark.case_id("MCP-TOOL-DESCRIPTION-MIGRATION-D5-001"), pytest.mark.stage("D5")]

ROOT = Path(__file__).resolve().parents[3]
BASELINE_REVISION = "7d0de35bbc398af7dd79afeb07ab5e5b68f25301^"
FULL_MIGRATION_DIR = "/tmp/nexent-sql"
FULL_MIGRATION_USER = "root"
FULL_MIGRATION_DB = "nexent"
FULL_MIGRATION_PASSWORD = "description-catalog-test-only"

EXPECTED_TOOLS = {
    "aidp_search", "analyze_audio", "analyze_image", "analyze_text_file", "analyze_video",
    "create_directory", "create_file", "datamate_search", "deepseek_search", "delete_directory",
    "delete_file", "dify_search", "download_from_s3", "exa_search", "get_email",
    "haotian_search", "idata_search", "ind_aidp_search", "knowledge_base_search", "linkup_search",
    "list_directory", "move_item", "mssql_database", "mysql_database", "parallel_executor",
    "postgres_database", "ragflow_search", "read_file", "search_memory", "send_email",
    "store_memory", "tavily_search", "terminal", "upload_to_s3",
}
OWNER_AUTHOR = "asset_owner_tenant_id"

def docker(*args, input_text=None, check=True):
    result = subprocess.run(
        ["docker", *map(str, args)], input=input_text, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=90, check=False,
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

    def migrate(self, *, replay=False):
        return run_migrations("postgres", container=self.name, replay=replay)

    def owner_rows(self):
        return json.loads(self.sql(f"""
            SELECT json_agg(row_to_json(t) ORDER BY t.name)
            FROM (
                SELECT name, class_name, description, description_zh, description_en,
                       source, author, delete_flag, is_available, origin_name
                FROM nexent.ag_tool_info_t
                WHERE author = '{OWNER_AUTHOR}' AND source = 'local' AND delete_flag = 'N'
            ) t;
        """))

    def snapshot(self):
        return self.sql("""
            SELECT jsonb_agg(to_jsonb(s) ORDER BY s.name, s.author, s.source) FROM (
                SELECT tool_id, name, author, source, description, description_zh, description_en,
                       xmin::text row_version
                FROM nexent.ag_tool_info_t
            ) s;
        """)


def _builtin_tool_names():
    for path in (ROOT / "backend", ROOT / "sdk"):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    from contracts.constants.constants import SYSTEM_MANAGED_TOOL_NAMES
    from tools.local.catalog import get_local_tools_classes

    required = {cls.name for cls in get_local_tools_classes()}
    return required | set(SYSTEM_MANAGED_TOOL_NAMES) | {"knowledge_base_search"}


@pytest.fixture
def postgres():
    docker("image", "inspect", "postgres:15-alpine")
    name = "nexent-description-migration-" + uuid.uuid4().hex[:12]
    started = False
    try:
        docker(
            "run", "--rm", "-d", "--name", name, "--network", "none",
            "--tmpfs", "/var/lib/postgresql/data:rw",
            "--label", "nexent.case=MCP-TOOL-DESCRIPTION-MIGRATION-D5-001",
            "-e", "POSTGRES_PASSWORD=description-migration-test-only", "postgres:15-alpine",
        )
        started = True
        for _ in range(120):
            if docker("exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "postgres", check=False).returncode == 0:
                break
            time.sleep(0.25)
        else:
            pytest.fail("The disposable PostgreSQL container did not become ready")
        pg = Postgres(name)
        run_migrations("postgres", container=name, revision=BASELINE_REVISION)
        yield pg
    finally:
        if started:
            docker("stop", "-t", "1", name, check=False)


@pytest.fixture
def full_migration_postgres(migration_postgres):
    migration_postgres.migrate()
    yield migration_postgres.container


def test_schema_and_retired_table_removal(postgres):
    postgres.sql("""
        INSERT INTO nexent.ag_tool_display_text_t
            (tool_name, locale, display_name, display_description, name_source, description_source)
        VALUES
            ('read_file', 'zh', '旧展示名', '旧展示描述', 'manual', 'manual'),
            ('ghost_tool', 'en', 'Ghost', 'Ghost description', 'manual', 'manual');
    """)
    postgres.migrate()

    columns = dict(
        line.split("|", 1)
        for line in postgres.sql("""
            SELECT column_name || '|' || data_type || '|' || COALESCE(character_maximum_length::text, 'NULL')
            FROM information_schema.columns
            WHERE table_schema = 'nexent' AND table_name = 'ag_tool_info_t'
              AND column_name IN ('description', 'description_zh', 'description_en');
        """).splitlines()
    )
    assert columns == {
        "description": "character varying|NULL",
        "description_zh": "character varying|NULL",
        "description_en": "character varying|NULL",
    }
    assert postgres.sql("SELECT to_regclass('nexent.ag_tool_display_text_t') IS NULL;") == "t"
    assert postgres.sql("SELECT count(*) FROM nexent.ag_tool_info_t WHERE name = 'ghost_tool';") == "0"


def test_seed_coverage_and_owner_rows(postgres):
    postgres.migrate()

    rows = postgres.owner_rows()
    assert len(rows) == len(EXPECTED_TOOLS) == 34
    assert {row["name"] for row in rows} == EXPECTED_TOOLS
    for row in rows:
        assert row["description"] is None, row
        assert row["description_zh"] and row["description_en"], row
        assert row["class_name"] and row["source"] == "local", row
        assert row["delete_flag"] == "N" and row["is_available"] is True, row
        assert row["origin_name"] == row["name"], row
    duplicates = postgres.sql("""
        SELECT count(*) FROM (
            SELECT name FROM nexent.ag_tool_info_t
            WHERE author = 'asset_owner_tenant_id' AND source = 'local' AND delete_flag = 'N'
            GROUP BY name HAVING count(*) > 1
        ) d;
    """)
    assert duplicates == "0"


def test_existing_descriptions_preserved(postgres):
    postgres.sql("""
        INSERT INTO nexent.ag_tool_info_t
            (name, class_name, description, source, author, usage, delete_flag, inputs)
        VALUES
            ('read_file', 'ReadFileTool', 'Legacy tenant description', 'local', 'tenant-a', NULL, 'N', '{}'),
            ('read_file', 'ReadFileTool', 'MCP protocol description', 'mcp', 'tenant-a', 'svc-a', 'N', '{}'),
            ('read_file', 'ReadFileTool', 'Deleted local description', 'local', 'tenant-b', NULL, 'Y', '{}');
    """)
    postgres.migrate()

    def row(author, source, delete_flag):
        return json.loads(postgres.sql(f"""
            SELECT row_to_json(t) FROM (
                SELECT description, description_zh, description_en
                FROM nexent.ag_tool_info_t
                WHERE name = 'read_file' AND author = '{author}'
                  AND source = '{source}' AND delete_flag = '{delete_flag}'
            ) t;
        """))

    tenant = row("tenant-a", "local", "N")
    assert tenant["description"] == "Legacy tenant description"
    assert tenant["description_zh"] == "读取工作区文件，返回内容和文件元数据。"
    assert tenant["description_en"] == "Read a workspace file and return its content with file metadata."
    mcp = row("tenant-a", "mcp", "N")
    assert mcp == {
        "description": "MCP protocol description", "description_zh": None, "description_en": None,
    }
    deleted = row("tenant-b", "local", "Y")
    assert deleted == {
        "description": "Deleted local description", "description_zh": None, "description_en": None,
    }

    postgres.sql("""
        UPDATE nexent.ag_tool_info_t
        SET description = 'Protocol fallback text', description_zh = '自定义中文描述', description_en = NULL
        WHERE name = 'read_file' AND author = 'tenant-a' AND source = 'local' AND delete_flag = 'N';
    """)
    postgres.migrate(replay=True)

    tenant = row("tenant-a", "local", "N")
    assert tenant["description"] == "Protocol fallback text"
    assert tenant["description_zh"] == "自定义中文描述"
    assert tenant["description_en"] == "Read a workspace file and return its content with file metadata."
    assert row("tenant-a", "mcp", "N") == mcp
    assert row("tenant-b", "local", "Y") == deleted


def test_idempotent_replay(postgres):
    postgres.migrate()
    before = postgres.snapshot()
    replay = postgres.migrate()

    assert "[sql-migrations] skip " in replay
    assert postgres.snapshot() == before
    assert postgres.sql("SELECT to_regclass('nexent.ag_tool_display_text_t') IS NULL;") == "t"
    assert len(postgres.owner_rows()) == len(EXPECTED_TOOLS) == 34


def test_full_migration_keeps_current_catalog_localized(full_migration_postgres):
    required = _builtin_tool_names()
    rows = json.loads(docker(
        "exec", "-i", full_migration_postgres, "psql", "-U", FULL_MIGRATION_USER,
        "-d", FULL_MIGRATION_DB, "-At", "-v", "ON_ERROR_STOP=1",
        input_text=f"""
            SELECT json_agg(row_to_json(t) ORDER BY t.name)
            FROM (
                SELECT name, description_zh, description_en
                FROM nexent.ag_tool_info_t
                WHERE author = '{OWNER_AUTHOR}'
                  AND source = 'local'
                  AND delete_flag = 'N'
            ) t;
        """,
    ).stdout)
    assert rows, "Full migration produced no asset-owner local tool rows"
    by_name = {}
    for row in rows:
        by_name.setdefault(row["name"], []).append(row)
    missing = sorted(required - set(by_name))
    assert not missing, f"Missing asset-owner local tool rows: {missing}"
    for name in sorted(required):
        matches = by_name[name]
        assert len(matches) == 1, f"Expected one active owner local row for {name}, found {len(matches)}"
        row = matches[0]
        assert (row["description_zh"] or "").strip(), f"Missing description_zh for {name}"
        assert (row["description_en"] or "").strip(), f"Missing description_en for {name}"
