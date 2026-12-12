# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Rehearse deployment upgrades and compatibility rollback using immutable local images."""

import json
import os
from pathlib import Path
import re
import subprocess
import time
from uuid import uuid4
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = Path(__file__).with_name("release_fixture.py")
CASE_ID = "SKILL-OFFICIAL-DEPLOYMENT-D5-001"
PACKAGE = "search-web-tavily"
TENANT = "upgrade-pilot"
SCOPE = f"{TENANT}/{PACKAGE}"
MIGRATION = "v2.9.1_001_official_skill_package.sql"
SERVICES = {
    "management": ("backend.http.config_service", 5010),
    "runtime": ("backend.http.runtime_service", 5014),
}
pytestmark = [pytest.mark.case_id(CASE_ID), pytest.mark.stage("D5")]


def docker(*args, expected=0, timeout=45):
    result = subprocess.run(["docker", *args], capture_output=True, encoding="utf-8", timeout=timeout)
    if expected is not None:
        assert result.returncode == expected, result.stderr or result.stdout
    return result


def release(revision_root, phase, record_property):
    images = {}
    revisions = set()
    roles = (*SERVICES, "gateway") if phase == "candidate" else SERVICES
    for role in roles:
        key = f"NEXENT_OFFICIAL_{phase.upper()}_{role.upper()}_IMAGE"
        reference = os.getenv(key)
        if not reference:
            pytest.fail(f"{key} must identify a locally available release image")
        document, = json.loads(docker("image", "inspect", reference).stdout)
        images[role] = document["Id"]
        revision = document["Config"]["Labels"]["org.opencontainers.image.revision"]
        assert re.fullmatch(r"[0-9a-f]{40}", revision)
        revisions.add(revision)
        record_property(f"{phase}_{role}_image", images[role])
    revision, = revisions
    record_property(f"{phase}_revision", revision)
    revision_root.mkdir()
    archive = revision_root / "mounts.zip"
    subprocess.run([
        "git", "archive", "--format=zip", f"--output={archive}", revision, "--",
        "deploy/sql", "deploy/docker/assets/official-skills-zip",
    ], cwd=ROOT, check=True, timeout=25)
    with ZipFile(archive) as mounts:
        mounts.extractall(revision_root)
    return images, revision_root / "deploy"


def mount(source, target, *, writable=False):
    suffix = "" if writable else ",readonly"
    return ["--mount", f"type=bind,source={source.as_posix()},target={target}{suffix}"]


class Deployment:
    def __init__(self, network, skill_store):
        self.network = network
        self.skill_store = skill_store
        self.containers = {}
        self.password = "fixture-db-" + uuid4().hex
        self.dummy_key = "fixture-tool-" + uuid4().hex
        self.account_password = "Fixture-local-account-" + uuid4().hex

    def start(self, role, *args):
        name = f"{self.network}-{role}"
        docker("run", "--pull=never", "--detach", "--name", name, "--network", self.network,
               "--network-alias", role, *args)
        self.containers[role] = name

    def stop(self, role):
        docker("rm", "--force", "--volumes", self.containers[role])
        del self.containers[role]

    def env(self, scope, *, authenticated=False):
        values = {
            "POSTGRES_HOST": "postgres", "POSTGRES_USER": "root", "POSTGRES_DB": "nexent",
            "NEXENT_POSTGRES_PASSWORD": self.password, "REDIS_URL": "redis://redis:6379/0",
            "MINIO_ENDPOINT": "http://minio:9000", "MINIO_ACCESS_KEY": "fixture",
            "MINIO_SECRET_KEY": self.password, "RUNTIME_SERVICE_URL": "http://runtime:5014",
            "ELASTICSEARCH_HOST": "http://elasticsearch:9200", "ELASTICSEARCH_API_KEY": "",
            "JWT_SECRET": self.password, "GATEWAY_AUTH_ENABLED": str(authenticated).lower(),
            "JWT_ISSUER": "nexent", "LANGFUSE_ENABLED": "false",
            "SKILLS_PATH": "/fixture/skills", "OFFICIAL_SKILLS_ZIP_PATH": "/fixture/official",
            "OFFICIAL_SKILL_SHARED_WRITE_SCOPE": scope, "OFFICIAL_SKILL_RECOMMENDATION_SCOPE": "",
        }
        return [flag for key, value in values.items() for flag in ("--env", f"{key}={value}")]

    def migrate_sql(self, images, bundle):
        return docker(
            "run", "--pull=never", "--rm", "--network", self.network, *self.env(""),
            *mount(bundle / "sql", "/opt/nexent/sql"),
            "--entrypoint", "/opt/nexent/scripts/run-sql-migrations.sh", images["runtime"], "--migrate",
        ).stdout

    def start_services(self, images, bundle, historical, scope="", *, authenticated=False):
        for role, (module, _) in SERVICES.items():
            self.start(
                role, *self.env(scope, authenticated=authenticated), "--env", "NEXENT_SQL_STARTUP_MODE=wait",
                *mount(bundle / "sql", "/opt/nexent/sql"),
                *mount(bundle / "docker/assets/official-skills-zip", "/fixture/official"),
                *mount(historical / "docker/assets/official-skills-zip", "/fixture/historical"),
                *mount(self.skill_store, "/fixture/skills", writable=True),
                *mount(FIXTURE, "/fixture/release_fixture.py"),
                "--entrypoint", "/opt/nexent/scripts/start-backend.sh", images[role], "python", "-m", module,
            )
        for role, (_, port) in SERVICES.items():
            self.wait_ready(role, port)
        if authenticated:
            self.start(
                "gateway", *self.env(scope, authenticated=True),
                "--env", "GATEWAY_MANAGEMENT_URL=http://management:5010",
                "--env", "GATEWAY_RUNTIME_URL=http://runtime:5014",
                "--entrypoint", "python", images["gateway"], "-m", "backend.http.gateway_service",
            )
            self.wait_ready("gateway", 5013)

    def wait_ready(self, role, port):
        name = self.containers[role]
        deadline = time.monotonic() + 100
        while time.monotonic() < deadline:
            readiness = docker(
                "exec", name, "python", "-c",
                "from urllib.request import urlopen; import sys; urlopen(sys.argv[1], timeout=2).close()",
                f"http://127.0.0.1:{port}/health/ready", expected=None, timeout=5,
            )
            if readiness.returncode == 0:
                return
            if docker("inspect", "--format", "{{.State.Running}}", name).stdout.strip() != "true":
                break
            time.sleep(1)
        logs = docker("logs", "--tail", "30", name, expected=None)
        pytest.fail(f"{role} readiness failed: {logs.stderr[-3000:].replace(self.password, '[redacted]')}")

    def stop_services(self):
        if "gateway" in self.containers:
            self.stop("gateway")
        for role in SERVICES:
            self.stop(role)

    def sql(self, statement):
        return docker("exec", self.containers["postgres"], "psql", "-XAtq", "-v", "ON_ERROR_STOP=1",
                      "-U", "root", "-d", "nexent", "-c", statement).stdout.strip()

    def service_json(self, role, args, *, expected=0, seed=False):
        flags = [
            "--env", f"OFFICIAL_REHEARSAL_DUMMY_TOOL_KEY={self.dummy_key}",
            "--env", f"OFFICIAL_REHEARSAL_ACCOUNT_PASSWORD={self.account_password}",
        ] if seed else []
        result = docker("exec", *flags, self.containers[role], "python", *args, expected=None)
        if any(value in result.stdout + result.stderr for value in (self.dummy_key, self.password, self.account_password)):
            pytest.fail(f"{role} command disclosed a fixture credential", pytrace=False)
        if result.returncode != expected:
            pytest.fail(
                f"{role} command exited {result.returncode} (expected {expected})\n"
                f"{result.stdout}\n{result.stderr}",
                pytrace=False,
            )
        return json.loads(result.stdout.strip().splitlines()[-1]) if seed else json.loads(result.stdout)

    def cli(self, *flags, expected=0):
        return self.service_json("management", [
            "/opt/backend/scripts/migrate_official_skill_drafts.py", "--tenant", TENANT, "--package", PACKAGE,
            *flags,
        ], expected=expected)["rows"]

    def resolved_tools(self, agent_id, version=0):
        return self.service_json("runtime", ["-c", """
import json
import sys
from infrastructure.agent_preparation_tools import read_runtime_tool_records
from infrastructure.system_configuration.runtime import load_system_configuration
load_system_configuration()
print(json.dumps([
    {"name": record["name"], "max_results": next(
        (param.get("default") for param in record.get("params") or [] if param["name"] == "max_results"), None
    )}
    for record in read_runtime_tool_records(int(sys.argv[1]), sys.argv[2], version_no=int(sys.argv[3]))
]))
""", str(agent_id), TENANT, str(version)])


@pytest.fixture
def deployment(tmp_path):
    network = "nexent-official-img-d5-" + uuid4().hex[:12]
    store = tmp_path / "skill-store"
    store.mkdir()
    fixture = Deployment(network, store)
    docker("network", "create", "--internal", network)
    try:
        fixture.start("postgres", "--env", "POSTGRES_USER=root", "--env", "POSTGRES_DB=nexent",
                      "--env", f"POSTGRES_PASSWORD={fixture.password}", "postgres:15-alpine")
        fixture.start("redis", "redis:7-alpine")
        yield fixture
    finally:
        for role in reversed(list(fixture.containers)):
            fixture.stop(role)
        docker("network", "rm", network)
        assert not docker("ps", "--all", "--filter", f"name={network}", "--format", "{{.ID}}").stdout.strip()


def protected_rows(deployment, latest_version):
    """Compare protected rows without storing their contents in a test receipt."""
    version_or_neighbor = f"version_no BETWEEN 1 AND {latest_version} OR tenant_id = 'upgrade-neighbor'"
    return tuple(deployment.sql(f"SELECT md5(row_to_json(r)::text) FROM nexent.{table} r "
                                f"WHERE {restriction} ORDER BY md5(row_to_json(r)::text)")
                 for table, restriction in (
                     ("ag_skill_instance_t", version_or_neighbor),
                     ("ag_tool_instance_t", version_or_neighbor),
                     ("ag_skill_info_t", "tenant_id = 'upgrade-neighbor' OR source = 'custom'"),
                 ))


def test_release_image_upgrade_and_rollback(deployment, tmp_path, record_testsuite_property):
    baseline, old = release(tmp_path / "baseline", "baseline", record_testsuite_property)
    candidate, new = release(tmp_path / "candidate", "candidate", record_testsuite_property)
    assert all(baseline[role] != candidate[role] for role in SERVICES)
    apply = ("--apply", "--actor", "approved-fixture-operator")
    fixture = "/fixture/release_fixture.py"
    migration_status = f"SELECT status || ':' || executed_at FROM nexent.schema_migrations WHERE migration_id = '{MIGRATION}'"
    shared_columns = ("SELECT count(*) FROM information_schema.columns WHERE table_schema = 'nexent' "
                      "AND column_name IN ('official_package', 'uses_shared_tool_config')")
    deployment.migrate_sql(baseline, old)
    assert deployment.sql(migration_status) == ""
    assert deployment.sql(shared_columns) == "0"
    deployment.start_services(baseline, old, old)
    seeded = deployment.service_json("management", [fixture, "seed"], seed=True)
    agent_id = seeded["agent_id"]
    shared = f"SELECT uses_shared_tool_config FROM nexent.ag_skill_instance_t WHERE agent_id={agent_id} AND version_no=0"
    legacy = deployment.service_json("management", [fixture, "read"])
    assert legacy["tool_ids"] == [] and legacy["legacy_contains_key"] and legacy["files"]
    assert deployment.resolved_tools(agent_id) == []
    deployment.stop_services()

    assert f"apply {MIGRATION}" in deployment.migrate_sql(candidate, new)
    applied = deployment.sql(migration_status)
    assert applied.startswith("applied:")
    assert deployment.sql(shared_columns) == "2"
    assert f"skip {MIGRATION}" in deployment.migrate_sql(candidate, new)
    assert deployment.sql(migration_status) == applied
    protected = protected_rows(deployment, 2)
    assert all(protected)
    assert deployment.sql(shared) == "f"
    deployment.start_services(candidate, new, old)
    review = ("--repair-provenance", "--skill-id", str(seeded["skill_id"]))
    mismatch, = deployment.cli(*review, expected=1)
    assert mismatch["reason"] == "installed_skill_content_mismatch"
    historical = ("--archive-dir", "/fixture/historical")
    preview, = deployment.cli(*review, *historical)
    assert preview["status"] == "would_verify" and preview["repair_relation"]
    verified, = deployment.cli(*review, *historical, *apply)
    assert verified["status"] == "verified" and verified["sha256"] == preview["sha256"]
    denied, = deployment.cli(*apply, expected=1)
    assert denied["reason"] == "official_skill_rollout_disabled"
    assert deployment.sql(shared) == "f"
    deployment.stop_services()

    deployment.start_services(candidate, new, old, scope=SCOPE, authenticated=True)
    pending, = deployment.cli()
    assert pending["status"] == "would_migrate"
    migrated, = deployment.cli(*apply)
    assert migrated["status"] == "migrated" and deployment.sql(shared) == "t"
    repeated, = deployment.cli(*apply)
    assert repeated["status"] == "already_shared"
    published = deployment.service_json("management", [fixture, "publish"], seed=True)
    assert published == {"version": 3, "group_version": 1}
    version = published["version"]
    frozen_tools = [{"name": "tavily_search", "max_results": 9}]
    current_tools = [{"name": "tavily_search", "max_results": 11}]
    assert deployment.resolved_tools(agent_id, version) == frozen_tools
    assert deployment.resolved_tools(agent_id) == current_tools
    assert deployment.sql(
        "SELECT count(*) FROM nexent.ag_skill_instance_t "
        f"WHERE agent_id={agent_id} AND version_no={version} AND uses_shared_tool_config "
        "AND NOT COALESCE(config_values::jsonb ? 'tavily_api_key', false)"
    ) == "1"
    published_rows = protected_rows(deployment, version)
    deployment.stop_services()

    deployment.start_services(candidate, new, old)
    restore, = deployment.cli("--rollback", *apply)
    assert restore["status"] == "restored" and deployment.sql(shared) == "f"
    assert deployment.cli("--rollback", *apply) == []
    deployment.stop_services()
    deployment.start_services(baseline, old, old)
    recovered = deployment.service_json("management", [fixture, "read"])
    assert recovered == {
        "values": {"max_results": 11, "image_filter": False}, "legacy_contains_key": False,
        "tool_ids": [seeded["tool_id"]], "tool_values": {"max_results": 11, "image_filter": False},
        "has_tool_key": True, "files": legacy["files"],
    }
    assert deployment.resolved_tools(agent_id) == current_tools
    assert deployment.resolved_tools(agent_id, version) == frozen_tools
    assert protected_rows(deployment, 2) == protected
    assert protected_rows(deployment, version) == published_rows
    assert deployment.sql(migration_status) == applied
