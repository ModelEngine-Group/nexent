# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""One PostgreSQL execution contract shared by D1, D2, D3 and D5.

The fixed suite runs beside the deployed Nexent containers.  SQL therefore
executes through the PostgreSQL container instead of assuming that port 5432
is published on localhost.  Connection identity is discovered from the
container's own POSTGRES_* environment and no password is copied into logs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import subprocess
from functools import lru_cache
from contextvars import ContextVar
from contextlib import contextmanager
from urllib.parse import quote_plus

from shared.asset_registry import AssetDependencyError, AutomationInfrastructureError

# Only explicit isolated fixtures set this; parallel asyncio contexts cannot
# redirect one another's database. Administrative operations pass database=.
_isolated_database = ContextVar('nexent_test_isolated_database', default=None)


class MigrationExecutionError(subprocess.CalledProcessError):
    """Keep the complete-runner failure visible without hiding its SQL diagnostic."""

    def __str__(self) -> str:
        detail = (self.stderr or self.output or "").strip()
        return super().__str__() + ("\n" + detail[-4000:] if detail else "")


@dataclass(frozen=True)
class PostgresTarget:
    container: str
    user: str
    database: str
    password: str = field(repr=False)
    host: str
    port: int = 5432

    def sql(self, statement: str) -> str:
        """Execute test data setup and assertions, never selected migration sources."""
        result = _run([
            "docker", "exec", "-i", self.container, "psql", "-XAt", "-U", self.user,
            "-d", self.database, "-v", "ON_ERROR_STOP=1",
        ], input_text=statement)
        if result.returncode:
            raise subprocess.CalledProcessError(
                result.returncode, "owned-postgres-fixture", output=result.stdout, stderr=result.stderr,
            )
        return result.stdout.strip()

    def __call__(self, statement: str) -> str:
        return self.sql(statement)

    def migrate(self, *, revision: str | None = None, replay: bool = False) -> str:
        """Exercise every migration through the production entrypoint."""
        return run_migrations(
            self.database, container=self.container, user=self.user, revision=revision, replay=replay,
        )


def postgres_connect_kwargs() -> dict:
    """Driver keyword mapping only; does not create or reset a database."""
    target = postgres_target()
    return {
        'host': target.host, 'port': target.port, 'user': target.user,
        'password': target.password, 'dbname': _isolated_database.get() or target.database,
    }


def _run(command: list[str], *, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            command,
            input=input_text.encode("utf-8") if input_text is not None else None,
            capture_output=True,
            timeout=120,
            check=False,
        )
        return subprocess.CompletedProcess(
            result.args, result.returncode,
            result.stdout.decode("utf-8"), result.stderr.decode("utf-8"),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AutomationInfrastructureError(f"PostgreSQL container command failed: {exc}") from exc


@lru_cache(maxsize=1)
def postgres_target() -> PostgresTarget:
    container = os.environ.get("NEXENT_TEST_POSTGRES_CONTAINER", "nexent-postgresql")
    inspected = _run([
        "docker", "inspect", container,
        "--format", "{{range .Config.Env}}{{println .}}{{end}}",
    ])
    if inspected.returncode != 0:
        raise AssetDependencyError(
            "services", "postgres", dependency_case_id="D0-POSTGRES",
            detail=f"cannot inspect PostgreSQL container {container}: {inspected.stderr.strip()}",
        )
    values: dict[str, str] = {}
    for raw in inspected.stdout.splitlines():
        if "=" in raw:
            key, value = raw.split("=", 1)
            values[key] = value
    user = os.environ.get("NEXENT_TEST_PG_USER") or values.get("POSTGRES_USER")
    database = os.environ.get("NEXENT_TEST_PG_DB") or values.get("POSTGRES_DB")
    password = os.environ.get("NEXENT_TEST_PG_PASSWORD") or values.get("POSTGRES_PASSWORD")
    address = _run(["docker", "inspect", container, "--format", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}"])
    host = os.environ.get("NEXENT_TEST_PG_HOST") or address.stdout.strip()
    published_port = None
    if os.name == "nt" and not os.environ.get("NEXENT_TEST_PG_HOST"):
        ports = _run(["docker", "inspect", container, "--format", "{{json .NetworkSettings.Ports}}"])
        if ports.returncode == 0:
            bindings = (json.loads(ports.stdout) or {}).get("5432/tcp") or []
            if bindings:
                host = "127.0.0.1"
                published_port = int(bindings[0]["HostPort"])
    if not user or not database or not password or not host:
        raise AssetDependencyError(
            "services", "postgres", dependency_case_id="D0-POSTGRES",
            detail=f"cannot resolve complete PostgreSQL target from container {container}",
        )
    # On Docker Desktop hosts (Windows/macOS) the container-internal IP is not
    # reachable from the host; tests must connect through the published port.
    port_env = os.environ.get("NEXENT_TEST_PG_PORT", "").strip()
    port = int(port_env) if port_env.isdigit() else (published_port or 5432)
    return PostgresTarget(container=container, user=user, database=database, password=password, host=host, port=port)


def postgres_url(*, database: str | None = None) -> str:
    """Return an in-memory DSN for libraries that must exercise PostgreSQL types."""
    target = postgres_target()
    return (
        f"postgresql+psycopg2://{quote_plus(target.user)}:{quote_plus(target.password)}"
        f"@{target.host}:{target.port}/{quote_plus(database or _isolated_database.get() or target.database)}"
    )


def apply_product_postgres_env() -> PostgresTarget:
    """Populate the environment consumed by Nexent's database modules.

    Call this before importing ``contracts.constants.environment`` or ``infrastructure.rdb.client`` because
    those product modules resolve their connection constants at import time.
    """
    target = postgres_target()
    os.environ.update({
        "POSTGRES_HOST": target.host,
        "POSTGRES_PORT": str(target.port),
        "POSTGRES_USER": target.user,
        "POSTGRES_DB": target.database,
        "NEXENT_POSTGRES_PASSWORD": target.password,
    })
    return target


def postgres_sql(sql: str, *, database: str | None = None, tuples_only: bool = True,
                 expected_error_marker: str | None = None) -> str:
    target = postgres_target()
    command = [
        "docker", "exec", "-i", target.container,
        "psql", "-X", "-v", "ON_ERROR_STOP=1",
        "-U", target.user, "-d", database or _isolated_database.get() or target.database,
    ]
    if tuples_only:
        command.extend(["-A", "-t", "-F", "\t"])
    result = _run(command, input_text=sql)
    if result.returncode != 0:
        detail = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "unknown psql error"
        # psql appends a PL/pgSQL CONTEXT line after the actual ERROR. Preserve
        # only an explicitly expected, non-sensitive marker for callers that
        # need to retry a deliberate sentinel exception.
        if expected_error_marker and expected_error_marker in result.stderr:
            detail = expected_error_marker
        raise AutomationInfrastructureError(f"PostgreSQL statement failed: {detail}")
    return result.stdout


def postgres_scalar(sql: str, *, database: str | None = None) -> str:
    rows = [line.strip() for line in postgres_sql(sql, database=database).splitlines() if line.strip()]
    if len(rows) != 1:
        raise AutomationInfrastructureError(f"expected one PostgreSQL scalar row, received {len(rows)}")
    return rows[0]



def copy_migration_tree(destination, *, revision: str | None = None) -> str:
    """Copy an entire current or historical deployment SQL tree without selecting migrations."""
    from io import BytesIO
    from pathlib import Path, PurePosixPath
    import shutil
    import tarfile

    from shared.config import repo_root

    root = repo_root()
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    if revision is None:
        tracked = _run(["git", "-C", str(root), "ls-files", "-z", "--", "deploy/sql"])
        if tracked.returncode:
            raise AutomationInfrastructureError("Cannot enumerate the complete deployment SQL tree")
        sources = {root / value for value in tracked.stdout.split("\0") if value}
        sources.update((root / "deploy/sql").rglob("*.sql"))
        for source in sources:
            if not source.is_file():
                continue
            target = destination / source.relative_to(root / "deploy/sql")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        (destination / "VERSION").write_bytes((root / "VERSION").read_bytes())
    else:
        result = subprocess.run(
            ["git", "-C", str(root), "archive", revision, "deploy/sql", "VERSION"],
            capture_output=True, check=True, timeout=60,
        )
        with tarfile.open(fileobj=BytesIO(result.stdout)) as archive:
            for member in archive.getmembers():
                relative = PurePosixPath(member.name)
                if relative.is_absolute() or ".." in relative.parts:
                    raise ValueError("Unsafe historical migration archive")
                if not member.isfile():
                    continue
                if member.name == "VERSION":
                    target = destination / "VERSION"
                elif member.name.startswith("deploy/sql/"):
                    target = destination / Path(*relative.parts[2:])
                else:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.extractfile(member).read())
    if not (destination / "init.sql").is_file() or not list((destination / "migrations").glob("*.sql")):
        raise ValueError("A complete init.sql and migration directory are required")
    return (destination / "VERSION").read_text(encoding="utf-8").strip()

def run_migrations(
    database: str,
    *,
    container: str | None = None,
    user: str | None = None,
    revision: str | None = None,
    replay: bool = False,
    sql_tree=None,
    account_environment: dict[str, str] | None = None,
    account_preview: bool = False,
) -> str:
    """Run the complete production migration entrypoint on an owned test database.

    A historical revision selects its entire deployment SQL tree. No source
    filename, source-section marker or hand-built migration ledger is accepted.
    Replays invalidate all versioned checksums and exercise the real cascade.
    """
    from io import BytesIO
    from pathlib import Path, PurePosixPath
    import re
    import shutil
    import tarfile
    import tempfile
    from uuid import uuid4

    from shared.config import repo_root, test_root

    if container is None:
        target = postgres_target()
        container, user = target.container, user or target.user
    user = user or "postgres"
    if revision is not None and sql_tree is not None:
        raise ValueError("Select a complete historical revision or a complete prepared SQL tree")
    if account_preview and account_environment is None:
        raise ValueError("Account preview requires an explicitly owned source")
    # The deployed product database is never an implicit migration target.
    # Existing cases either own a UUID-suffixed database or a disposable container.
    owned = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]*[_-][0-9a-f]{8,}$")
    if not owned.fullmatch(database) and not owned.fullmatch(container):
        inspected = _run(["docker", "inspect", container, "--format", "{{json .Config.Labels}}"])
        labels = json.loads(inspected.stdout) if inspected.returncode == 0 else {}
        run_id = (labels or {}).get("nexent.test_run", "")
        if not re.fullmatch(r"[0-9a-f]{32}", run_id):
            raise ValueError("Full migration tests require a uniquely named owned database or container")
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", database):
        raise ValueError("Invalid test database identifier")

    root = repo_root()
    scratch = test_root() / "tmp" / "migration-inputs"
    scratch.mkdir(parents=True, exist_ok=True)
    remote = "/tmp/nexent-e2e-migrations-" + uuid4().hex

    def checked(*arguments: str, source: str | None = None, migration: bool = False) -> str:
        result = _run(["docker", *arguments], input_text=source)
        if result.returncode:
            if migration:
                raise MigrationExecutionError(
                    result.returncode, "full-production-migration-chain",
                    output=result.stdout, stderr=result.stderr,
                )
            raise AutomationInfrastructureError(
                "Full migration command failed: " + (result.stderr or result.stdout).strip()
            )
        if migration and account_environment:
            import sys
            for line in result.stderr.splitlines():
                if "WARNING:" in line:
                    print(line, file=sys.stderr)
        return result.stdout

    with tempfile.TemporaryDirectory(prefix="chain-", dir=scratch) as directory:
        staging = Path(directory)
        sql_root = staging / "sql"
        if sql_tree is None:
            version = copy_migration_tree(sql_root, revision=revision)
        else:
            shutil.copytree(sql_tree, sql_root, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            if not (sql_root / "init.sql").is_file() or not list((sql_root / "migrations").glob("*.sql")):
                raise ValueError("A complete prepared init.sql and migration directory are required")
            version_file = sql_root / "VERSION"
            version = (version_file if version_file.is_file() else root / "VERSION").read_text(encoding="utf-8").strip()
        shutil.copyfile(root / "deploy/common/run-sql-migrations.sh", staging / "run-sql-migrations.sh")
        checked("exec", container, "mkdir", "-p", remote)
        try:
            checked("cp", str(staging) + "/.", container + ":" + remote)
            if replay:
                checked(
                    "exec", "-i", container, "psql", "-X", "-U", user, "-d", database,
                    "-v", "ON_ERROR_STOP=1", source="""
DO $replay$
BEGIN
    IF to_regclass('nexent.schema_migrations') IS NOT NULL THEN
        UPDATE nexent.schema_migrations SET checksum = 'e2e-full-chain-replay'
        WHERE migration_id LIKE 'v%';
    END IF;
END
$replay$;
""",
                )
            # init.sql assigns ownership to root. Provision only the missing
            # technical owner on the explicitly designated isolated instance.
            checked(
                "exec", "-i", container, "psql", "-X", "-U", user, "-d", database,
                "-v", "ON_ERROR_STOP=1", source="""
DO $owner$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'root') THEN
        CREATE ROLE root LOGIN SUPERUSER;
    END IF;
END
$owner$;
""",
            )
            return checked(
                "exec", "-e", "POSTGRES_USER=root", "-e", "POSTGRES_DB=" + database,
                "-e", "POSTGRES_HOST=/var/run/postgresql", "-e", "NEXENT_APP_VERSION=" + version,
                "-e", "NEXENT_SQL_MIGRATION_DIR=" + remote + "/sql/migrations",
                "-e", "NEXENT_SQL_INIT_FILE=" + remote + "/sql/init.sql",
                *(["-e", "NEXENT_ACCOUNT_TOOLS=" + remote + "/sql/tools/supabase_to_postgres"]
                  + [argument for key, value in account_environment.items() for argument in ("-e", key + "=" + value)]
                  if account_environment else []),
                container, "bash", "-c", r'''
set -euo pipefail
export NEXENT_POSTGRES_PASSWORD="${POSTGRES_PASSWORD:-}"
# Normalize GNU suffix templates at the Alpine utility boundary. The actual
# production migration runner and all SQL files remain unchanged.
mktemp() {
    case "${1:-}" in
        *.XXXXXX.sql)
            local temporary
            temporary="$(command mktemp "${1%.sql}")" || return
            mv "$temporary" "$temporary.sql" || return
            printf '%s\n' "$temporary.sql"
            ;;
        *) command mktemp "$@" ;;
    esac
}
export -f mktemp
exec bash "$1/run-sql-migrations.sh" "$2"
''', "full-migration-chain", remote,
                "--preview-accounts" if account_preview else ("--migrate-with-accounts" if account_environment else "--migrate"),
                migration=True,
            )
        finally:
            if not re.fullmatch(r"/tmp/nexent-e2e-migrations-[0-9a-f]{32}", remote):
                raise ValueError("Unsafe migration input cleanup path")
            checked("exec", container, "rm", "-rf", "--", remote)


def run_migrations_for_engine(engine, *, revision: str | None = None, replay: bool = False,
                              account_environment=None, account_preview=False) -> str:
    """Resolve an existing isolated SQLAlchemy fixture to its complete migration entrypoint."""
    mapping = engine.get_execution_options().get("schema_translate_map", {})
    if mapping.get("nexent", "nexent") != "nexent":
        raise ValueError("Migration E2E fixtures must isolate databases, not rewrite the production schema")
    container = None
    if engine.url.host in ("127.0.0.1", "localhost"):
        candidates = _run(["docker", "ps", "-q", "--filter", "expose=5432"])
        for candidate in candidates.stdout.splitlines():
            inspected = _run(["docker", "inspect", candidate, "--format", "{{json .NetworkSettings.Ports}}"])
            if inspected.returncode:
                continue
            ports = json.loads(inspected.stdout) or {}
            if any(int(binding["HostPort"]) == engine.url.port for binding in ports.get("5432/tcp", []) or []):
                if container is not None:
                    raise ValueError("Ambiguous isolated PostgreSQL container")
                named = _run(["docker", "inspect", candidate, "--format", "{{.Name}}"])
                if named.returncode:
                    raise ValueError("Cannot resolve the isolated PostgreSQL container name")
                container = named.stdout.strip().lstrip("/")
    if container is None:
        target = postgres_target()
        if (engine.url.host, engine.url.port or 5432) != (target.host, target.port):
            raise ValueError("The test PostgreSQL DSN and configured test container must identify the same instance")
        container = target.container
    return run_migrations(
        engine.url.database, container=container, user=engine.url.username,
        revision=revision, replay=replay,
        account_environment=account_environment, account_preview=account_preview,
    )


@contextmanager
def migrated_database(*, revision: str | None = None):
    """Own a complete migrated database and reclaim it even after a failed upgrade."""
    from dataclasses import replace
    from uuid import uuid4

    target = postgres_target()
    database = "migration_test_" + uuid4().hex
    postgres_sql(f'CREATE DATABASE "{database}"', database="postgres")
    token = _isolated_database.set(database)
    try:
        run_migrations(database, container=target.container, user=target.user, revision=revision)
        yield replace(target, database=database)
    finally:
        _isolated_database.reset(token)
        postgres_sql(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)', database="postgres")
