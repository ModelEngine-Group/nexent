# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Real PostgreSQL integration for the upgrade environment import."""

import base64
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter
from pathlib import Path

import psycopg2
import pytest
import yaml
from psycopg2.extensions import parse_dsn
from contracts.system.settings_catalog import DEFAULT_CATALOG
from deploy.common.bootstrap.environment_values import (
    ENV_IMPORT_KEYS,
    import_environment_values,
)
from infrastructure.system_configuration.models import RESOURCE_DENYLIST_KEY
from infrastructure.system_configuration.repository import SystemConfigurationRepository
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from shared.merged_migrations import merged_migration_bytes, merged_migration_sql

DATABASE_URL = os.environ["NEXENT_SYSTEM_CONFIG_TEST_DATABASE_URL"]
REPO_ROOT = Path(__file__).resolve().parents[3]
SQL_ROOT = REPO_ROOT / "deploy/sql"
INIT_SQL = SQL_ROOT / "init.sql"
MIGRATIONS_DIR = SQL_ROOT / "migrations"
RUN_MIGRATIONS = REPO_ROOT / "deploy/common" / "run-sql-migrations.sh"
LAUNCHER = REPO_ROOT / "deploy/common" / "start-backend.sh"
COMMON_SH = REPO_ROOT / "deploy/common/common.sh"
ENV_EXAMPLE = REPO_ROOT / "deploy/env/.env.example"
HELM_CHART = REPO_ROOT / "deploy/k8s/helm/nexent"
BATCH_TWO_MIGRATION = MIGRATIONS_DIR / "v2.9.2_003_system_configuration_hot_batch2.sql"
BATCH_TWO_MIGRATION_ID = "v2.10.0_merged_migrations.sql"
V2_9_0_LAST_MIGRATION = "v2.9.0_merged_migrations.sql"
V2_9_0_MIGRATION_NAMES = (
    "v1_merged_migrations.sql",
    "v2.0_merged_migrations.sql",
    "v2.1_merged_migrations.sql",
    "v2.2_merged_migrations.sql",
    "v2.3_merged_migrations.sql",
    "v2.4_merged_migrations.sql",
    "v2.5.0_merged_migrations.sql",
    "v2.6.0_merged_migrations.sql",
    "v2.7.0_merged_migrations.sql",
    "v2.8.0_merged_migrations.sql",
    "v2.9.0_019_automation_confirmation_receipt.sql",
    "v2.9.0_merged_migrations.sql",
)
V2_9_0_POST_RELEASE_MIGRATIONS = (
    "v2.9.0_020_retire_obsolete_skill_listings.sql",
)
V2_9_1_LAST_MIGRATION = "v2.9.1_024_account_usernames.sql"
MANAGED_KEYS = ENV_IMPORT_KEYS
EXPECTED_BATCH_TWO_KEYS = (
    "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS",
    "AGENT_AUTOMATION_MAX_CONCURRENT_RUNS",
    "AGENT_AUTOMATION_LEASE_SECONDS",
    "AGENT_AUTOMATION_SHUTDOWN_GRACE_SECONDS",
    "DREAMING_SCHEDULER_POLL_SECONDS",
    "DREAMING_SCHEDULER_LEASE_SECONDS",
    "DREAMING_SCHEDULER_MAX_CONCURRENCY",
    "AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS",
    "AGENT_AUTOMATION_MIN_INTERVAL_SECONDS",
    "NORTHBOUND_IDEMPOTENCY_TTL_SECONDS",
    "MMR_LAMBDA",
    "MMR_CANDIDATE_TOP_K",
    "MMR_FINAL_TOP_K",
    "MMR_DUPLICATE_THRESHOLD",
    "MEMORY_TOKEN_BUDGET",
    "RECENCY_HALF_LIFE_DAYS",
    "HIDE_HOME_PAGE",
    "TAG_DOCUMENT_PROJECTION_ENABLED",
    "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS",
)
BATCH_TWO_KEYS = tuple(
    re.findall(r"\('([A-Z0-9_]+)',", merged_migration_sql(BATCH_TWO_MIGRATION.name))
)
FIRST_BATCH_KEYS = tuple(key for key in MANAGED_KEYS if key not in BATCH_TWO_KEYS)
V2_9_0_ACTIVE_KEYS = tuple(
    key for key in FIRST_BATCH_KEYS if key != "MAX_GROUP_MEMBERS"
)
V2_9_0_RETIRED_KEY = "MAX_SUPER_ADMIN_COUNT"
TEST_KEYS = ("FUTURE_BATCH_KEY",)
TEST_TRIGGERS = ("env_import_reject", "env_import_stall")
SEED_TIME = "2026-01-01 00:00:00"
MIGRATION_TABLE_SHAPE = None
DOCKER_MANAGEMENT_IMAGE = os.environ.get(
    "NEXENT_E2E_MANAGEMENT_IMAGE", "nexent/nexent-management:latest"
)
DOCKER_POSTGRES_IMAGE = os.environ.get(
    "NEXENT_E2E_POSTGRES_IMAGE", "postgres:15-alpine"
)
DOCKER_POSTGRES_PASSWORD = "nexent-e2e-postgres"
DOCKER_PAGE_KEY = "MAX_CONVERSATION_TURNS"
DOCKER_PAGE_VALUE = 321
DOCKER_PAGE_ENV_VALUE = "456"
DOCKER_FRACTIONAL_PARALLEL_TIMEOUT = "121.5"
DOCKER_MMR_CANDIDATE = "40"
DOCKER_MMR_FINAL = "50"
DOCKER_MMR_CONVERGED = 40
HELM_PAGE_KEY = "MAX_CONVERSATION_TURNS"
HELM_PAGE_VALUE = 321
HELM_ENV_PAGE_VALUE = "999"
HELM_CONVERSATION_LIMIT = "5000"
HELM_NORTHBOUND_TTL = "1800"


@pytest.fixture(scope="module")
def engine():
    engine = create_engine(DATABASE_URL, hide_parameters=True, pool_pre_ping=True)
    _drop_schema()
    result = _run_migrations(MIGRATIONS_DIR)
    assert result.returncode == 0, result.stderr
    global MIGRATION_TABLE_SHAPE
    MIGRATION_TABLE_SHAPE = _table_shape()
    yield engine
    _cleanup_test_artifacts()
    engine.dispose()


def _admin_connection():
    connection = psycopg2.connect(**parse_dsn(DATABASE_URL))
    connection.autocommit = True
    return connection


def _database_environment():
    settings = parse_dsn(DATABASE_URL)
    return {
        "POSTGRES_HOST": settings.get("host", "127.0.0.1"),
        "POSTGRES_PORT": str(settings.get("port", 5432)),
        "POSTGRES_USER": settings.get("user", "root"),
        "POSTGRES_DB": settings.get("dbname", "nexent"),
        "NEXENT_POSTGRES_PASSWORD": settings.get("password", ""),
    }


def _migration_environment(migration_dir):
    environment = dict(os.environ)
    environment.update(_database_environment())
    environment.update(
        {
            "NEXENT_SQL_MIGRATION_DIR": str(migration_dir),
            "NEXENT_SQL_INIT_FILE": str(INIT_SQL),
            "NEXENT_APP_VERSION": "e2e-test",
        }
    )
    environment.pop("NEXENT_SQL_SKIP_IF_CURRENT", None)
    return environment


def _run_migrations(migration_dir):
    return subprocess.run(
        ["bash", str(RUN_MIGRATIONS), "--migrate"],
        env=_migration_environment(migration_dir),
        capture_output=True,
        text=True,
        timeout=180,
    )


def _sorted_migration_files():
    # Reconstruct historical files only for baseline fixtures; current upgrades
    # still execute the actual consolidated deployment directory.
    bundle = MIGRATIONS_DIR / "v2.10.0_merged_migrations.sql"
    sources = re.findall(r"^-- Source migration: (.+)$", bundle.read_text(encoding="utf-8"), re.MULTILINE)
    names = sorted({path.name for path in MIGRATIONS_DIR.glob("*.sql") if path != bundle} | set(sources))
    ordered = subprocess.run(
        ["sort", "-V"],
        input="\n".join(names),
        capture_output=True,
        text=True,
        check=True,
    )
    return [
        MIGRATIONS_DIR / name
        for name in ordered.stdout.splitlines()
        if name.strip()
    ]


def _copy_migrations_through(tmp_path, stop_after, *, exclude=()):
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    excluded = set(exclude)
    for path in _sorted_migration_files():
        if path.name in excluded:
            continue
        raw = path.read_bytes() if path.is_file() else merged_migration_bytes(path.name)
        (migrations / path.name).write_bytes(raw)
        if path.name == stop_after:
            break
    else:
        raise AssertionError(f"migration not found: {stop_after}")
    tools = tmp_path / "tools" / "supabase_to_postgres"
    tools.mkdir(parents=True)
    shutil.copy2(
        SQL_ROOT / "tools/supabase_to_postgres/preserve_legacy_emails.sql",
        tools / "preserve_legacy_emails.sql",
    )
    return migrations


def _drop_schema():
    connection = _admin_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("DROP SCHEMA IF EXISTS nexent CASCADE")
    finally:
        connection.close()


def _drop_schema_and_run_migrations(engine, migration_dir):
    engine.dispose()
    _drop_schema()
    result = _run_migrations(migration_dir)
    assert result.returncode == 0, result.stderr
    return result


def _restore_full_schema(engine):
    engine.dispose()
    _drop_schema()
    result = _run_migrations(MIGRATIONS_DIR)
    assert result.returncode == 0, result.stderr


def _migration_executed_at(engine, migration_id):
    with engine.connect() as connection:
        return connection.execute(
            text(
                "SELECT executed_at FROM nexent.schema_migrations "
                "WHERE migration_id = :migration_id"
            ),
            {"migration_id": migration_id},
        ).scalar_one_or_none()


def _delete_migration_ledger(engine, migration_id):
    with engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM nexent.schema_migrations "
                "WHERE migration_id = :migration_id"
            ),
            {"migration_id": migration_id},
        )


def _reapply_batch_two_migration(engine):
    _delete_migration_ledger(engine, BATCH_TWO_MIGRATION_ID)
    result = _run_migrations(MIGRATIONS_DIR)
    assert result.returncode == 0, result.stderr
    return result


def _table_exists(engine):
    with engine.connect() as connection:
        return (
            connection.execute(
                text("SELECT to_regclass('nexent.sys_configuration_t')")
            ).scalar_one()
            is not None
        )


def _cleanup_test_artifacts():
    connection = _admin_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('nexent.sys_configuration_t')")
            if cursor.fetchone()[0] is None:
                return
            cursor.execute("SET lock_timeout = '10s'")
            for name in TEST_TRIGGERS:
                cursor.execute(
                    f"DROP TRIGGER IF EXISTS {name} ON nexent.sys_configuration_t"
                )
                cursor.execute(f"DROP FUNCTION IF EXISTS nexent.{name}()")
            cursor.execute(
                "DELETE FROM nexent.sys_configuration_t "
                "WHERE configuration_key = ANY(%s)",
                (list(TEST_KEYS),),
            )
    finally:
        connection.close()


@pytest.fixture(autouse=True)
def cleanup_after_each_case(engine):
    yield
    _cleanup_test_artifacts()


def _seed_managed_rows(engine, keys):
    with engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM nexent.sys_configuration_t "
                "WHERE configuration_key = ANY(:keys)"
            ),
            {
                "keys": list(MANAGED_KEYS)
                + [RESOURCE_DENYLIST_KEY]
                + list(TEST_KEYS)
            },
        )
        for key in keys:
            connection.execute(
                text(
                    "INSERT INTO nexent.sys_configuration_t "
                    "(configuration_key, configuration_value, created_by, updated_by, "
                    "delete_flag, create_time, update_time) "
                    "VALUES (:key, CAST(:value AS jsonb), 'system', 'system', 'N', "
                    "CAST(:seed AS timestamp), CAST(:seed AS timestamp))"
                ),
                {
                    "key": key,
                    "value": json.dumps(DEFAULT_CATALOG.defaults[key]),
                    "seed": SEED_TIME,
                },
            )


def _reset(engine):
    """Restore every managed key to an untouched SQL seed row."""
    _seed_managed_rows(engine, MANAGED_KEYS)


def _reset_to_first_batch(engine):
    """Restore the pre-batch-two table state with only first-batch rows."""
    _seed_managed_rows(engine, FIRST_BATCH_KEYS)


def _store_row(engine, key, value, actor):
    """Set a stored value with a later update time, like a previous upgrade."""
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t "
                "SET configuration_value = CAST(:value AS jsonb), updated_by = :actor, "
                "update_time = create_time + interval '1 second' "
                "WHERE configuration_key = :key AND delete_flag = 'N'"
            ),
            {"key": key, "value": json.dumps(value), "actor": actor},
        )


def _mark_rows_imported(engine, keys):
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t "
                "SET updated_by = 'system', "
                "update_time = create_time + interval '1 second' "
                "WHERE configuration_key = ANY(:keys)"
            ),
            {"keys": list(keys)},
        )


def _distinct_environment_value(key):
    """Return a valid non-default environment spelling for one managed key."""
    definition = DEFAULT_CATALOG.definition(key)
    default = definition.default
    if definition.kind == "boolean":
        return "false" if default else "true"
    if definition.kind == "integer":
        candidate = default + 1
        if definition.maximum is not None and candidate > definition.maximum:
            candidate = default - 1
        if definition.minimum is not None and candidate < definition.minimum:
            candidate = default
        return str(candidate)
    candidate = float(default) + 1.0
    if definition.maximum is not None and candidate > definition.maximum:
        candidate = float(default) - 0.1
    if definition.minimum is not None and candidate < definition.minimum:
        candidate = float(default)
    return str(candidate)


def _parsed_environment_value(key, raw_value):
    definition = DEFAULT_CATALOG.definition(key)
    if definition.kind == "boolean":
        return raw_value.lower() in {"true", "1", "yes", "on"}
    if definition.kind == "integer":
        return int(raw_value)
    return float(raw_value)


def _batch_two_environment():
    return {key: _distinct_environment_value(key) for key in BATCH_TWO_KEYS}


def _drop_table(engine):
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS nexent.sys_configuration_t"))


def _row(engine, key):
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT configuration_value, created_by, updated_by, create_time, "
                "update_time, delete_flag "
                "FROM nexent.sys_configuration_t "
                "WHERE configuration_key = :key AND delete_flag = 'N'"
            ),
            {"key": key},
        ).all()
    assert len(rows) <= 1, f"duplicate active rows for {key}"
    return rows[0] if rows else None


def _stored_row(engine, key, delete_flag):
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT configuration_value, created_by, updated_by, create_time, "
                "update_time, delete_flag "
                "FROM nexent.sys_configuration_t "
                "WHERE configuration_key = :key AND delete_flag = :delete_flag"
            ),
            {"key": key, "delete_flag": delete_flag},
        ).all()
    assert len(rows) <= 1, f"duplicate {delete_flag} rows for {key}"
    return rows[0] if rows else None


def _value(engine, key):
    row = _row(engine, key)
    return None if row is None else row[0]


def _values(engine):
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT configuration_key, configuration_value "
                "FROM nexent.sys_configuration_t WHERE delete_flag = 'N'"
            )
        ).all()
    counts = Counter(row[0] for row in rows)
    duplicates = sorted(key for key, count in counts.items() if count > 1)
    assert not duplicates, f"duplicate active configuration keys: {duplicates}"
    return dict(rows)


def _assert_managed_keys_are_unique(engine):
    with engine.connect() as connection:
        duplicates = connection.execute(
            text(
                "SELECT configuration_key, count(*) "
                "FROM nexent.sys_configuration_t "
                "WHERE delete_flag = 'N' "
                "GROUP BY configuration_key HAVING count(*) <> 1"
            )
        ).all()
    assert duplicates == [], duplicates


def _active_row_states(engine):
    with engine.connect() as connection:
        if (
            connection.execute(
                text("SELECT to_regclass('nexent.sys_configuration_t')")
            ).scalar_one()
            is None
        ):
            return {}
        rows = connection.execute(
            text(
                "SELECT configuration_key, configuration_value, update_time "
                "FROM nexent.sys_configuration_t "
                "WHERE configuration_key = ANY(:keys) AND delete_flag = 'N'"
            ),
            {"keys": list(MANAGED_KEYS)},
        ).all()
    return {row[0]: (row[1], row[2]) for row in rows}


def _run_import_result(engine, environment):
    before = _active_row_states(engine)
    command_environment = _command_environment()
    command_environment.update(environment)
    result = _run_command(command_environment)
    assert result.returncode == 0, result.stderr
    after = _active_row_states(engine)
    written = {}
    for key in MANAGED_KEYS:
        current = after.get(key)
        if current is None:
            continue
        previous = before.get(key)
        if previous is None or current[1] != previous[1]:
            written[key] = current[0]
    return written, result


def _run_import(engine, environment):
    written, _ = _run_import_result(engine, environment)
    return written


def _page_save(engine, key, value, actor="ops-user"):
    repository = SystemConfigurationRepository()
    with Session(engine) as session:
        repository.save_changes(session, {key: value}, actor=actor)
        session.commit()


def _write_stub(path, body):
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def _deployment_project_root(tmp_path, extra_environment):
    project_root = tmp_path / "project"
    env_dir = project_root / "deploy" / "env"
    env_dir.mkdir(parents=True)
    shutil.copy2(ENV_EXAMPLE, env_dir / ".env.example")
    database = _database_environment()
    environment = {
        "POSTGRES_HOST": database["POSTGRES_HOST"],
        "POSTGRES_PORT": database["POSTGRES_PORT"],
        "POSTGRES_USER": database["POSTGRES_USER"],
        "POSTGRES_DB": database["POSTGRES_DB"],
        "NEXENT_POSTGRES_PASSWORD": database["NEXENT_POSTGRES_PASSWORD"],
        **extra_environment,
    }
    env_file = env_dir / ".env"
    env_file.write_text(
        "".join(
            f"{key}={shlex.quote(str(value))}\n"
            for key, value in environment.items()
        ),
        encoding="utf-8",
    )
    return project_root, env_file


def _docker_publish_function():
    source = (REPO_ROOT / "deploy/docker/deploy.sh").read_text(encoding="utf-8")
    match = re.search(
        r"^publish_shared_workbench\(\) \{\n.*?^\}",
        source,
        re.MULTILINE | re.DOTALL,
    )
    assert match, "publish_shared_workbench not found in deploy/docker/deploy.sh"
    return match.group()


def _docker_run(arguments, *, timeout=240, env=None):
    return subprocess.run(
        ["docker", *arguments],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def _require_docker_publication_prerequisites():
    reason = None
    try:
        if shutil.which("docker") is None:
            reason = "real Docker publication requires the docker CLI"
        elif _docker_run(["info"], timeout=30).returncode != 0:
            reason = "real Docker publication requires a running Docker daemon"
        elif _docker_run(["compose", "version"], timeout=30).returncode != 0:
            reason = "real Docker publication requires Docker Compose v2"
        else:
            missing = [
                image
                for image in (DOCKER_MANAGEMENT_IMAGE, DOCKER_POSTGRES_IMAGE)
                if _docker_run(["image", "inspect", image], timeout=30).returncode
                != 0
            ]
            if missing:
                reason = (
                    "real Docker publication requires local images: "
                    + ", ".join(missing)
                )
    except (OSError, subprocess.SubprocessError) as error:
        reason = f"real Docker publication is unavailable: {error}"
    if reason is None:
        return
    if os.environ.get("NEXENT_E2E_REQUIRE_DOCKER") == "1":
        pytest.fail(reason)
    pytest.skip(reason)


def _isolate_compose_text(text, network_name):
    text = re.sub(r"(?m)^\s*container_name:.*\n", "", text)
    text = re.sub(r"(?m)^(\s+)ports:\n(?:\1\s+-\s+.*\n)+", "", text)
    return text.replace("name: nexent_network", f"name: {network_name}")


def _prepare_isolated_docker_project(tmp_path, project_name, managed_environment):
    network_name = f"{project_name}_network"
    project_root = tmp_path / "docker-project"
    compose_dir = project_root / "deploy" / "docker" / "compose"
    compose_dir.mkdir(parents=True)
    shutil.copytree(
        REPO_ROOT / "deploy/docker/compose", compose_dir, dirs_exist_ok=True
    )
    shutil.copytree(REPO_ROOT / "deploy/sql", project_root / "deploy" / "sql")
    env_dir = project_root / "deploy" / "env"
    env_dir.mkdir(parents=True)
    shutil.copy2(ENV_EXAMPLE, env_dir / ".env.example")
    shutil.copy2(
        REPO_ROOT / "deploy/env/monitoring.env.example",
        env_dir / "monitoring.env",
    )
    for compose_file in compose_dir.glob("*.yml"):
        compose_file.write_text(
            _isolate_compose_text(
                compose_file.read_text(encoding="utf-8"), network_name
            ),
            encoding="utf-8",
        )
    root_dir = tmp_path / "docker-root"
    user_dir = tmp_path / "docker-user"
    for relative in (
        "elasticsearch",
        "postgresql",
        "minio/data",
        "redis",
        "memory-provider-plugins",
        "agent-workspace",
        "project-config",
        "logs",
        "trajectory",
        "nginx/ssl",
        "nginx/routes.d",
        "openssh-server/ssh-keys",
    ):
        (root_dir / relative).mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        REPO_ROOT / "deploy/docker/assets/official-skills-zip",
        user_dir / "official-skills-zip",
        dirs_exist_ok=True,
    )
    official_agents = REPO_ROOT / "deploy/official-agents"
    if official_agents.is_dir():
        shutil.copytree(
            official_agents, user_dir / "official-agents", dirs_exist_ok=True
        )
    deployment_environment = {
        "ROOT_DIR": str(root_dir),
        "NEXENT_USER_DIR": str(user_dir),
        "DEPLOYMENT_VERSION": "full",
        "NEXENT_MANAGEMENT_IMAGE": DOCKER_MANAGEMENT_IMAGE,
        "POSTGRESQL_IMAGE": DOCKER_POSTGRES_IMAGE,
        "ELASTICSEARCH_IMAGE": "docker.elastic.co/elasticsearch/elasticsearch:8.17.4",
        "MINIO_IMAGE": "minio/minio:RELEASE.2024-12-18T13-15-44Z",
        "REDIS_IMAGE": "redis:alpine",
        "OPENSSH_SERVER_IMAGE": "nexent/nexent-ubuntu-terminal:latest",
        "NEXENT_RUNTIME_IMAGE": "nexent/nexent-runtime:latest",
        "NEXENT_GATEWAY_IMAGE": "nexent/nexent-gateway:latest",
        "NEXENT_WEB_IMAGE": "nexent/nexent-web:latest",
        "NEXENT_DATA_PROCESS_IMAGE": "nexent/nexent-data-process:latest",
        "NEXENT_POSTGRES_PASSWORD": DOCKER_POSTGRES_PASSWORD,
        "POSTGRES_HOST": "nexent-postgresql",
        "POSTGRES_PORT": "5432",
        "POSTGRES_USER": "root",
        "POSTGRES_DB": "nexent",
        "JWT_SECRET": "nexent-e2e-jwt-secret-0123456789abcdef0123456789abcdef",
        "MINIO_ACCESS_KEY": "nexent-e2e",
        "MINIO_SECRET_KEY": "nexent-e2e-secret",
        "MINIO_ROOT_USER": "nexent-e2e",
        "MINIO_ROOT_PASSWORD": "nexent-e2e-secret",
        "NEXENT_SQL_FILES_CHECKSUM": "",
        "NEXENT_WEB_TLS_CERT_SHA256": "",
        "NEXT_PUBLIC_SHARE_BASE_URL": "",
        "SHARE_BASE_URL": "",
        "SSH_PASSWORD": "nexent-e2e",
        "SSH_USERNAME": "linuxserver.io",
        "TERMINAL_MOUNT_DIR": str(root_dir / "agent-workspace"),
    }
    deployment_environment.update(managed_environment)
    env_lines = [ENV_EXAMPLE.read_text(encoding="utf-8").rstrip("\n"), ""]
    for key, value in sorted(deployment_environment.items()):
        env_lines.append(f"{key}={shlex.quote(str(value))}")
    env_file = env_dir / ".env"
    env_file.write_text("\n".join(env_lines) + "\n", encoding="utf-8")
    return {
        "project_name": project_name,
        "network_name": network_name,
        "project_root": project_root,
        "compose_dir": compose_dir,
        "compose_file": compose_dir / "docker-compose.yml",
        "env_file": env_file,
    }


def _write_v2_9_0_sql_tree(tmp_path):
    baseline_sql = tmp_path / "v2.9.0-sql"
    migrations_dir = baseline_sql / "migrations"
    migrations_dir.mkdir(parents=True)
    shutil.copy2(INIT_SQL, baseline_sql / "init.sql")
    available = {path.name: path for path in _sorted_migration_files()}
    missing = [name for name in V2_9_0_MIGRATION_NAMES if name not in available]
    assert not missing, f"exact v2.9.0 baseline migrations missing: {missing}"
    for name in V2_9_0_MIGRATION_NAMES:
        path = available[name]
        raw = path.read_bytes() if path.is_file() else merged_migration_bytes(name)
        (migrations_dir / name).write_bytes(raw)
    tools_dir = baseline_sql / "tools" / "supabase_to_postgres"
    tools_dir.mkdir(parents=True)
    shutil.copy2(
        SQL_ROOT / "tools/supabase_to_postgres/preserve_legacy_emails.sql",
        tools_dir / "preserve_legacy_emails.sql",
    )
    return baseline_sql


def _docker_exec_psql(container_id, query, *, timeout=60):
    result = _docker_run(
        [
            "exec",
            container_id,
            "psql",
            "-U",
            "root",
            "-d",
            "nexent",
            "-X",
            "-qAt",
            "-F",
            "\t",
            "-v",
            "ON_ERROR_STOP=1",
            "-c",
            query,
        ],
        timeout=timeout,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def _docker_configuration_rows(container_id):
    output = _docker_exec_psql(
        container_id,
        "SELECT configuration_key, configuration_value::text, updated_by, "
        "(update_time > create_time)::text, update_time::text "
        "FROM nexent.sys_configuration_t "
        "WHERE delete_flag = 'N' ORDER BY configuration_key",
    )
    rows = {}
    for line in output.splitlines():
        if not line.strip():
            continue
        key, raw_value, updated_by, newer, update_time = line.split("\t", 4)
        rows[key] = (json.loads(raw_value), updated_by, newer == "true", update_time)
    return rows


def _docker_migration_executed_at(container_id, migration_id):
    escaped = migration_id.replace("'", "''")
    output = _docker_exec_psql(
        container_id,
        "SELECT executed_at::text FROM nexent.schema_migrations "
        f"WHERE migration_id = '{escaped}'",
    ).strip()
    return output or None


def _docker_active_keys(container_id):
    output = _docker_exec_psql(
        container_id,
        "SELECT configuration_key FROM nexent.sys_configuration_t "
        "WHERE delete_flag = 'N' ORDER BY configuration_key",
    )
    keys = [line for line in output.splitlines() if line.strip()]
    assert len(keys) == len(set(keys)), f"duplicate active keys: {keys}"
    return set(keys)


def _docker_compose(project, *arguments, timeout=240):
    environment = dict(os.environ)
    assignments = re.findall(
        r"(?m)^([A-Za-z_][A-Za-z0-9_]*)=",
        project["env_file"].read_text(encoding="utf-8"),
    )
    for key in assignments:
        environment.pop(key, None)
    return _docker_run(
        [
            "compose",
            "--env-file",
            str(project["env_file"]),
            "-p",
            project["project_name"],
            "-f",
            str(project["compose_file"]),
            *arguments,
        ],
        timeout=timeout,
        env=environment,
    )


def _cleanup_isolated_docker_project(project, baseline_container):
    cleanup_errors = []

    def record_failure(label, result):
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            cleanup_errors.append(
                f"{label}: {detail or f'exit {result.returncode}'}"
            )

    try:
        removed_baseline = _docker_run(
            ["rm", "-f", baseline_container], timeout=60
        )
        if (
            removed_baseline.returncode != 0
            and "No such container" not in removed_baseline.stderr
        ):
            record_failure("remove baseline container", removed_baseline)
    except (OSError, subprocess.SubprocessError) as error:
        cleanup_errors.append(f"remove baseline container: {error}")

    try:
        downed = _docker_compose(
            project, "down", "--volumes", "--remove-orphans", timeout=180
        )
        record_failure("compose down", downed)
    except (OSError, subprocess.SubprocessError) as error:
        cleanup_errors.append(f"compose down: {error}")

    root_dir = project["project_root"].parent / "docker-root"
    if root_dir.exists():
        for attempt in range(2):
            try:
                removed_contents = _docker_run(
                    [
                        "run",
                        "--rm",
                        "--entrypoint",
                        "sh",
                        "-v",
                        f"{root_dir}:/cleanup",
                        DOCKER_POSTGRES_IMAGE,
                        "-c",
                        "rm -rf /cleanup/* /cleanup/.[!.]* /cleanup/..?*",
                    ],
                    timeout=120,
                )
                record_failure(
                    "remove temporary directory contents", removed_contents
                )
                if removed_contents.returncode != 0:
                    break
            except (OSError, subprocess.SubprocessError) as error:
                cleanup_errors.append(
                    f"remove temporary directory contents: {error}"
                )
                break
            if not any(root_dir.iterdir()):
                break
            if attempt == 0:
                time.sleep(1)
        remaining = (
            sorted(path.name for path in root_dir.iterdir())
            if root_dir.exists()
            else []
        )
        if remaining:
            cleanup_errors.append(
                f"temporary directory contents remain: {remaining}"
            )

    return cleanup_errors


def _run_real_docker_publication(project):
    source = _docker_publish_function().replace(
        "-p nexent", f"-p {project['project_name']}"
    )
    publish_script = project["project_root"].parent / "publish_shared_workbench.sh"
    publish_script.write_text(source, encoding="utf-8")
    unset_keys = " ".join(MANAGED_KEYS)
    script = f"""
set -euo pipefail
source "{COMMON_SH}"
source "{publish_script}"
unset {unset_keys}
deployment_source_root_env "{project['project_root']}" "{project['project_root']}/docker"
ROOT_ENV_FILE="$DEPLOYMENT_ROOT_ENV"
COMPOSE_DIR="{project['compose_dir']}"
COMPOSE_FILE_SUFFIX=".yml"
DEPLOYMENT_SELECTED_DOCKER_SERVICES="nexent-management nexent-runtime"
docker_compose_command="docker compose"
publish_shared_workbench
"""
    environment = dict(os.environ)
    environment.pop("NEXENT_DEPLOY_LOG_FILE", None)
    environment.pop("NEXENT_DEPLOY_PROMPT_FD", None)
    return subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=300,
        env=environment,
    )


def _command_environment(application_name="nexent-env-import-e2e"):
    """Build the environment the startup command reads in a real deployment."""
    environment = dict(os.environ)
    for key in MANAGED_KEYS:
        environment.pop(key, None)
    environment.update(_database_environment())
    environment.update(
        {
            "PYTHONPATH": os.pathsep.join((str(REPO_ROOT), str(REPO_ROOT / "backend"))),
            "NEXENT_CONFIG_DATABASE_APPLICATION_NAME": application_name,
        }
    )
    return environment


def _helm_documents(*arguments):
    helm = shutil.which("helm")
    assert helm, "Helm is required for the Helm migration container scenario"
    result = subprocess.run(
        [helm, "template", "nexent-e2e", str(HELM_CHART), *arguments],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return [document for document in yaml.safe_load_all(result.stdout) if isinstance(document, dict)]


def _helm_resolved_environment(documents, container):
    config_maps = {
        document["metadata"]["name"]: document.get("data") or {}
        for document in documents
        if document.get("kind") == "ConfigMap"
    }
    secrets = {
        document["metadata"]["name"]: {
            key: base64.b64decode(value).decode("utf-8")
            for key, value in (document.get("data") or {}).items()
        }
        for document in documents
        if document.get("kind") == "Secret"
    }
    environment = {}
    for source in container.get("envFrom", []):
        if "configMapRef" in source:
            environment.update(config_maps[source["configMapRef"]["name"]])
        elif "secretRef" in source:
            environment.update(secrets[source["secretRef"]["name"]])
    for entry in container.get("env", []):
        name = entry["name"]
        if "value" in entry:
            environment[name] = entry["value"]
            continue
        reference = entry.get("valueFrom") or {}
        if "configMapKeyRef" in reference:
            key_ref = reference["configMapKeyRef"]
            environment[name] = config_maps[key_ref["name"]][key_ref["key"]]
        elif "secretKeyRef" in reference:
            key_ref = reference["secretKeyRef"]
            environment[name] = secrets[key_ref["name"]][key_ref["key"]]
    return environment


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_batch_list_matches_the_managed_catalog():
    assert set(ENV_IMPORT_KEYS) == set(DEFAULT_CATALOG.defaults)
    assert len(MANAGED_KEYS) == 38
    assert len(FIRST_BATCH_KEYS) == 19
    assert len(BATCH_TWO_KEYS) == 19
    assert set(BATCH_TWO_KEYS) == set(EXPECTED_BATCH_TWO_KEYS)
    assert len(V2_9_0_ACTIVE_KEYS) == 18
    assert set(FIRST_BATCH_KEYS) == set(MANAGED_KEYS) - set(EXPECTED_BATCH_TWO_KEYS)
    assert "MAX_GROUP_MEMBERS" in FIRST_BATCH_KEYS
    assert "MAX_GROUP_MEMBERS" not in V2_9_0_ACTIVE_KEYS
    assert "MAX_SUPER_ADMIN_COUNT" not in ENV_IMPORT_KEYS
    assert RESOURCE_DENYLIST_KEY not in ENV_IMPORT_KEYS


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_real_v2_9_0_upgrade_imports_group_member_and_batch_two_values(
    engine, tmp_path
):
    """Run the exact v2.9.0 tag baseline, real import CLI and migration runner."""
    baseline_migrations = _copy_migrations_through(
        tmp_path,
        V2_9_0_LAST_MIGRATION,
        exclude=V2_9_0_POST_RELEASE_MIGRATIONS,
    )
    assert not any(
        (baseline_migrations / name).exists()
        for name in V2_9_0_POST_RELEASE_MIGRATIONS
    )
    _drop_schema_and_run_migrations(engine, baseline_migrations)
    try:
        baseline = _values(engine)
        assert set(baseline) == set(V2_9_0_ACTIVE_KEYS)
        assert "MAX_GROUP_MEMBERS" not in baseline
        assert _row(engine, V2_9_0_RETIRED_KEY) is None
        assert _stored_row(engine, V2_9_0_RETIRED_KEY, "Y") is not None

        batch_two_environment = _batch_two_environment()
        environment = _command_environment("nexent-v290-upgrade")
        environment.update(
            {
                "MAX_GROUP_MEMBERS": "2000",
                "MAX_TENANT_COUNT": "500",
                **batch_two_environment,
            }
        )
        import_result = _run_command(environment)
        assert import_result.returncode == 0, import_result.stderr
        assert "will retry on the next start" not in import_result.stderr
        assert _value(engine, "MAX_GROUP_MEMBERS") == 2000
        assert _value(engine, "MAX_TENANT_COUNT") == 500
        for key, raw_value in batch_two_environment.items():
            assert _value(engine, key) == _parsed_environment_value(
                key, raw_value
            ), key

        v2_9_0_executed_at = _migration_executed_at(engine, V2_9_0_LAST_MIGRATION)
        upgrade_result = _run_migrations(MIGRATIONS_DIR)
        assert upgrade_result.returncode == 0, upgrade_result.stderr
        upgrade_output = upgrade_result.stdout + upgrade_result.stderr
        assert f"apply {BATCH_TWO_MIGRATION_ID}" in upgrade_output
        assert "skip v2.9.0_merged_migrations.sql" in upgrade_output
        assert _migration_executed_at(
            engine, BATCH_TWO_MIGRATION_ID
        ) is not None
        assert _migration_executed_at(engine, V2_9_0_LAST_MIGRATION) is not None
        assert _migration_executed_at(engine, V2_9_0_LAST_MIGRATION) == (
            v2_9_0_executed_at
        )
        assert _migration_executed_at(engine, BATCH_TWO_MIGRATION_ID) is not None
        assert _value(engine, "MAX_GROUP_MEMBERS") == 2000
        assert _value(engine, "MAX_TENANT_COUNT") == 500
        for key, raw_value in batch_two_environment.items():
            assert _value(engine, key) == _parsed_environment_value(
                key, raw_value
            ), key
        assert set(_values(engine)) == set(MANAGED_KEYS)
        assert _row(engine, V2_9_0_RETIRED_KEY) is None
        _assert_managed_keys_are_unique(engine)

        second_result = _run_migrations(MIGRATIONS_DIR)
        assert second_result.returncode == 0, second_result.stderr
        second_output = second_result.stdout + second_result.stderr
        assert f"skip {BATCH_TWO_MIGRATION_ID}" in second_output
        assert f"apply {BATCH_TWO_MIGRATION_ID}" not in second_output
        assert f"reapply {BATCH_TWO_MIGRATION_ID}" not in second_output
        assert set(_values(engine)) == set(MANAGED_KEYS)
        _assert_managed_keys_are_unique(engine)
    except BaseException:
        _restore_full_schema(engine)
        raise


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_upgrade_imports_environment_values_over_sql_defaults(engine):
    _reset(engine)

    written = _run_import(
        engine, {"MAX_TENANT_COUNT": "500", "LLM_INCLUDE_LOGPROBS": "true"}
    )

    assert written["MAX_TENANT_COUNT"] == 500
    assert written["LLM_INCLUDE_LOGPROBS"] is True
    assert _value(engine, "MAX_TENANT_COUNT") == 500
    assert _value(engine, "LLM_INCLUDE_LOGPROBS") is True


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_upgrade_from_first_batch_imports_batch_two_environment_values(engine):
    """A v2.9.1 first-batch database imports every new batch-two setting."""
    _reset_to_first_batch(engine)
    _store_row(engine, "MAX_TENANT_COUNT", 321, actor="system")
    _store_row(engine, "MAX_USERS_PER_TENANT", 4242, actor="ops-user")
    batch_two_environment = _batch_two_environment()

    written = _run_import(
        engine,
        {
            "MAX_TENANT_COUNT": "900",
            "MAX_USERS_PER_TENANT": "900",
            "MAX_GROUPS_PER_TENANT": "2222",
            **batch_two_environment,
        },
    )

    assert "MAX_TENANT_COUNT" not in written
    assert _value(engine, "MAX_TENANT_COUNT") == 321
    assert "MAX_USERS_PER_TENANT" not in written
    assert _value(engine, "MAX_USERS_PER_TENANT") == 4242
    assert _value(engine, "MAX_GROUPS_PER_TENANT") == 2222
    for key, raw_value in batch_two_environment.items():
        expected = _parsed_environment_value(key, raw_value)
        assert written[key] == expected, key
        row = _row(engine, key)
        assert row[0] == expected, key
        assert row[1] == "system", key
        assert row[2] == "system", key
        assert row[4] > row[3], key

    _reapply_batch_two_migration(engine)
    for key, raw_value in batch_two_environment.items():
        assert _value(engine, key) == _parsed_environment_value(key, raw_value), key

    assert _run_import(engine, batch_two_environment) == {}
    assert set(_values(engine)) == set(MANAGED_KEYS)
    _assert_managed_keys_are_unique(engine)
    repository = SystemConfigurationRepository()
    with Session(engine) as session:
        snapshot = repository.load_snapshot(session)
    assert len(snapshot.values) == len(MANAGED_KEYS)
    for key, raw_value in batch_two_environment.items():
        assert snapshot.get(key) == _parsed_environment_value(key, raw_value), key


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_all_batch_two_keys_are_imported_from_the_environment(engine):
    _reset_to_first_batch(engine)
    _mark_rows_imported(engine, FIRST_BATCH_KEYS)
    batch_two_environment = _batch_two_environment()

    written = _run_import(engine, batch_two_environment)

    assert set(written) == set(BATCH_TWO_KEYS)
    for key, raw_value in batch_two_environment.items():
        assert _value(engine, key) == _parsed_environment_value(key, raw_value), key


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_batch_two_migration_seeds_defaults_when_import_has_not_run(engine):
    _reset_to_first_batch(engine)

    _reapply_batch_two_migration(engine)

    for key in BATCH_TWO_KEYS:
        assert _value(engine, key) == DEFAULT_CATALOG.defaults[key], key
    assert set(_values(engine)) == set(MANAGED_KEYS)
    _assert_managed_keys_are_unique(engine)


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_unset_keys_are_written_with_the_catalog_default(engine):
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t SET configuration_value = to_jsonb(7) "
                "WHERE configuration_key = 'MAX_CONVERSATION_TURNS'"
            )
        )

    _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert _value(engine, "MAX_CONVERSATION_TURNS") == DEFAULT_CATALOG.defaults[
        "MAX_CONVERSATION_TURNS"
    ]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_blank_environment_value_is_treated_as_unset(engine):
    _reset(engine)
    environment = _command_environment("nexent-blank-env")
    environment["MAX_TENANT_COUNT"] = "   "
    environment["LLM_INCLUDE_LOGPROBS"] = ""

    result = _run_command(environment)

    assert result.returncode == 0, result.stderr
    assert "Ignoring the environment value" not in result.stderr
    assert _value(engine, "MAX_TENANT_COUNT") == DEFAULT_CATALOG.defaults[
        "MAX_TENANT_COUNT"
    ]
    assert _value(engine, "LLM_INCLUDE_LOGPROBS") is False
    # A blank definition is unset, not a malformed value, so it must stay silent.


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_page_value_wins_over_environment_value(engine):
    _reset(engine)
    _page_save(engine, "MAX_TENANT_COUNT", 300)

    written = _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert "MAX_TENANT_COUNT" not in written
    assert _value(engine, "MAX_TENANT_COUNT") == 300
    assert _row(engine, "MAX_TENANT_COUNT")[2] == "ops-user"


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_page_save_back_to_the_default_still_wins_over_the_environment(engine):
    """A page save that restores the default must still block the environment."""
    _reset(engine)
    for value in (300, DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"]):
        _page_save(engine, "MAX_TENANT_COUNT", value)

    written = _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert "MAX_TENANT_COUNT" not in written
    assert _value(engine, "MAX_TENANT_COUNT") == DEFAULT_CATALOG.defaults[
        "MAX_TENANT_COUNT"
    ]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_page_save_by_an_operator_named_system_still_wins(engine):
    """The seed judgement must not be forgeable by an operator id."""
    _reset(engine)
    for value in (555, DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"]):
        _page_save(engine, "MAX_TENANT_COUNT", value, actor="system")

    written = _run_import(engine, {"MAX_TENANT_COUNT": "321"})

    assert "MAX_TENANT_COUNT" not in written
    assert _value(engine, "MAX_TENANT_COUNT") == DEFAULT_CATALOG.defaults[
        "MAX_TENANT_COUNT"
    ]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_operator_owned_row_with_untouched_timestamps_is_not_imported(engine):
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t SET updated_by = 'ops-user' "
                "WHERE configuration_key = 'MAX_TENANT_COUNT'"
            )
        )

    written = _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert "MAX_TENANT_COUNT" not in written
    assert _value(engine, "MAX_TENANT_COUNT") == DEFAULT_CATALOG.defaults[
        "MAX_TENANT_COUNT"
    ]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_row_with_an_empty_updater_is_treated_as_seeded(engine):
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t SET updated_by = '' "
                "WHERE configuration_key = 'MAX_TENANT_COUNT'"
            )
        )

    written = _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert written["MAX_TENANT_COUNT"] == 500
    assert _value(engine, "MAX_TENANT_COUNT") == 500


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_page_owned_key_with_an_invalid_environment_value_is_never_read(engine):
    _reset(engine)
    _page_save(engine, "MAX_TENANT_COUNT", 300)

    written, result = _run_import_result(
        engine, {"MAX_TENANT_COUNT": "not-an-integer", "MAX_USERS_PER_TENANT": "20"}
    )

    assert "MAX_TENANT_COUNT" not in written
    assert written["MAX_USERS_PER_TENANT"] == 20
    assert "MAX_TENANT_COUNT" not in result.stderr


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_imported_rows_carry_a_later_update_time(engine):
    """The timestamp gap is the whole idempotency marker."""
    _reset(engine)

    _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    for key in MANAGED_KEYS:
        row = _row(engine, key)
        assert row[4] > row[3], key
        assert row[2] == "system", key


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_second_import_writes_nothing(engine):
    _reset(engine)
    _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert _run_import(engine, {"MAX_TENANT_COUNT": "900"}) == {}
    assert _value(engine, "MAX_TENANT_COUNT") == 500


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_later_environment_edit_does_not_overwrite_an_imported_value(engine):
    _reset(engine)
    _run_import(engine, {"MAX_TENANT_COUNT": "500"})
    _page_save(engine, "MAX_TENANT_COUNT", 300)

    assert _run_import(engine, {"MAX_TENANT_COUNT": "900"}) == {}
    assert _value(engine, "MAX_TENANT_COUNT") == 300


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_import_does_not_change_create_time(engine):
    _reset(engine)
    before = _row(engine, "MAX_TENANT_COUNT")[3]

    _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    assert _row(engine, "MAX_TENANT_COUNT")[3] == before


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_key_missing_from_the_table_is_inserted_from_the_environment(engine):
    """A later batch adds keys the running table does not hold yet."""
    _reset(engine)
    key = "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS"
    with engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM nexent.sys_configuration_t "
                "WHERE configuration_key = :key"
            ),
            {"key": key},
        )

    written = _run_import(engine, {key: "1200"})

    assert written[key] == 1200.0
    row = _row(engine, key)
    assert row[0] == 1200.0
    assert row[1] == "system"
    assert row[4] > row[3]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_next_batch_key_is_imported_without_touching_the_first_batch(engine):
    _reset(engine)
    _run_import(engine, {"MAX_TENANT_COUNT": "500"})
    _page_save(engine, "MAX_USERS_PER_TENANT", 4242)
    key = "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS"
    with engine.begin() as connection:
        connection.execute(
            text(
                "DELETE FROM nexent.sys_configuration_t "
                "WHERE configuration_key = :key"
            ),
            {"key": key},
        )

    written = _run_import(
        engine,
        {
            "MAX_TENANT_COUNT": "900",
            "MAX_USERS_PER_TENANT": "900",
            key: "7",
        },
    )

    assert written == {key: 7}
    assert _value(engine, "MAX_TENANT_COUNT") == 500
    assert _value(engine, "MAX_USERS_PER_TENANT") == 4242
    assert _value(engine, key) == 7


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_next_batch_key_without_environment_gets_the_default(engine):
    _reset_to_first_batch(engine)

    written = _run_import(engine, {})

    for key in BATCH_TWO_KEYS:
        assert written[key] == DEFAULT_CATALOG.defaults[key], key


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_invalid_environment_value_falls_back_to_the_default(engine):
    _reset(engine)

    written, result = _run_import_result(
        engine, {"MAX_TENANT_COUNT": "0", "MAX_USERS_PER_TENANT": "20"}
    )

    assert written["MAX_TENANT_COUNT"] == DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"]
    assert written["MAX_USERS_PER_TENANT"] == 20
    assert _value(engine, "MAX_TENANT_COUNT") == DEFAULT_CATALOG.defaults[
        "MAX_TENANT_COUNT"
    ]
    assert "MAX_TENANT_COUNT" in result.stderr


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_non_finite_and_wrong_kind_values_fall_back_to_the_default(engine):
    _reset(engine)

    written = _run_import(
        engine,
        {
            "MCP_REQUEST_TIMEOUT_SECONDS": "nan",
            "RUNTIME_MCP_TOOL_TIMEOUT_SECONDS": "inf",
            "MAX_TENANT_COUNT": "1.5",
            "MAX_USERS_PER_TENANT": "20",
            "MMR_LAMBDA": "nan",
            "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS": "1.5",
        },
    )

    for key in (
        "MCP_REQUEST_TIMEOUT_SECONDS",
        "RUNTIME_MCP_TOOL_TIMEOUT_SECONDS",
        "MAX_TENANT_COUNT",
        "MMR_LAMBDA",
        "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS",
    ):
        assert written[key] == DEFAULT_CATALOG.defaults[key]
    assert written["MAX_USERS_PER_TENANT"] == 20


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_wholly_invalid_environment_writes_the_defaults(engine):
    _reset(engine)

    written = _run_import(
        engine,
        {
            "MAX_TENANT_COUNT": "bad",
            "MCP_REQUEST_TIMEOUT_SECONDS": "nan",
            "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS": "0",
            "MMR_LAMBDA": "nan",
        },
    )

    assert written == dict(DEFAULT_CATALOG.defaults)
    assert _values(engine) == dict(DEFAULT_CATALOG.defaults)


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_retired_and_non_scalar_keys_are_not_imported(engine):
    _reset(engine)
    denylist = {"tool_names": ["blocked-resource"]}
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO nexent.sys_configuration_t "
                "(configuration_key, configuration_value, created_by, updated_by, delete_flag) "
                "VALUES (:key, CAST(:value AS jsonb), 'system', 'system', 'N')"
            ),
            {"key": RESOURCE_DENYLIST_KEY, "value": json.dumps(denylist)},
        )
    previous = os.environ.get("MAX_SUPER_ADMIN_COUNT")
    os.environ["MAX_SUPER_ADMIN_COUNT"] = "7"
    try:
        written = _run_import(engine, {"MAX_TENANT_COUNT": "500"})
    finally:
        if previous is None:
            os.environ.pop("MAX_SUPER_ADMIN_COUNT", None)
        else:
            os.environ["MAX_SUPER_ADMIN_COUNT"] = previous

    assert "MAX_SUPER_ADMIN_COUNT" not in written
    assert RESOURCE_DENYLIST_KEY not in written
    assert _row(engine, "MAX_SUPER_ADMIN_COUNT") is None
    with engine.connect() as connection:
        stored = connection.execute(
            text(
                "SELECT configuration_value FROM nexent.sys_configuration_t "
                "WHERE configuration_key = :key"
            ),
            {"key": RESOURCE_DENYLIST_KEY},
        ).scalar_one()
    assert stored == denylist


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_soft_deleted_catalog_key_is_not_resurrected(engine):
    try:
        for key, raw_value in (
            ("MAX_SKILL_UPLOAD_SIZE_MB", "25"),
            ("AGENT_AUTOMATION_POLL_INTERVAL_SECONDS", "7"),
        ):
            _reset(engine)
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "UPDATE nexent.sys_configuration_t "
                        "SET configuration_value = to_jsonb(99), "
                        "updated_by = 'ops-user', delete_flag = 'Y' "
                        "WHERE configuration_key = :key"
                    ),
                    {"key": key},
                )
            deleted_before = _stored_row(engine, key, "Y")

            written = _run_import(engine, {key: raw_value})

            assert key not in written
            assert _row(engine, key) is None
            _reapply_batch_two_migration(engine)
            assert _row(engine, key) is None
            assert _stored_row(engine, key, "Y") == deleted_before
    finally:
        _reset(engine)


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_key_outside_the_catalog_does_not_block_the_import(engine):
    _reset(engine)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO nexent.sys_configuration_t "
                    "(configuration_key, configuration_value, created_by, updated_by, delete_flag) "
                    "VALUES ('FUTURE_BATCH_KEY', to_jsonb(5), 'system', 'system', 'N')"
                )
            )

        written = _run_import(
            engine, {"MAX_TENANT_COUNT": "500", "FUTURE_BATCH_KEY": "9"}
        )

        assert "FUTURE_BATCH_KEY" not in written
        assert _value(engine, "FUTURE_BATCH_KEY") == 5
        assert _value(engine, "MAX_TENANT_COUNT") == 500
    finally:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "DELETE FROM nexent.sys_configuration_t "
                    "WHERE configuration_key = 'FUTURE_BATCH_KEY'"
                )
            )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_fresh_install_creates_the_table_and_writes_the_defaults(engine):
    _drop_table(engine)
    try:
        result = _run_command(_command_environment("nexent-fresh-defaults"))

        assert result.returncode == 0, result.stderr
        assert _values(engine) == dict(DEFAULT_CATALOG.defaults)
        _assert_managed_keys_are_unique(engine)
    finally:
        _run_import(engine, {})


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_fresh_install_imports_the_environment_before_the_sql_seed(engine):
    engine.dispose()
    _drop_schema()
    try:
        environment = _command_environment("nexent-fresh-install")
        environment.update(
            {
                "MAX_TENANT_COUNT": "500",
                "MAX_CONVERSATION_TURNS": "300",
                "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS": "7",
                "HIDE_HOME_PAGE": "false",
            }
        )
        import_result = _run_command(environment)
        assert import_result.returncode == 0, import_result.stderr
        assert set(_values(engine)) == set(MANAGED_KEYS)

        migration_result = _run_migrations(MIGRATIONS_DIR)
        assert migration_result.returncode == 0, migration_result.stderr
        assert _value(engine, "MAX_TENANT_COUNT") == 500
        assert _value(engine, "MAX_CONVERSATION_TURNS") == 300
        assert _value(engine, "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS") == 7
        assert _value(engine, "HIDE_HOME_PAGE") is False
        assert _value(engine, "MAX_USERS_PER_TENANT") == DEFAULT_CATALOG.defaults[
            "MAX_USERS_PER_TENANT"
        ]
        assert _row(engine, V2_9_0_RETIRED_KEY) is None
        assert _stored_row(engine, V2_9_0_RETIRED_KEY, "Y") is not None
        assert set(_values(engine)) == set(MANAGED_KEYS)
        _assert_managed_keys_are_unique(engine)
    except BaseException:
        _restore_full_schema(engine)
        raise


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_code_created_table_matches_the_migration_shape(engine):
    """The import owns the DDL on a fresh install, so the shapes must be identical."""
    engine.dispose()
    _drop_schema()
    try:
        _run_import(engine, {})
        migration_result = _run_migrations(MIGRATIONS_DIR)
        assert migration_result.returncode == 0, migration_result.stderr
        from_code = _table_shape()
        assert from_code == MIGRATION_TABLE_SHAPE
    finally:
        _restore_full_schema(engine)


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_environment_definitions_are_untouched(engine, monkeypatch):
    _reset(engine)
    example_before = ENV_EXAMPLE.read_text(encoding="utf-8")
    monkeypatch.setenv("MAX_TENANT_COUNT", "500")
    before = {key: os.environ.get(key) for key in MANAGED_KEYS}

    with Session(engine) as session:
        import_environment_values(session)
        session.commit()

    assert {key: os.environ.get(key) for key in MANAGED_KEYS} == before
    assert ENV_EXAMPLE.read_text(encoding="utf-8") == example_before
    assignments = set(re.findall(r"(?m)^([A-Z0-9_]+)=", example_before))
    assert set(MANAGED_KEYS).isdisjoint(assignments)


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_old_env_values_survive_deployment_merge_and_import(engine, tmp_path):
    _reset(engine)
    customer_api_key = "it's `aidp` $key \"q\" \\ # hash"
    project_root, old_env = _deployment_project_root(
        tmp_path,
        {
            "MAX_TENANT_COUNT": "500",
            "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS": "7",
            "AIDP_TENANT_ID": "customer-tenant",
            "EXISTING_ONLY": "keep",
        },
    )
    unset_keys = " ".join(MANAGED_KEYS)
    python_path = os.pathsep.join((str(REPO_ROOT), str(REPO_ROOT / "backend")))
    script = f"""
set -e
source "{COMMON_SH}"
unset {unset_keys}
unset MODEL_ENGINE_ENABLED
deployment_source_root_env "{project_root}" "{project_root}/docker"
printf 'AIDP_API_KEY=%s\n' "$AIDP_API_KEY"
printf 'AIDP_SERVER_URL=%s\n' "$AIDP_SERVER_URL"
printf 'AIDP_TENANT_ID=%s\n' "$AIDP_TENANT_ID"
export PYTHONPATH="{python_path}"
export NEXENT_CONFIG_DATABASE_APPLICATION_NAME="nexent-old-env-merge"
exec "{sys.executable}" -m deploy.common.bootstrap.import_env_system_config
"""
    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=120,
        env={
            **os.environ,
            "AIDP_API_KEY": customer_api_key,
            "AIDP_SERVER_URL": "https://aidp.customer.example.internal",
            "AIDP_TENANT_ID": "process-tenant",
        },
    )

    assert result.returncode == 0, result.stderr
    assert "will retry on the next start" not in result.stderr
    assert f"AIDP_API_KEY={customer_api_key}" in result.stdout
    assert "AIDP_SERVER_URL=https://aidp.customer.example.internal" in result.stdout
    assert "AIDP_TENANT_ID=customer-tenant" in result.stdout
    merged = old_env.read_text(encoding="utf-8")
    assert merged.splitlines()[0] == "NEXENT_DOTENV_BACKTICK='`'"
    assert "MAX_TENANT_COUNT=500" in merged
    assert "EXISTING_ONLY=keep" in merged
    assert (
        'AIDP_API_KEY="it\'s ${NEXENT_DOTENV_BACKTICK}aidp'
        '${NEXENT_DOTENV_BACKTICK} \\$key \\"q\\" \\\\ # hash"'
    ) in merged
    assert merged.index("NEXENT_DOTENV_BACKTICK=") < merged.index("AIDP_API_KEY=")
    assert "AIDP_SERVER_URL='https://aidp.customer.example.internal'" in merged
    assert "AIDP_TENANT_ID=customer-tenant" in merged
    assert "mock-aidp-key" not in merged
    assert "MODEL_ENGINE_ENABLED=false" in merged

    docker = shutil.which("docker")
    compose_ready = docker is not None and subprocess.run(
        [docker, "compose", "version"],
        capture_output=True,
        text=True,
        timeout=30,
    ).returncode == 0
    if compose_ready:
        compose_file = tmp_path / "compose.yaml"
        compose_file.write_text(
            "services:\n"
            "  probe:\n"
            "    image: busybox:1.36\n"
            "    env_file:\n"
            f"      - {old_env}\n",
            encoding="utf-8",
        )
        composed = subprocess.run(
            [
                docker,
                "compose",
                "--env-file",
                str(old_env),
                "-f",
                str(compose_file),
                "config",
                "--format",
                "json",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert composed.returncode == 0, composed.stdout + composed.stderr
        environment = json.loads(composed.stdout)["services"]["probe"][
            "environment"
        ]
        parsed_api_key = environment["AIDP_API_KEY"]
        assert parsed_api_key in (
            customer_api_key,
            customer_api_key.replace("$", "$$"),
        ), parsed_api_key

    assert _value(engine, "MAX_TENANT_COUNT") == 500
    assert _value(engine, "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS") == 7
    assert _value(engine, "MAX_USERS_PER_TENANT") == DEFAULT_CATALOG.defaults[
        "MAX_USERS_PER_TENANT"
    ]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_real_docker_deploy_publication_imports_before_migrations(engine, tmp_path):
    _seed_managed_rows(engine, V2_9_0_ACTIVE_KEYS)
    batch_two_environment = _batch_two_environment()
    project_root, env_file = _deployment_project_root(
        tmp_path,
        {
            "MAX_GROUP_MEMBERS": "2000",
            "MAX_TENANT_COUNT": "500",
            **batch_two_environment,
        },
    )
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    launcher = scripts_dir / "start-backend.sh"
    shutil.copy2(LAUNCHER, launcher)
    launcher.chmod(0o755)
    _write_stub(
        scripts_dir / "run-sql-migrations.sh",
        '#!/usr/bin/env bash\n'
        'printf \'migrations:%s\\n\' "$1" >> "$ORDER_LOG"\n'
        f'exec bash "{RUN_MIGRATIONS}" "$@"\n',
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_stub(
        bin_dir / "python",
        '#!/usr/bin/env bash\n'
        'if [ "${1:-}" = "-m" ] && '
        '[ "${2:-}" = "deploy.common.bootstrap.import_env_system_config" ]; then\n'
        '  printf \'import\\n\' >> "$ORDER_LOG"\n'
        'fi\n'
        'if [ "${1:-}" = "-m" ] && '
        '[[ "${2:-}" == management.services.agent.* ]]; then\n'
        '  printf \'%s\\n\' "$2" >> "$ORDER_LOG"\n'
        '  exit 0\n'
        'fi\n'
        f'exec "{sys.executable}" "$@"\n',
    )
    publish_script = tmp_path / "publish_shared_workbench.sh"
    publish_script.write_text(_docker_publish_function(), encoding="utf-8")
    order_log = tmp_path / "order.log"
    order_log.write_text("", encoding="utf-8")
    python_path = os.pathsep.join((str(REPO_ROOT), str(REPO_ROOT / "backend")))
    unset_keys = " ".join(MANAGED_KEYS)
    script = f"""
set -e
source "{COMMON_SH}"
source "{publish_script}"
unset {unset_keys}
export PYTHONPATH="{python_path}"
export NEXENT_SQL_MIGRATION_DIR="{MIGRATIONS_DIR}"
export NEXENT_SQL_INIT_FILE="{INIT_SQL}"
export NEXENT_APP_VERSION="e2e-deploy"
export ORDER_LOG="{order_log}"
export PATH="{bin_dir}:$PATH"
deployment_source_root_env "{project_root}" "{project_root}/docker"
ROOT_ENV_FILE="$DEPLOYMENT_ROOT_ENV"
COMPOSE_DIR="{REPO_ROOT}/deploy/docker/compose"
COMPOSE_FILE_SUFFIX=".yml"
DEPLOYMENT_SELECTED_DOCKER_SERVICES="nexent-management nexent-runtime"
docker_compose_command=host_compose_run
host_compose_run() {{
  local env_file="" workdir="" entrypoint="" arg
  local -a env_overrides=()
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --env-file) env_file="$2"; shift 2 ;;
      -p|-f) shift 2 ;;
      --workdir) workdir="$2"; shift 2 ;;
      --env) env_overrides+=("$2"); shift 2 ;;
      --entrypoint) entrypoint="$2"; shift 2 ;;
      run|--rm|--no-deps|-T) shift ;;
      *) break ;;
    esac
  done
  shift
  set -a
  source "$env_file"
  set +a
  for arg in "${{env_overrides[@]}}"; do export "$arg"; done
  case "$workdir" in
    /opt/backend) workdir="{REPO_ROOT}/backend" ;;
  esac
  case "$entrypoint" in
    /opt/nexent/scripts/start-backend.sh) entrypoint="{launcher}" ;;
  esac
  cd "$workdir"
  exec "$entrypoint" "$@"
}}
publish_shared_workbench
"""
    result = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        timeout=180,
    )

    assert result.returncode == 0, result.stderr
    assert "Applying database migrations and publishing shared Workbench" in (
        result.stdout
    )
    assert "will retry on the next start" not in result.stderr
    assert order_log.read_text(encoding="utf-8").splitlines() == [
        "import",
        "migrations:--migrate",
        "management.services.agent.system.initialize",
        "management.services.agent.system.release",
    ]
    assert _value(engine, "MAX_GROUP_MEMBERS") == 2000
    assert _value(engine, "MAX_TENANT_COUNT") == 500
    for key, raw_value in batch_two_environment.items():
        assert _value(engine, key) == _parsed_environment_value(key, raw_value), key
    with Session(engine) as session:
        snapshot = SystemConfigurationRepository().load_snapshot(session)
    assert len(snapshot.values) == len(MANAGED_KEYS)
    merged_env = env_file.read_text(encoding="utf-8")
    assert "MAX_GROUP_MEMBERS=2000" in merged_env
    assert "MAX_TENANT_COUNT=500" in merged_env
    assert "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS=6" in merged_env
    assignments = set(re.findall(r"(?m)^([A-Z0-9_]+)=", ENV_EXAMPLE.read_text(encoding="utf-8")))
    assert set(MANAGED_KEYS).isdisjoint(assignments)


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_real_docker_compose_upgrade_imports_env_and_publishes_workbench(
    tmp_path,
):
    """Upgrade v2.9.0 through the real image, Compose file and deploy function."""
    _require_docker_publication_prerequisites()
    managed_environment = {
        key: _distinct_environment_value(key) for key in MANAGED_KEYS
    }
    managed_environment.update(
        {
            "MAX_GROUP_MEMBERS": "2000",
            "MCP_REQUEST_TIMEOUT_SECONDS": "25",
            "RUNTIME_MCP_TOOL_TIMEOUT_SECONDS": "90",
            "RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS": (
                DOCKER_FRACTIONAL_PARALLEL_TIMEOUT
            ),
            DOCKER_PAGE_KEY: DOCKER_PAGE_ENV_VALUE,
            "MMR_CANDIDATE_TOP_K": DOCKER_MMR_CANDIDATE,
            "MMR_FINAL_TOP_K": DOCKER_MMR_FINAL,
        }
    )
    project_name = f"nexent-e2e-{uuid.uuid4().hex[:10]}"
    project = _prepare_isolated_docker_project(
        tmp_path, project_name, managed_environment
    )
    baseline_container = f"{project_name}-baseline-migrations"
    try:
        config = _docker_compose(project, "config", "--quiet", timeout=60)
        assert config.returncode == 0, config.stdout + config.stderr
        started = _docker_compose(
            project, "up", "-d", "nexent-postgresql", timeout=180
        )
        assert started.returncode == 0, started.stdout + started.stderr
        postgres_id = (
            _docker_compose(project, "ps", "-q", "nexent-postgresql", timeout=60)
            .stdout.strip()
            .splitlines()[-1]
        )
        deadline = time.time() + 60
        while time.time() < deadline:
            ready = _docker_run(
                ["exec", postgres_id, "pg_isready", "-U", "root", "-d", "nexent"],
                timeout=10,
            )
            if ready.returncode == 0:
                break
            time.sleep(1)
        else:
            raise AssertionError("real Docker PostgreSQL did not become ready")

        baseline_sql = _write_v2_9_0_sql_tree(tmp_path)
        baseline = _docker_run(
            [
                "run",
                "--rm",
                "--name",
                baseline_container,
                "--network",
                project["network_name"],
                "--entrypoint",
                "/opt/nexent/scripts/run-sql-migrations.sh",
                "-v",
                f"{baseline_sql}:/opt/nexent/sql:ro",
                "-e",
                "POSTGRES_HOST=nexent-postgresql",
                "-e",
                "POSTGRES_PORT=5432",
                "-e",
                "POSTGRES_USER=root",
                "-e",
                "POSTGRES_DB=nexent",
                "-e",
                f"NEXENT_POSTGRES_PASSWORD={DOCKER_POSTGRES_PASSWORD}",
                "-e",
                "NEXENT_APP_VERSION=v2.9.0",
                "-e",
                "NEXENT_SQL_STARTUP_MODE=migrate",
                DOCKER_MANAGEMENT_IMAGE,
                "--migrate",
            ],
            timeout=240,
        )
        assert baseline.returncode == 0, baseline.stdout + baseline.stderr
        baseline_keys = _docker_active_keys(postgres_id)
        assert baseline_keys == set(V2_9_0_ACTIVE_KEYS)
        assert "MAX_GROUP_MEMBERS" not in baseline_keys

        page_saved = _docker_exec_psql(
            postgres_id,
            "UPDATE nexent.sys_configuration_t "
            f"SET configuration_value = '{DOCKER_PAGE_VALUE}'::jsonb, "
            "updated_by = 'operator', "
            "update_time = create_time + interval '1 second' "
            f"WHERE configuration_key = '{DOCKER_PAGE_KEY}' "
            "AND delete_flag = 'N' RETURNING 1",
        )
        assert page_saved.strip() == "1"
        baseline_rows = _docker_configuration_rows(postgres_id)
        assert baseline_rows[DOCKER_PAGE_KEY][0] == DOCKER_PAGE_VALUE
        assert baseline_rows[DOCKER_PAGE_KEY][1] == "operator"
        v2_9_0_executed_at = _docker_migration_executed_at(
            postgres_id, V2_9_0_LAST_MIGRATION
        )
        assert v2_9_0_executed_at is not None

        first = _run_real_docker_publication(project)
        first_output = first.stdout + first.stderr
        assert first.returncode == 0, first_output
        assert (
            "Imported 37 system configuration values before the SQL seed"
            in first_output
        )
        assert (
            "Adjusted conflicting environment values for MMR_FINAL_TOP_K"
            in first_output
        )
        assert (
            f"[sql-migrations] apply {BATCH_TWO_MIGRATION_ID}"
            in first_output
        )
        assert "[sql-migrations] skip v2.9.0_merged_migrations.sql" in first_output
        assert '"workbench_main"' in first_output

        rows = _docker_configuration_rows(postgres_id)
        assert set(rows) == set(MANAGED_KEYS)
        for key in MANAGED_KEYS:
            if key == DOCKER_PAGE_KEY:
                assert rows[key][0] == DOCKER_PAGE_VALUE
                assert rows[key][1] == "operator"
                continue
            if key == "MMR_FINAL_TOP_K":
                expected = DOCKER_MMR_CONVERGED
            else:
                expected = _parsed_environment_value(
                    key, managed_environment[key]
                )
            assert rows[key][0] == expected, (key, rows[key], expected)
            assert rows[key][1] == "system", (key, rows[key])
            assert rows[key][2] is True, (key, rows[key])
        assert rows["MMR_CANDIDATE_TOP_K"][0] == int(DOCKER_MMR_CANDIDATE)
        assert rows["MMR_FINAL_TOP_K"][0] <= rows["MMR_CANDIDATE_TOP_K"][0]
        assert rows["MCP_REQUEST_TIMEOUT_SECONDS"][0] == 25.0
        assert rows["RUNTIME_MCP_TOOL_TIMEOUT_SECONDS"][0] == 90.0
        assert rows["RUNTIME_PARALLEL_EXECUTOR_TIMEOUT_SECONDS"][0] == float(
            DOCKER_FRACTIONAL_PARALLEL_TIMEOUT
        )

        assert (
            _docker_migration_executed_at(
                postgres_id, BATCH_TWO_MIGRATION_ID
            )
            is not None
        )
        replayed_at = _docker_migration_executed_at(
            postgres_id, V2_9_0_LAST_MIGRATION
        )
        assert replayed_at is not None
        assert replayed_at == v2_9_0_executed_at
        assert (
            _docker_migration_executed_at(postgres_id, BATCH_TWO_MIGRATION_ID)
            is not None
        )

        merged_env = project["env_file"].read_text(encoding="utf-8")
        for key, raw_value in managed_environment.items():
            assert f"{key}={raw_value}" in merged_env
        assignments = set(
            re.findall(
                r"(?m)^([A-Z0-9_]+)=",
                ENV_EXAMPLE.read_text(encoding="utf-8"),
            )
        )
        assert set(MANAGED_KEYS).isdisjoint(assignments)

        rows_before_second = _docker_configuration_rows(postgres_id)
        second = _run_real_docker_publication(project)
        second_output = second.stdout + second.stderr
        assert second.returncode == 0, second_output
        assert (
            "System configuration environment import finished; 0 values written"
            in second_output
        )
        assert (
            "[sql-migrations] migration target is current. "
            "Skipping application SQL."
            in second_output
        )
        reapplied = re.findall(
            r"\[sql-migrations\] (?:apply|reapply) (?!__init\.sql)(\S+)",
            second_output,
        )
        assert not reapplied, f"second publication executed migrations: {reapplied}"
        assert _docker_configuration_rows(postgres_id) == rows_before_second
    finally:
        cleanup_errors = _cleanup_isolated_docker_project(
            project, baseline_container
        )
        if cleanup_errors and sys.exc_info()[0] is None:
            raise AssertionError(
                "Docker cleanup failed: " + "; ".join(cleanup_errors)
            )


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_concurrent_imports_write_each_key_once(engine):
    _reset(engine)
    results = []
    errors = []
    barrier = threading.Barrier(2, timeout=30)
    previous = {key: os.environ.get(key) for key in MANAGED_KEYS}

    def worker():
        try:
            barrier.wait(timeout=30)
            with Session(engine) as session:
                written = import_environment_values(session)
                session.commit()
            results.append(written)
        except BaseException as error:  # noqa: BLE001 - re-raised below
            errors.append(error)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    try:
        for key in MANAGED_KEYS:
            os.environ.pop(key, None)
        os.environ["MAX_TENANT_COUNT"] = "500"
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        assert not errors, errors
        assert all(not thread.is_alive() for thread in threads)
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    assert sorted(len(item) for item in results) == [0, len(MANAGED_KEYS)]
    assert _value(engine, "MAX_TENANT_COUNT") == 500
    assert set(_values(engine)) == set(MANAGED_KEYS)
    _assert_managed_keys_are_unique(engine)


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_sql_seed_after_the_import_keeps_the_imported_values(engine):
    _reset_to_first_batch(engine)
    _run_import(
        engine,
        {
            "MAX_TENANT_COUNT": "500",
            "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS": "7",
            "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS": "1200",
        },
    )

    _reapply_batch_two_migration(engine)

    assert _value(engine, "MAX_TENANT_COUNT") == 500
    assert _value(engine, "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS") == 7
    assert _value(engine, "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS") == 1200.0
    assert set(_values(engine)) == set(MANAGED_KEYS)
    _assert_managed_keys_are_unique(engine)


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_repeated_migration_after_the_import_keeps_the_values(engine):
    _reset_to_first_batch(engine)
    _run_import(
        engine,
        {
            "MAX_TENANT_COUNT": "500",
            "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS": "7",
        },
    )

    _reapply_batch_two_migration(engine)
    _reapply_batch_two_migration(engine)

    assert _value(engine, "MAX_TENANT_COUNT") == 500
    assert _value(engine, "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS") == 7
    assert set(_values(engine)) == set(MANAGED_KEYS)
    _assert_managed_keys_are_unique(engine)


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_ops_save_after_the_import_survives_the_next_start(engine):
    _reset(engine)
    _run_import(engine, {"MAX_TENANT_COUNT": "500", "MMR_LAMBDA": "0.65"})
    _page_save(engine, "MAX_TENANT_COUNT", 300)
    _page_save(engine, "MMR_LAMBDA", 0.55)

    _reapply_batch_two_migration(engine)
    assert _run_import(engine, {"MAX_TENANT_COUNT": "900", "MMR_LAMBDA": "0.75"}) == {}

    assert _value(engine, "MAX_TENANT_COUNT") == 300
    assert _value(engine, "MMR_LAMBDA") == 0.55
    assert set(_values(engine)) == set(MANAGED_KEYS)
    _assert_managed_keys_are_unique(engine)


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_imported_values_are_readable_through_the_shared_repository(engine):
    _reset(engine)
    _run_import(
        engine,
        {
            "MCP_REQUEST_TIMEOUT_SECONDS": "2.5",
            "LLM_INCLUDE_LOGPROBS": "true",
            "MAX_TENANT_COUNT": "500",
            "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS": "7",
            "MMR_LAMBDA": "0.65",
            "MMR_CANDIDATE_TOP_K": "12",
            "MMR_FINAL_TOP_K": "6",
            "HIDE_HOME_PAGE": "false",
            "A2A_AGENT_INVOCATION_TIMEOUT_SECONDS": "1200",
        },
    )

    repository = SystemConfigurationRepository()
    with Session(engine) as session:
        snapshot = repository.load_snapshot(session)

    assert snapshot.get("MCP_REQUEST_TIMEOUT_SECONDS") == 2.5
    assert snapshot.get("LLM_INCLUDE_LOGPROBS") is True
    assert snapshot.get("MAX_TENANT_COUNT") == 500
    assert snapshot.get("AGENT_AUTOMATION_POLL_INTERVAL_SECONDS") == 7
    assert snapshot.get("MMR_LAMBDA") == 0.65
    assert snapshot.get("MMR_CANDIDATE_TOP_K") == 12
    assert snapshot.get("MMR_FINAL_TOP_K") == 6
    assert snapshot.get("HIDE_HOME_PAGE") is False
    assert snapshot.get("A2A_AGENT_INVOCATION_TIMEOUT_SECONDS") == 1200.0


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_conflicting_mmr_environment_values_are_imported_as_a_valid_pair(engine):
    _reset(engine)

    written, result = _run_import_result(
        engine,
        {
            "MMR_CANDIDATE_TOP_K": "10",
            "MMR_FINAL_TOP_K": "20",
            "MAX_TENANT_COUNT": "500",
        },
    )

    assert written["MMR_CANDIDATE_TOP_K"] == 10
    assert written["MMR_FINAL_TOP_K"] == 10
    assert written["MAX_TENANT_COUNT"] == 500
    assert "Adjusted conflicting environment values for MMR_FINAL_TOP_K" in (
        result.stderr
    )
    assert "will retry on the next start" not in result.stderr
    with Session(engine) as session:
        snapshot = SystemConfigurationRepository().load_snapshot(session)
    assert snapshot.get("MMR_CANDIDATE_TOP_K") == 10
    assert snapshot.get("MMR_FINAL_TOP_K") == 10
    assert snapshot.get("MAX_TENANT_COUNT") == 500


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_page_saved_mmr_final_wins_over_conflicting_environment_candidate(engine):
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t "
                "SET configuration_value = to_jsonb(15), updated_by = 'system', "
                "update_time = create_time "
                "WHERE configuration_key = 'MMR_CANDIDATE_TOP_K'"
            )
        )
    _page_save(engine, "MMR_FINAL_TOP_K", 12)

    written, _ = _run_import_result(
        engine, {"MMR_CANDIDATE_TOP_K": "8", "MAX_TENANT_COUNT": "500"}
    )

    assert "MMR_FINAL_TOP_K" not in written
    assert written["MMR_CANDIDATE_TOP_K"] == 15
    assert _value(engine, "MMR_FINAL_TOP_K") == 12
    with Session(engine) as session:
        snapshot = SystemConfigurationRepository().load_snapshot(session)
    assert snapshot.get("MMR_CANDIDATE_TOP_K") == 15
    assert snapshot.get("MMR_FINAL_TOP_K") == 12


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_page_saved_mmr_candidate_wins_over_conflicting_environment_final(engine):
    _reset(engine)
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE nexent.sys_configuration_t "
                "SET configuration_value = to_jsonb(2), updated_by = 'system', "
                "update_time = create_time "
                "WHERE configuration_key = 'MMR_FINAL_TOP_K'"
            )
        )
    _page_save(engine, "MMR_CANDIDATE_TOP_K", 3)

    written, _ = _run_import_result(
        engine, {"MMR_FINAL_TOP_K": "20", "MAX_TENANT_COUNT": "500"}
    )

    assert "MMR_CANDIDATE_TOP_K" not in written
    assert written["MMR_FINAL_TOP_K"] == 2
    assert _value(engine, "MMR_CANDIDATE_TOP_K") == 3
    with Session(engine) as session:
        snapshot = SystemConfigurationRepository().load_snapshot(session)
    assert snapshot.get("MMR_CANDIDATE_TOP_K") == 3
    assert snapshot.get("MMR_FINAL_TOP_K") == 2


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_boolean_spellings_follow_the_historical_environment_semantics(engine):
    for raw_value, expected in (
        ("true", True),
        ("TRUE", True),
        ("True", True),
        ("1", False),
        ("0", False),
        ("yes", False),
        ("on", False),
        ("maybe", False),
        ("FALSE", False),
    ):
        _reset(engine)

        written = _run_import(
            engine, {"LLM_INCLUDE_LOGPROBS": raw_value, "MAX_TENANT_COUNT": "500"}
        )

        assert written["LLM_INCLUDE_LOGPROBS"] is expected, raw_value
        assert written["MAX_TENANT_COUNT"] == 500


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_batch_two_boolean_spellings_follow_the_environment_semantics(engine):
    for raw_value, expected in (
        ("true", True),
        ("TRUE", True),
        ("1", True),
        ("yes", True),
        ("on", True),
        ("0", False),
        ("false", False),
        ("maybe", False),
    ):
        _reset(engine)

        written = _run_import(
            engine,
            {
                "HIDE_HOME_PAGE": raw_value,
                "TAG_DOCUMENT_PROJECTION_ENABLED": raw_value,
            },
        )

        assert written["HIDE_HOME_PAGE"] is expected, raw_value
        assert written["TAG_DOCUMENT_PROJECTION_ENABLED"] is expected, raw_value


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_import_maintains_the_shared_audit_fields(engine):
    _reset(engine)
    _page_save(engine, "MAX_USERS_PER_TENANT", 4242)
    created = _row(engine, "MAX_TENANT_COUNT")[3]

    _run_import(engine, {"MAX_TENANT_COUNT": "500"})

    imported = _row(engine, "MAX_TENANT_COUNT")
    assert imported[1] == "system"
    assert imported[2] == "system"
    assert imported[5] == "N"
    assert imported[3] == created
    skipped = _row(engine, "MAX_USERS_PER_TENANT")
    assert skipped[0] == 4242
    assert skipped[2] == "ops-user"


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_import_command_commits_the_imported_values(engine):
    _reset(engine)
    environment = _command_environment()
    environment["MAX_TENANT_COUNT"] = "500"
    environment["AGENT_AUTOMATION_POLL_INTERVAL_SECONDS"] = "7"

    result = _run_command(environment)

    assert result.returncode == 0, result.stderr
    assert _value(engine, "MAX_TENANT_COUNT") == 500
    assert _value(engine, "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS") == 7
    assert f"{len(MANAGED_KEYS)} values written" in result.stderr


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_invalid_environment_value_keeps_the_startup_command_successful(engine):
    """A bad environment value falls back to its own default, not a failed import."""
    _reset(engine)
    bad_token = "not-a-number-7f3c"
    environment = _command_environment("nexent-invalid-env")
    environment.update(
        {
            "MAX_USERS_PER_TENANT": "20",
            "MAX_CONVERSATION_TURNS": "0",
            "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS": "0",
            "MAX_TENANT_COUNT": bad_token,
            "MAX_SUPER_ADMIN_COUNT": "not-a-number",
        }
    )

    result = _run_command(environment)

    assert result.returncode == 0, result.stderr
    assert "Ignoring the environment value of MAX_CONVERSATION_TURNS" in result.stderr
    assert (
        "Ignoring the environment value of AGENT_AUTOMATION_POLL_INTERVAL_SECONDS"
        in result.stderr
    )
    assert "Ignoring the environment value of MAX_TENANT_COUNT" in result.stderr
    assert bad_token not in result.stdout + result.stderr
    assert "will retry on the next start" not in result.stderr
    assert _value(engine, "MAX_USERS_PER_TENANT") == 20
    assert _value(engine, "MAX_CONVERSATION_TURNS") == DEFAULT_CATALOG.defaults[
        "MAX_CONVERSATION_TURNS"
    ]
    assert _value(engine, "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS") == (
        DEFAULT_CATALOG.defaults["AGENT_AUTOMATION_POLL_INTERVAL_SECONDS"]
    )
    assert _value(engine, "MAX_TENANT_COUNT") == DEFAULT_CATALOG.defaults[
        "MAX_TENANT_COUNT"
    ]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_mid_write_database_failure_rolls_back_the_whole_batch(engine):
    _reset_to_first_batch(engine)
    environment = _command_environment("nexent-mid-write-failure")
    environment["MAX_TENANT_COUNT"] = "500"
    environment["AGENT_AUTOMATION_POLL_INTERVAL_SECONDS"] = "7"
    try:
        _create_trigger(
            "env_import_reject",
            "BEGIN RAISE EXCEPTION 'rejected by the test'; END;",
            "MAX_USERS_PER_TENANT",
        )
        result = _run_command(environment)
    finally:
        _drop_trigger("env_import_reject")

    assert result.returncode == 0, result.stderr
    assert "will retry on the next start" in result.stderr
    assert _value(engine, "MAX_TENANT_COUNT") == DEFAULT_CATALOG.defaults[
        "MAX_TENANT_COUNT"
    ]
    assert _row(engine, "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS") is None
    row = _row(engine, "MAX_TENANT_COUNT")
    assert row[4] == row[3]

    _reapply_batch_two_migration(engine)
    assert _value(engine, "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS") == (
        DEFAULT_CATALOG.defaults["AGENT_AUTOMATION_POLL_INTERVAL_SECONDS"]
    )
    assert set(_values(engine)) == set(MANAGED_KEYS)
    _assert_managed_keys_are_unique(engine)


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_stalled_database_does_not_hang_the_startup_command(engine):
    """A frozen database must not keep the launcher waiting for the statement timeout."""
    _reset(engine)
    application_name = "nexent-stalled-import-e2e"
    environment = _command_environment(application_name)
    environment["MAX_TENANT_COUNT"] = "500"
    program = (
        "import deploy.common.bootstrap.import_env_system_config as module\n"
        "module.DATABASE_WAIT_TIMEOUT_SECONDS = 0\n"
        "module.IMPORT_DEADLINE_SECONDS = 1\n"
        "raise SystemExit(module.main())\n"
    )
    try:
        _create_trigger(
            "env_import_stall",
            "BEGIN PERFORM pg_sleep(30); RETURN NEW; END;",
            "MAX_TENANT_COUNT",
        )
        started = time.monotonic()
        result = subprocess.run(
            [sys.executable, "-c", program],
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
        )
        elapsed = time.monotonic() - started
    finally:
        _terminate_application(application_name)
        _drop_trigger("env_import_stall")

    assert result.returncode == 0, result.stderr
    # The shared statement timeout is 15s, so only the deadline can exit this fast.
    assert elapsed < 8, result.stderr
    assert "exceeded its deadline" in result.stderr
    row = _row(engine, "MAX_TENANT_COUNT")
    assert row[0] == DEFAULT_CATALOG.defaults["MAX_TENANT_COUNT"]
    assert row[4] == row[3]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_startup_command_failure_log_hides_connection_secrets(engine):
    """An unreachable database must neither block startup nor print its password."""
    _reset(engine)
    environment = _command_environment("nexent-secret-log-e2e")
    environment["POSTGRES_PORT"] = "1"
    environment["NEXENT_POSTGRES_PASSWORD"] = "s3cr3t-do-not-log"
    environment["MAX_TENANT_COUNT"] = "500"
    program = (
        "import deploy.common.bootstrap.import_env_system_config as module\n"
        "module.DATABASE_WAIT_TIMEOUT_SECONDS = 1\n"
        "raise SystemExit(module.main())\n"
    )

    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, "-c", program],
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
    )
    elapsed = time.monotonic() - started

    assert result.returncode == 0, result.stderr
    assert "will retry on the next start" in result.stderr
    assert "s3cr3t-do-not-log" not in result.stdout + result.stderr
    # The command owns the readiness probe now, so it must retry before giving up.
    assert elapsed >= 2, result.stderr
    assert elapsed < 20, result.stderr
    assert _value(engine, "MAX_TENANT_COUNT") == DEFAULT_CATALOG.defaults[
        "MAX_TENANT_COUNT"
    ]


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_launcher_imports_before_the_migrations(engine, tmp_path):
    """The real launcher runs the real import CLI and the real SQL migration runner."""
    baseline_migrations = _copy_migrations_through(tmp_path, V2_9_1_LAST_MIGRATION)
    _drop_schema_and_run_migrations(engine, baseline_migrations)
    try:
        launcher = tmp_path / "start-backend.sh"
        shutil.copy2(LAUNCHER, launcher)
        order_log = tmp_path / "order.log"
        interpreters = tmp_path / "bin"
        interpreters.mkdir()
        _write_stub(
            tmp_path / "run-sql-migrations.sh",
            '#!/usr/bin/env bash\n'
            'printf \'migrations:%s\\n\' "$1" >> "$ORDER_LOG"\n'
            f'exec bash "{RUN_MIGRATIONS}" "$@"\n',
        )
        # A symlink would hide the virtual environment, so forward to the real one.
        _write_stub(
            interpreters / "python",
            '#!/usr/bin/env bash\nprintf \'import\\n\' >> "$ORDER_LOG"\n'
            f'exec "{sys.executable}" "$@"\n',
        )
        _write_stub(
            interpreters / "nexent-app",
            '#!/usr/bin/env bash\nprintf \'app\\n\' >> "$ORDER_LOG"\n',
        )
        order_log.write_text("", encoding="utf-8")
        environment = _command_environment("nexent-launcher-e2e")
        for name in ("NEXENT_RUN_SQL_MIGRATIONS", "UMASK"):
            environment.pop(name, None)
        environment.update(
            {
                "NEXENT_SQL_STARTUP_MODE": "migrate",
                "NEXENT_SQL_MIGRATION_DIR": str(MIGRATIONS_DIR),
                "NEXENT_SQL_INIT_FILE": str(INIT_SQL),
                "NEXENT_APP_VERSION": "e2e-test",
                "ORDER_LOG": str(order_log),
                "MAX_TENANT_COUNT": "500",
                "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS": "7",
                "PATH": f"{interpreters}{os.pathsep}{os.environ['PATH']}",
            }
        )

        result = subprocess.run(
            ["bash", str(launcher), str(interpreters / "nexent-app")],
            env=environment,
            capture_output=True,
            text=True,
            timeout=180,
        )

        assert result.returncode == 0, result.stderr
        assert order_log.read_text(encoding="utf-8").splitlines() == [
            "import",
            "migrations:--migrate",
            "app",
        ]
        assert _value(engine, "MAX_TENANT_COUNT") == 500
        assert _value(engine, "AGENT_AUTOMATION_POLL_INTERVAL_SECONDS") == 7
        assert _migration_executed_at(engine, BATCH_TWO_MIGRATION_ID) is not None
        assert set(_values(engine)) == set(MANAGED_KEYS)
        _assert_managed_keys_are_unique(engine)
    except BaseException:
        _restore_full_schema(engine)
        raise


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_launcher_continues_when_the_import_command_fails(engine, tmp_path):
    _reset(engine)
    launcher = tmp_path / "start-backend.sh"
    launcher.write_text(LAUNCHER.read_text(encoding="utf-8"), encoding="utf-8")
    order_log = tmp_path / "order.log"
    interpreters = tmp_path / "bin"
    interpreters.mkdir()
    _write_stub(
        tmp_path / "run-sql-migrations.sh",
        '#!/usr/bin/env bash\nprintf \'migrations:%s\\n\' "$1" >> "$ORDER_LOG"\n',
    )
    _write_stub(
        interpreters / "python",
        '#!/usr/bin/env bash\nprintf \'import\\n\' >> "$ORDER_LOG"\nexit 23\n',
    )
    _write_stub(
        interpreters / "nexent-app",
        '#!/usr/bin/env bash\nprintf \'app\\n\' >> "$ORDER_LOG"\n',
    )
    order_log.write_text("", encoding="utf-8")
    environment = _command_environment()
    for name in ("NEXENT_RUN_SQL_MIGRATIONS", "UMASK"):
        environment.pop(name, None)
    environment.update(
        {
            "NEXENT_SQL_STARTUP_MODE": "migrate",
            "ORDER_LOG": str(order_log),
            "PATH": f"{interpreters}{os.pathsep}{os.environ['PATH']}",
        }
    )

    result = subprocess.run(
        ["bash", str(launcher), str(interpreters / "nexent-app")],
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert order_log.read_text(encoding="utf-8").splitlines() == [
        "import",
        "migrations:--migrate",
        "app",
    ]
    assert "environment import failed" in result.stderr


@pytest.mark.case_id("SYS-CONFIG-ENV-IMPORT-D3-001")
@pytest.mark.stage("D3")
def test_helm_migration_job_imports_environment_before_sql_migration(engine, tmp_path):
    """Render the real Helm chart and execute its migration Job command and env."""
    baseline_migrations = _copy_migrations_through(tmp_path, V2_9_1_LAST_MIGRATION)
    _drop_schema_and_run_migrations(engine, baseline_migrations)
    try:
        _store_row(engine, HELM_PAGE_KEY, HELM_PAGE_VALUE, "ops-user")
        settings = parse_dsn(DATABASE_URL)
        postgres = {
            "host": settings.get("host", "127.0.0.1"),
            "port": str(settings.get("port", 5432)),
            "user": settings.get("user", "root"),
            "db": settings.get("dbname", "nexent"),
            "password": settings.get("password", ""),
        }
        root_data = {
            "MAX_CONVERSATIONS_PER_USER": HELM_CONVERSATION_LIMIT,
            HELM_PAGE_KEY: HELM_ENV_PAGE_VALUE,
            "NORTHBOUND_IDEMPOTENCY_TTL_SECONDS": HELM_NORTHBOUND_TTL,
        }
        arguments = [
            "--set", "global.sandboxProvider=docker",
            "--set", "nexent-runtime.replicaCount=1",
            "--set-string", "nexent-common.secrets.jwtSecret=e2e-helm-fixture",
            "--set-string", f"nexent-common.config.postgres.host={postgres['host']}",
            "--set-string", f"nexent-common.config.postgres.port={postgres['port']}",
            "--set-string", f"nexent-common.config.postgres.user={postgres['user']}",
            "--set-string", f"nexent-common.config.postgres.db={postgres['db']}",
            "--set-string", f"nexent-common.secrets.postgresPassword={postgres['password']}",
        ]
        for key, value in root_data.items():
            encoded = base64.b64encode(value.encode("utf-8")).decode("ascii")
            arguments.extend([
                "--set-string",
                f"nexent-common.envFiles.rootData.{key}={encoded}",
            ])
        arguments.extend([
            "--show-only", "templates/sql-migration-job.yaml",
            "--show-only", "charts/nexent-common/templates/configmap.yaml",
            "--show-only", "charts/nexent-common/templates/env-secrets.yaml",
            "--show-only", "charts/nexent-common/templates/secrets.yaml",
        ])
        documents = _helm_documents(*arguments)
        job = next(
            document
            for document in documents
            if document.get("kind") == "Job"
            and document["metadata"]["labels"].get("app") == "nexent-sql-migrate"
        )
        container = job["spec"]["template"]["spec"]["containers"][0]
        assert container["command"] == ["/opt/nexent/scripts/start-backend.sh", "true"]
        assert container["envFrom"] == [
            {"configMapRef": {"name": "nexent-config"}},
            {"secretRef": {"name": "nexent-env"}},
            {"secretRef": {"name": "nexent-monitoring-env"}},
            {"secretRef": {"name": "nexent-secrets"}},
        ]
        resolved = _helm_resolved_environment(documents, container)
        assert resolved["NEXENT_SQL_STARTUP_MODE"] == "migrate"
        assert resolved["NEXENT_SQL_SKIP_IF_CURRENT"] == "true"
        assert resolved["POSTGRES_HOST"] == postgres["host"]
        assert resolved["POSTGRES_PORT"] == postgres["port"]
        assert resolved["NEXENT_POSTGRES_PASSWORD"] == postgres["password"]
        assert resolved["MAX_CONVERSATIONS_PER_USER"] == HELM_CONVERSATION_LIMIT
        assert resolved[HELM_PAGE_KEY] == HELM_ENV_PAGE_VALUE
        assert resolved["NORTHBOUND_IDEMPOTENCY_TTL_SECONDS"] == HELM_NORTHBOUND_TTL

        launcher = tmp_path / "start-backend.sh"
        shutil.copy2(LAUNCHER, launcher)
        launcher.chmod(0o755)
        order_log = tmp_path / "order.log"
        _write_stub(
            tmp_path / "run-sql-migrations.sh",
            '#!/usr/bin/env bash\n'
            'printf \'migrations:%s\\n\' "$1" >> "$ORDER_LOG"\n'
            f'exec bash "{RUN_MIGRATIONS}" "$@"\n',
        )
        interpreters = tmp_path / "bin"
        interpreters.mkdir()
        _write_stub(
            interpreters / "python",
            '#!/usr/bin/env bash\nprintf \'import\\n\' >> "$ORDER_LOG"\n'
            f'exec "{sys.executable}" "$@"\n',
        )
        order_log.write_text("", encoding="utf-8")
        environment = _command_environment("nexent-helm-migration-e2e")
        environment.update(resolved)
        environment.update(
            {
                "NEXENT_SQL_MIGRATION_DIR": str(MIGRATIONS_DIR),
                "NEXENT_SQL_INIT_FILE": str(INIT_SQL),
                "NEXENT_APP_VERSION": "e2e-helm",
                "ORDER_LOG": str(order_log),
                "PATH": f"{interpreters}{os.pathsep}{os.environ['PATH']}",
            }
        )
        for name in ("NEXENT_RUN_SQL_MIGRATIONS", "UMASK"):
            environment.pop(name, None)
        command = [
            str(launcher) if part == "/opt/nexent/scripts/start-backend.sh" else part
            for part in container["command"]
        ]
        result = subprocess.run(
            ["bash", *command],
            env=environment,
            capture_output=True,
            text=True,
            timeout=180,
        )

        assert result.returncode == 0, result.stderr
        assert order_log.read_text(encoding="utf-8").splitlines() == [
            "import",
            "migrations:--migrate",
        ]
        output = result.stdout + result.stderr
        assert "System configuration environment import finished" in output
        assert "migration check complete" in output
        assert _value(engine, "MAX_CONVERSATIONS_PER_USER") == int(
            HELM_CONVERSATION_LIMIT
        )
        assert _value(engine, HELM_PAGE_KEY) == HELM_PAGE_VALUE
        assert _value(engine, "NORTHBOUND_IDEMPOTENCY_TTL_SECONDS") == int(
            HELM_NORTHBOUND_TTL
        )
        assert _migration_executed_at(engine, BATCH_TWO_MIGRATION_ID) is not None
        assert set(_values(engine)) == set(MANAGED_KEYS)
        _assert_managed_keys_are_unique(engine)
    except BaseException:
        _restore_full_schema(engine)
        raise


def _run_command(environment, program=None):
    command = (
        [sys.executable, "-m", "deploy.common.bootstrap.import_env_system_config"]
        if program is None
        else [sys.executable, "-c", program]
    )
    return subprocess.run(
        command,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _execute_sql(statement):
    connection = _admin_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(statement)
    finally:
        connection.close()


def _create_trigger(name, body, key):
    _execute_sql(
        f"CREATE FUNCTION nexent.{name}() RETURNS trigger AS $$ {body} $$ LANGUAGE plpgsql"
    )
    _execute_sql(
        f"CREATE TRIGGER {name} BEFORE UPDATE ON nexent.sys_configuration_t "
        f"FOR EACH ROW WHEN (NEW.configuration_key = '{key}') "
        f"EXECUTE FUNCTION nexent.{name}()"
    )


def _drop_trigger(name):
    """Drop one test-owned trigger and function without touching other sessions."""
    connection = _admin_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SET lock_timeout = '10s'")
            cursor.execute(
                f"DROP TRIGGER IF EXISTS {name} ON nexent.sys_configuration_t"
            )
            cursor.execute(f"DROP FUNCTION IF EXISTS nexent.{name}()")
    finally:
        connection.close()


def _terminate_application(application_name):
    connection = _admin_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = current_database() "
                "AND application_name = %s "
                "AND pid <> pg_backend_pid()",
                (application_name,),
            )
    finally:
        connection.close()


def _table_shape():
    connection = _admin_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT column_name, data_type, character_maximum_length, "
                "numeric_precision, numeric_scale, is_nullable, column_default "
                "FROM information_schema.columns "
                "WHERE table_schema = 'nexent' AND table_name = 'sys_configuration_t' "
                "ORDER BY column_name"
            )
            columns = cursor.fetchall()
            cursor.execute(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'nexent.sys_configuration_t'::regclass ORDER BY conname"
            )
            constraints = cursor.fetchall()
            cursor.execute(
                "SELECT indexname, indexdef FROM pg_indexes "
                "WHERE schemaname = 'nexent' AND tablename = 'sys_configuration_t' "
                "ORDER BY indexname"
            )
            indexes = cursor.fetchall()
            cursor.execute(
                "SELECT obj_description('nexent.sys_configuration_t'::regclass), "
                "(SELECT json_agg(json_build_array(attname, col_description(attrelid, attnum)) "
                "ORDER BY attnum) FROM pg_attribute "
                "WHERE attrelid = 'nexent.sys_configuration_t'::regclass "
                "AND attnum > 0 AND NOT attisdropped)"
            )
            comments = cursor.fetchone()
            cursor.execute(
                "SELECT s.relname, seq.seqtypid::regtype::text "
                "FROM pg_class AS s "
                "JOIN pg_sequence AS seq ON seq.seqrelid = s.oid "
                "JOIN pg_depend AS d ON d.objid = s.oid AND d.deptype IN ('a', 'i') "
                "JOIN pg_class AS t ON t.oid = d.refobjid "
                "WHERE s.relkind = 'S' "
                "AND t.oid = 'nexent.sys_configuration_t'::regclass "
                "ORDER BY s.relname"
            )
            sequences = cursor.fetchall()
            cursor.execute(
                "SELECT grantee, privilege_type "
                "FROM information_schema.role_table_grants "
                "WHERE table_schema = 'nexent' AND table_name = 'sys_configuration_t' "
                "ORDER BY grantee, privilege_type"
            )
            grants = cursor.fetchall()
    finally:
        connection.close()
    return columns, constraints, indexes, comments, sequences, grants
