# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Execute the actual tool-description migration SQL in a run-owned PostgreSQL container."""

import hashlib
import io
import json
import subprocess
import sys
import tarfile
import time
import uuid
from pathlib import Path

import pytest

pytestmark = [pytest.mark.case_id("MCP-TOOL-DESCRIPTION-MIGRATION-D5-001"), pytest.mark.stage("D5")]

ROOT = Path(__file__).resolve().parents[3]
MIGRATION_SQL = (ROOT / "deploy/sql/migrations/v2.10_022_tool_description_i18n.sql").read_text(encoding="utf-8")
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

FIXTURE_SQL = """
CREATE SCHEMA IF NOT EXISTS nexent;

CREATE TABLE nexent.ag_tool_info_t (
    tool_id SERIAL PRIMARY KEY NOT NULL,
    name VARCHAR(100),
    class_name VARCHAR(100),
    description VARCHAR,
    source VARCHAR(100),
    author VARCHAR(100),
    usage VARCHAR(100),
    params JSON,
    inputs VARCHAR,
    output_type VARCHAR(100),
    category VARCHAR(100),
    labels JSONB DEFAULT '[]'::jsonb,
    is_user_selectable BOOLEAN NOT NULL DEFAULT TRUE,
    is_available BOOLEAN DEFAULT FALSE,
    origin_name VARCHAR(100),
    create_time TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    update_time TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    created_by VARCHAR(100),
    updated_by VARCHAR(100),
    delete_flag VARCHAR(1) DEFAULT 'N'
);

CREATE TABLE nexent.ag_tool_display_text_t (
    tool_display_text_id SERIAL PRIMARY KEY NOT NULL,
    tool_id INTEGER,
    tool_name VARCHAR(100),
    locale VARCHAR(10) NOT NULL,
    display_name VARCHAR(100),
    display_description VARCHAR(500),
    name_source VARCHAR(30),
    description_source VARCHAR(30),
    create_time TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    update_time TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    created_by VARCHAR(100),
    updated_by VARCHAR(100),
    delete_flag VARCHAR(1) DEFAULT 'N'
);
"""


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

    def migrate(self):
        return self.sql(MIGRATION_SQL)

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


def _ordered_migration_names():
    names = sorted(path.name for path in (ROOT / "deploy/sql/migrations").glob("*.sql"))
    ordered = subprocess.run(
        ["sort", "-V"], input="\n".join(names), capture_output=True, text=True,
        encoding="utf-8", check=True, timeout=30,
    )
    return [name for name in ordered.stdout.splitlines() if name.strip()]


def _copy_sql_files(name, migration_names):
    paths = [ROOT / "deploy/sql/init.sql"]
    paths.extend(ROOT / "deploy/sql/migrations" / item for item in migration_names)
    tools_root = ROOT / "deploy/sql/tools"
    if tools_root.is_dir():
        paths.extend(path for path in tools_root.rglob("*") if path.is_file())
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as tar:
        for path in paths:
            relative = path.relative_to(ROOT / "deploy/sql")
            content = path.read_bytes()
            entry = tarfile.TarInfo(relative.as_posix())
            entry.mode = 0o644
            entry.size = len(content)
            tar.addfile(entry, io.BytesIO(content))
    docker("exec", name, "mkdir", "-p", f"{FULL_MIGRATION_DIR}/migrations")
    result = subprocess.run(
        ["docker", "exec", "-i", name, "tar", "-xf", "-", "-C", FULL_MIGRATION_DIR],
        input=archive.getvalue(), capture_output=True, timeout=90, check=False,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")


def _migration_ledger_insert(migration_id, relative_path, path):
    checksum = hashlib.sha256(path.read_bytes()).hexdigest()
    source_file = f"{FULL_MIGRATION_DIR}/{relative_path}".replace("'", "''")
    return (
        "INSERT INTO nexent.schema_migrations "
        "(migration_id, checksum, status, app_version, source_file) VALUES "
        f"('{migration_id}', '{checksum}', 'applied', 'description-catalog-test', '{source_file}') "
        "ON CONFLICT (migration_id) DO UPDATE SET checksum = EXCLUDED.checksum, "
        "status = EXCLUDED.status, executed_at = now(), app_version = EXCLUDED.app_version, "
        "source_file = EXCLUDED.source_file;"
    )


def _full_migration_plan(migration_names):
    init_path = ROOT / "deploy/sql/init.sql"
    statements = [
        "CREATE SCHEMA IF NOT EXISTS nexent;",
        """CREATE TABLE IF NOT EXISTS nexent.schema_migrations (
            migration_id text PRIMARY KEY,
            checksum text NOT NULL,
            status text NOT NULL DEFAULT 'applied',
            executed_at timestamptz NOT NULL DEFAULT now(),
            app_version text,
            source_file text,
            CONSTRAINT schema_migrations_status_check CHECK (status IN ('applied', 'baselined'))
        );""",
        "SET search_path TO nexent, public;",
        f"\\i '{FULL_MIGRATION_DIR}/init.sql'",
        _migration_ledger_insert("__init.sql", "init.sql", init_path),
    ]
    for name in migration_names:
        relative = f"migrations/{name}"
        statements.append(f"\\i '{FULL_MIGRATION_DIR}/{relative}'")
        statements.append(
            _migration_ledger_insert(name, relative, ROOT / "deploy/sql" / relative)
        )
    return "\n".join(statements) + "\n"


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
        pg.sql(FIXTURE_SQL)
        yield pg
    finally:
        if started:
            docker("stop", "-t", "1", name, check=False)


@pytest.fixture
def full_migration_postgres():
    docker("image", "inspect", "postgres:15-alpine")
    name = "nexent-description-catalog-" + uuid.uuid4().hex[:12]
    started = False
    try:
        docker(
            "run", "--rm", "-d", "--name", name, "--network", "none",
            "--tmpfs", "/var/lib/postgresql/data:rw",
            "--label", "nexent.case=MCP-TOOL-DESCRIPTION-MIGRATION-D5-001",
            "-e", f"POSTGRES_USER={FULL_MIGRATION_USER}",
            "-e", f"POSTGRES_DB={FULL_MIGRATION_DB}",
            "-e", f"POSTGRES_PASSWORD={FULL_MIGRATION_PASSWORD}",
            "postgres:15-alpine",
        )
        started = True
        for _ in range(120):
            if docker(
                "exec", name, "pg_isready", "-h", "127.0.0.1",
                "-U", FULL_MIGRATION_USER, "-d", FULL_MIGRATION_DB, check=False,
            ).returncode == 0:
                break
            time.sleep(0.25)
        else:
            pytest.fail("The disposable PostgreSQL container did not become ready")
        migration_names = _ordered_migration_names()
        _copy_sql_files(name, migration_names)
        docker(
            "exec", "-i", name, "psql", "-U", FULL_MIGRATION_USER, "-d", FULL_MIGRATION_DB,
            "-At", "-v", "ON_ERROR_STOP=1", "-f", "-",
            input_text=_full_migration_plan(migration_names),
        )
        yield name
    finally:
        if started:
            docker("stop", "-t", "1", name, check=False)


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
    postgres.migrate()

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

    assert "INSERT 0 0" in replay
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
