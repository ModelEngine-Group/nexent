# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Repository-owned isolated PostgreSQL + Elasticsearch runtime for Ops monitoring D3 and D5 cases.

The Ops monitoring D3 and D5 cases cannot run against the deployed product stack:
they need a disposable, migrated Ops database and an empty Elasticsearch
``monitoring-*`` namespace.  This module owns that shared environment for one
test batch:

- one PostgreSQL container and one Elasticsearch container;
- a batch-unique container/network/volume naming scheme plus a batch-unique
  label used for both startup and interruption recovery;
- deployment-pinned images (``postgres:15-alpine`` and the project
  ``elasticsearch:8.17.4``), with the Elasticsearch security layer disabled;
- dynamic port binding on ``127.0.0.1`` only, so no fixed host port is reserved;
- a runtime-generated PostgreSQL password that is never written to the
  repository, a report, or a normal log;
- The Docker migration fallback caches ``postgres:15`` before creating batch
  resources. Image download time is separate from the SQL deadline.
- Ops database creation and migration through the unchanged
  ``deploy/common/run-ops-sql-migrations.sh`` script (migration logic is never
  copied here).

The runtime is used by both the repository suite worker (``suite.py``) and the
targeted developer runner (``run_cases.py``).  These cases import the
connection and migration helpers from here; they never read the dynamic values
from ``daily.env``.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from uuid import uuid4

OPS_MONITORING_CASE_IDS = frozenset({
    "OPS-AGENT-FACTS-D3-001",
    "OPS-CONTEXT-COMPACTION-D3-001",
    "OPS-TOKEN-ATTRIBUTION-D3-001",
    "OPS-MCP-TOOL-MONITORING-D3-001",
    "OPS-MODEL-MONITORING-D3-001",
    "OPS-MODEL-MONITORING-D5-001",
})

ENV_PREFIX = "OPS_MONITORING_TEST_"
ENV_POSTGRES_HOST = ENV_PREFIX + "POSTGRES_HOST"
ENV_POSTGRES_PORT = ENV_PREFIX + "POSTGRES_PORT"
ENV_POSTGRES_DB = ENV_PREFIX + "POSTGRES_DB"
ENV_POSTGRES_USER = ENV_PREFIX + "POSTGRES_USER"
ENV_POSTGRES_PASSWORD = ENV_PREFIX + "POSTGRES_PASSWORD"
ENV_ES_HOST = ENV_PREFIX + "ES_HOST"
ENV_ISOLATED = ENV_PREFIX + "ISOLATED"
ENV_POSTGRES_CONTAINER = ENV_PREFIX + "POSTGRES_CONTAINER"
ENV_DOCKER_NETWORK = ENV_PREFIX + "DOCKER_NETWORK"
ENV_BATCH_LABEL = ENV_PREFIX + "BATCH_LABEL"

DEFAULT_POSTGRES_IMAGE = "postgres:15-alpine"
# The Debian-based postgres:15 (not the alpine variant) ships GNU coreutils
# mktemp, which the deployment migration script requires: it creates temp SQL
# with a suffix (mktemp /tmp/….XXXXXX.sql), which BusyBox mktemp rejects.
DEFAULT_MIGRATION_IMAGE = "postgres:15"
DEFAULT_ELASTICSEARCH_IMAGE = "docker.elastic.co/elasticsearch/elasticsearch:8.17.4"
DEFAULT_BUSINESS_DATABASE = "nexent"
DEFAULT_OPS_DATABASE = "nexent_ops"

LABEL_KEY = "nexent.test.ops-monitoring.batch"
PG_READY_TIMEOUT_SECONDS = 120
ES_READY_TIMEOUT_SECONDS = 120
MIGRATION_IMAGE_PULL_TIMEOUT_SECONDS = 600
MIGRATION_TIMEOUT_SECONDS = 180


@dataclass(frozen=True)
class OpsMonitoringConnection:
    """Connection parameters for the isolated PostgreSQL + Elasticsearch pair.

    ``postgres_container`` and ``docker_network`` identify the batch-owned
    resources so the no-host-``psql`` migration path can reach PostgreSQL by
    container name through the shared Docker network, without any
    ``host.docker.internal`` dependency or a second PostgreSQL image version.
    """

    postgres_host: str
    postgres_port: int
    postgres_db: str
    postgres_user: str
    postgres_password: str = field(repr=False)
    es_host: str
    postgres_container: str = ""
    docker_network: str = ""
    batch_label: str = ""


class OpsMonitoringRuntimeError(RuntimeError):
    """The isolated Ops monitoring environment could not be prepared or cleaned."""


def requires_ops_monitoring_runtime(records) -> bool:
    """Whether any selected record belongs to the isolated monitoring cases."""
    return any(record.get("case_id") in OPS_MONITORING_CASE_IDS for record in records)


def eligible_monitoring_cases(records, *, blocked=frozenset()) -> list[dict]:
    """Monitoring cases that should own the shared runtime for this batch.

    Already-blocked, retired or execution-less cases never trigger container
    startup for a batch that would not actually run them.
    """
    return [
        record for record in records
        if record.get("case_id") in OPS_MONITORING_CASE_IDS
        and record.get("case_id") not in blocked
        and record.get("status") == "active"
        and bool(record.get("execution"))
    ]


def monitoring_block_rows(records, reason: str) -> dict[str, list[str]]:
    """Map a runtime startup failure to BLOCKED rows for the monitoring cases only."""
    return {record["case_id"]: [reason] for record in records
            if record.get("case_id") in OPS_MONITORING_CASE_IDS}


def load_ops_monitoring_connection() -> OpsMonitoringConnection | None:
    """Read the isolated environment from the process environment.

    Returns ``None`` when the runner did not provide a prepared isolated pair,
    so callers keep their existing safety check/skip path unchanged.
    """
    if os.environ.get(ENV_ISOLATED) != "1":
        return None
    host = os.environ.get(ENV_POSTGRES_HOST, "").strip()
    port = os.environ.get(ENV_POSTGRES_PORT, "").strip()
    database = os.environ.get(ENV_POSTGRES_DB, "").strip()
    user = os.environ.get(ENV_POSTGRES_USER, "").strip()
    password = os.environ.get(ENV_POSTGRES_PASSWORD, "")
    es_host = os.environ.get(ENV_ES_HOST, "").strip()
    container = os.environ.get(ENV_POSTGRES_CONTAINER, "").strip()
    network = os.environ.get(ENV_DOCKER_NETWORK, "").strip()
    batch_label = os.environ.get(ENV_BATCH_LABEL, "").strip()
    if not (host and port.isdigit() and database and user and password and es_host):
        return None
    return OpsMonitoringConnection(
        postgres_host=host, postgres_port=int(port), postgres_db=database,
        postgres_user=user, postgres_password=password, es_host=es_host,
        postgres_container=container, docker_network=network, batch_label=batch_label,
    )


def _repo_root(repo: Path | None) -> Path:
    if repo is not None:
        return repo
    configured = os.environ.get("NEXENT_REPO", "").strip()
    if configured:
        return Path(configured).resolve()
    return Path(__file__).resolve().parents[4]


def _has_host_migration_tools() -> bool:
    return bool(shutil.which("bash") and shutil.which("psql"))


def migrate_ops_database(
    connection: OpsMonitoringConnection,
    database: str,
    *,
    repo: Path | None = None,
    docker: str = "docker",
    timeout: int = MIGRATION_TIMEOUT_SECONDS,
) -> None:
    """Create and migrate an Ops database via the deployment's unchanged script.

    The script itself creates the target database when it does not exist and
    then applies the versioned Ops migrations.  The PostgreSQL password travels
    only through the child process environment, never through the command line.
    """
    repo = _repo_root(repo)
    script = repo / "deploy/common/run-ops-sql-migrations.sh"
    if not script.is_file():
        raise OpsMonitoringRuntimeError(f"Missing Ops migration script: {script}")
    base_env = {
        **os.environ,
        "POSTGRES_HOST": connection.postgres_host,
        "POSTGRES_PORT": str(connection.postgres_port),
        "POSTGRES_USER": connection.postgres_user,
        "NEXENT_POSTGRES_PASSWORD": connection.postgres_password,
        "POSTGRES_DB": DEFAULT_BUSINESS_DATABASE,
        "OPS_POSTGRES_DB": database,
    }
    if _has_host_migration_tools():
        try:
            subprocess.run(
                ["bash", str(script)], check=True, timeout=timeout, env=base_env,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            )
        except subprocess.TimeoutExpired as exc:
            raise OpsMonitoringRuntimeError(f"Ops SQL migration timed out after {timeout}s") from exc
        except subprocess.CalledProcessError as exc:
            raise OpsMonitoringRuntimeError(
                f"Ops migration script failed: {exc.stderr.decode(errors='replace').strip()[:500]}"
            ) from exc
        return

    # No host client: run the script inside a throwaway postgres:15 (Debian)
    # container (bash + psql + GNU mktemp) on the batch's own network, reaching
    # PostgreSQL by container name on its container port.  No host.docker.internal
    # dependency and no second PostgreSQL major version.
    if not (connection.postgres_container and connection.docker_network and connection.batch_label):
        raise OpsMonitoringRuntimeError(
            "Cannot run Ops migrations: host psql is missing and batch Docker ownership "
            "information is incomplete"
        )
    command = [
        docker, "run", "--rm",
        "--label", connection.batch_label,
        "--network", connection.docker_network,
        "-v", f"{repo}:/repo:ro",
        "-e", "POSTGRES_HOST", "-e", "POSTGRES_PORT", "-e", "POSTGRES_USER",
        "-e", "NEXENT_POSTGRES_PASSWORD", "-e", "OPS_POSTGRES_DB", "-e", "POSTGRES_DB",
        DEFAULT_MIGRATION_IMAGE, "bash", "/repo/deploy/common/run-ops-sql-migrations.sh",
    ]
    run_env = {
        **base_env,
        "POSTGRES_HOST": connection.postgres_container,
        "POSTGRES_PORT": "5432",
        "OPS_POSTGRES_DB": database,
    }
    try:
        subprocess.run(command, check=True, timeout=timeout, env=run_env, stdout=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        raise OpsMonitoringRuntimeError(f"Ops SQL migration timed out after {timeout}s") from exc
    except subprocess.CalledProcessError as exc:
        raise OpsMonitoringRuntimeError("Ops migration script failed inside the migration container") from exc


def _psycopg2():
    import psycopg2  # imported lazily so tooling does not require it at import time

    return psycopg2


def admin_connection(connection: OpsMonitoringConnection):
    """Open an autocommit administrative connection to the maintenance database."""
    psycopg2 = _psycopg2()
    admin = psycopg2.connect(
        host=connection.postgres_host, port=connection.postgres_port,
        dbname="postgres", user=connection.postgres_user, password=connection.postgres_password,
    )
    admin.autocommit = True
    return admin


def create_ops_database(connection: OpsMonitoringConnection, database: str) -> None:
    from psycopg2 import sql

    admin = admin_connection(connection)
    try:
        with admin.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    finally:
        admin.close()


def drop_ops_database(connection: OpsMonitoringConnection, database: str) -> None:
    from psycopg2 import sql

    admin = admin_connection(connection)
    try:
        with admin.cursor() as cursor:
            cursor.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(database)))
    finally:
        admin.close()


class OpsMonitoringRuntime:
    """One shared, disposable Ops monitoring environment for a single batch.

    ``start()`` performs the full preparation flow and raises on any failure;
    the caller must still invoke ``cleanup()`` (usually from a ``finally``
    block) so partially-started resources are always reclaimed, including after
    a timeout or ``KeyboardInterrupt``.
    """

    def __init__(
        self,
        repo: Path,
        *,
        record_dir: Path | None = None,
        docker: str = "docker",
        postgres_image: str = DEFAULT_POSTGRES_IMAGE,
        elasticsearch_image: str = DEFAULT_ELASTICSEARCH_IMAGE,
        postgres_user: str = "postgres",
        ops_database: str = DEFAULT_OPS_DATABASE,
    ):
        self.repo = repo
        self.record_dir = record_dir
        self.docker = docker
        self.postgres_image = postgres_image
        self.elasticsearch_image = elasticsearch_image
        self.postgres_user = postgres_user
        self.ops_database = ops_database
        self.batch_id = uuid4().hex
        self.label = f"{LABEL_KEY}={self.batch_id}"
        self.network = f"nexent-ops-mt-net-{self.batch_id}"
        self.pg_container = f"nexent-ops-mt-pg-{self.batch_id}"
        self.es_container = f"nexent-ops-mt-es-{self.batch_id}"
        self.pg_volume = f"nexent-ops-mt-pg-data-{self.batch_id}"
        self.es_volume = f"nexent-ops-mt-es-data-{self.batch_id}"
        self.postgres_password = secrets.token_hex(16)
        self.postgres_port: int | None = None
        self.es_port: int | None = None
        self._isolated = False
        self._prepare_record: dict | None = None
        self._cleanup_record: dict | None = None

    def _run(self, command: list[str], *, env: dict | None = None,
             timeout: int | None = None) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                command, capture_output=True, text=True, env=env, timeout=timeout, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise OpsMonitoringRuntimeError(f"Docker command timed out after {timeout}s: {' '.join(command)}") from exc
        except OSError as exc:
            raise OpsMonitoringRuntimeError(f"Docker command failed: {' '.join(command)}") from exc

    def _require_success(self, result: subprocess.CompletedProcess, context: str) -> None:
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            raise OpsMonitoringRuntimeError(
                f"{context} failed: {detail[:500] if detail else 'non-zero exit'}"
            )

    def _published_port(self, container: str, container_port: int) -> int:
        result = self._run([
            self.docker, "inspect", container, "--format", "{{json .NetworkSettings.Ports}}",
        ])
        self._require_success(result, f"inspect {container}")
        try:
            mapping = json.loads(result.stdout.strip())
            bindings = mapping.get(f"{container_port}/tcp") or []
            return int(bindings[0]["HostPort"])
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise OpsMonitoringRuntimeError(
                f"cannot resolve published port {container_port} for {container}"
            ) from exc

    def _docker_ids(self, kind: str) -> list[str]:
        command = [self.docker, kind, "ls"]
        if kind == "container":
            command.append("-a")
        command += ["--filter", f"label={self.label}", "-q"]
        result = self._run(command)
        self._require_success(result, f"list {kind} by label")
        return result.stdout.split()

    def _prepare_migration_image(self) -> None:
        """Only the Docker fallback needs a GNU mktemp-capable migration image."""
        if _has_host_migration_tools():
            return
        cached = self._run([self.docker, "image", "ls", "--quiet", DEFAULT_MIGRATION_IMAGE], timeout=15)
        self._require_success(cached, "check Ops migration image cache")
        if not cached.stdout.strip():
            pulled = self._run([self.docker, "pull", DEFAULT_MIGRATION_IMAGE],
                               timeout=MIGRATION_IMAGE_PULL_TIMEOUT_SECONDS)
            self._require_success(pulled, f"pull Ops migration image {DEFAULT_MIGRATION_IMAGE}")

    def _create_network(self) -> None:
        self._require_success(
            self._run([self.docker, "network", "create", "--label", self.label, self.network]),
            "create network",
        )

    def _create_volumes(self) -> None:
        for volume in (self.pg_volume, self.es_volume):
            self._require_success(
                self._run([self.docker, "volume", "create", "--label", self.label, volume]),
                "create volume",
            )

    def _start_postgres(self) -> None:
        self._require_success(self._run([
            self.docker, "run", "-d", "--name", self.pg_container,
            "--network", self.network, "--label", self.label,
            "-e", f"POSTGRES_USER={self.postgres_user}",
            "-e", "POSTGRES_PASSWORD",
            "-e", f"POSTGRES_DB={DEFAULT_BUSINESS_DATABASE}",
            "-p", "127.0.0.1::5432",
            "-v", f"{self.pg_volume}:/var/lib/postgresql/data",
            self.postgres_image,
        ], env={**os.environ, "POSTGRES_PASSWORD": self.postgres_password}), "start PostgreSQL")
        self.postgres_port = self._published_port(self.pg_container, 5432)
        self._wait_postgres()

    def _wait_postgres(self) -> None:
        deadline = time.monotonic() + PG_READY_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            result = self._run([
                self.docker, "exec", self.pg_container, "pg_isready",
                "-U", self.postgres_user, "-d", "postgres",
            ])
            if result.returncode == 0:
                return
            time.sleep(1)
        raise OpsMonitoringRuntimeError("PostgreSQL did not become ready before the deadline")

    def _start_elasticsearch(self) -> None:
        self._require_success(self._run([
            self.docker, "run", "-d", "--name", self.es_container,
            "--network", self.network, "--label", self.label,
            "-e", "discovery.type=single-node",
            "-e", "xpack.security.enabled=false",
            "-e", "xpack.security.http.ssl.enabled=false",
            "-e", "xpack.security.transport.ssl.enabled=false",
            "-e", "ES_JAVA_OPTS=-Xms512m -Xmx512m",
            "-e", "node.name=ops-es-test",
            "-e", "bootstrap.memory_lock=false",
            "-p", "127.0.0.1::9200",
            "-v", f"{self.es_volume}:/usr/share/elasticsearch/data",
            self.elasticsearch_image,
        ]), "start Elasticsearch")
        self.es_port = self._published_port(self.es_container, 9200)
        self._wait_elasticsearch()

    def _wait_elasticsearch(self) -> None:
        deadline = time.monotonic() + ES_READY_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if self._elasticsearch_health_ok():
                return
            time.sleep(2)
        raise OpsMonitoringRuntimeError("Elasticsearch did not become ready before the deadline")

    def _elasticsearch_health_ok(self) -> bool:
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{self.es_port}/_cluster/health", timeout=5,
            ) as response:
                payload = json.loads(response.read().decode("utf-8"))
                return payload.get("status") in {"green", "yellow"}
        except (OSError, ValueError):
            return False

    def _prepare_ops_database(self) -> None:
        migrate_ops_database(self.connection(), self.ops_database, repo=self.repo, docker=self.docker)

    def _verify_monitoring_namespace_empty(self) -> None:
        indices = self._es_json(f"/_cat/indices/monitoring-*?format=json", not_found=[])
        templates = self._es_json("/_index_template/monitoring-*", not_found={"index_templates": []})
        if indices or templates.get("index_templates"):
            raise OpsMonitoringRuntimeError(
                "Elasticsearch monitoring namespace is not empty; refusing to reuse a shared instance"
            )

    def _es_json(self, path: str, *, not_found: object = None) -> object:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.es_port}{path}", timeout=5) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and not_found is not None:
                return not_found
            raise OpsMonitoringRuntimeError(f"Elasticsearch probe failed: {path}") from exc
        except (OSError, ValueError) as exc:
            raise OpsMonitoringRuntimeError(f"Elasticsearch probe failed: {path}") from exc

    def connection(self) -> OpsMonitoringConnection:
        assert self.postgres_port is not None, "PostgreSQL port is not ready"
        assert self.es_port is not None, "Elasticsearch port is not ready"
        return OpsMonitoringConnection(
            postgres_host="127.0.0.1",
            postgres_port=self.postgres_port,
            postgres_db=self.ops_database,
            postgres_user=self.postgres_user,
            postgres_password=self.postgres_password,
            es_host=f"http://127.0.0.1:{self.es_port}",
            postgres_container=self.pg_container,
            docker_network=self.network,
            batch_label=self.label,
        )

    def environment(self) -> dict[str, str]:
        """Injected parameters; ``ISOLATED`` is set only after full preparation."""
        values = {
            ENV_POSTGRES_HOST: "127.0.0.1",
            ENV_POSTGRES_DB: self.ops_database,
            ENV_POSTGRES_USER: self.postgres_user,
            ENV_POSTGRES_PASSWORD: self.postgres_password,
            ENV_ES_HOST: f"http://127.0.0.1:{self.es_port}",
            ENV_POSTGRES_CONTAINER: self.pg_container,
            ENV_DOCKER_NETWORK: self.network,
            ENV_BATCH_LABEL: self.label,
        }
        if self.postgres_port is not None:
            values[ENV_POSTGRES_PORT] = str(self.postgres_port)
        if self._isolated:
            values[ENV_ISOLATED] = "1"
        return values

    def case_environment(self, case_id: str, base_env: dict[str, str]) -> dict[str, str]:
        """Expose the managed connection only to the monitoring D3 cases."""
        if self._isolated and case_id in OPS_MONITORING_CASE_IDS:
            return {**base_env, **self.environment()}
        return base_env

    def start(self) -> dict[str, str]:
        """Prepare the shared environment and return the injected parameters.

        Raises on any failure; the caller still owns ``cleanup()`` so partial
        resources are reclaimed from its ``finally`` block.
        """
        try:
            self._prepare_migration_image()
            self._create_network()
            self._create_volumes()
            self._start_postgres()
            self._start_elasticsearch()
            self._prepare_ops_database()
            self._verify_monitoring_namespace_empty()
            self._isolated = True
            self._prepare_record = self._build_prepare_record(status="READY")
            self._save_record("prepare-record.json", self._prepare_record)
            return self.environment()
        except BaseException:
            self._prepare_record = self._build_prepare_record(status="FAILED")
            try:
                self._save_record("prepare-record.json", self._prepare_record)
            except OSError:
                pass
            raise

    def _build_prepare_record(self, *, status: str) -> dict:
        return {
            "schema_version": 1,
            "status": status,
            "batch_id": self.batch_id,
            "label": self.label,
            "postgres_image": self.postgres_image,
            "elasticsearch_image": self.elasticsearch_image,
            "network": self.network,
            "postgres_container": self.pg_container,
            "elasticsearch_container": self.es_container,
            "postgres_volume": self.pg_volume,
            "elasticsearch_volume": self.es_volume,
            "postgres_port": self.postgres_port,
            "elasticsearch_port": self.es_port,
            "ops_database": self.ops_database,
            "isolated": self._isolated,
        }

    def cleanup(self) -> bool:
        """Remove only the resources carrying this batch's unique label.

        Never removes a container, network or volume by a broad name; the label
        filter guarantees interruption recovery cannot delete another batch's
        resources.  Returns ``False`` when any class failed to clean.
        """
        problems: list[str] = []
        for kind in ("container", "network", "volume"):
            try:
                for resource in self._docker_ids(kind):
                    command = {
                        "container": ["rm", "-f"], "network": ["network", "rm"], "volume": ["volume", "rm"],
                    }[kind]
                    self._require_success(self._run([self.docker, *command, resource]), f"remove {kind}")
            except OpsMonitoringRuntimeError as exc:
                problems.append(f"{kind}: {exc}")
            except Exception as exc:
                problems.append(f"{kind}: {type(exc).__name__}")
        self._cleanup_record = {
            "schema_version": 1,
            "batch_id": self.batch_id,
            "label": self.label,
            "status": "CLEAN" if not problems else "CLEANUP_FAILED",
            "problems": problems,
        }
        try:
            self._save_record("cleanup-record.json", self._cleanup_record)
        except OSError:
            pass
        return not problems

    def _save_record(self, name: str, payload: dict) -> None:
        if self.record_dir is None:
            return
        self.record_dir.mkdir(parents=True, exist_ok=True)
        path = self.record_dir / name
        temporary = path.with_suffix(path.suffix + ".next")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
