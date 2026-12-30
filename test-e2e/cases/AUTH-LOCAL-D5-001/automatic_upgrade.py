# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Real deployment coordinator, SQL runner, import failure and recovery proof."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import time
from uuid import uuid4

import bcrypt

from shared.postgres import copy_migration_tree, run_migrations
from shared.asset_registry import AutomationInfrastructureError



def docker(*args, data=None):
    result = subprocess.run(["docker", *args], input=data.encode() if data is not None else None, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr
    return result.stdout.decode().strip()


def build_worker_image(root, image, run_id):
    context = io.BytesIO()
    with tarfile.open(fileobj=context, mode="w") as archive:
        content = ("FROM nexent/nexent:latest\nLABEL codex.test=" + run_id + "\n"
                   "RUN rm -rf /opt/deploy/sql /opt/nexent/sql /opt/deploy/common/run-sql-migrations.sh\n"
                   "COPY sql/init.sql /opt/nexent/sql/init.sql\n"
                   "COPY sql/migrations/ /opt/nexent/sql/migrations/\n"
                   "COPY sql/tools/ /opt/deploy/sql/tools/\n"
                   "COPY run-sql-migrations.sh /opt/nexent/scripts/\n"
                   'ENTRYPOINT ["sh","-c","exit 88"]\n').encode()
        info = tarfile.TarInfo("Dockerfile")
        info.size = len(content)
        archive.addfile(info, io.BytesIO(content))
        archive.add(root / "deploy/sql", arcname="sql", filter=lambda item: None if "__pycache__" in item.name else item)
        archive.add(root / "deploy/common/run-sql-migrations.sh", arcname="run-sql-migrations.sh")
    built = subprocess.run(["docker", "build", "-t", image, "-"], input=context.getvalue(), capture_output=True)
    assert built.returncode == 0, built.stderr

def assert_automatic_upgrade(root, temporary):
    # Exercise peer names containing "db" without treating Auth or Kong as the database.
    run_id = "db" + uuid4().hex
    names = {key: "supabase-auto-" + key + "-" + run_id for key in ["db", "auth", "kong"]}
    target = "auth-auto-target-" + run_id
    worker = "auth-auto-config-" + run_id
    network = "auth-auto-network-" + run_id
    image = "nexent-account-worker-test:" + run_id
    source_network = network + "-source"
    recovery_project = "auth-auto-recovery-" + run_id
    recovery_volume = recovery_project + "_db-config"
    recovery_network = recovery_project + "-network"
    old_root = temporary / "original storage"
    source_data = old_root / "volumes/db/data"
    source_data.mkdir(parents=True)
    label = "codex.test=" + run_id
    password = "IsolatedAutoTest123"
    user_id, duplicate_email_id = str(uuid4()), str(uuid4())
    encoded = bcrypt.hashpw(b"original-password", bcrypt.gensalt(rounds=4)).decode()
    release = temporary / "release"
    sql = release / "deploy/sql"
    copy_migration_tree(sql)
    migrations = sql / "migrations"
    shutil.copytree(root / "deploy/common", release / "deploy/common")
    bundle = migrations / "v2.9.0_merged_migrations.sql"
    env = {**os.environ, "SUPABASE_MIGRATION_DB_CONTAINER": names["db"],
           "SUPABASE_MIGRATION_AUTH_CONTAINER": names["auth"], "SUPABASE_MIGRATION_KONG_CONTAINER": names["kong"],
           "SUPABASE_POSTGRES_USER": "postgres", "SUPABASE_POSTGRES_DB": "postgres",
           "POSTGRES_USER": "root", "POSTGRES_DB": "postgres", "NEXENT_POSTGRES_PASSWORD": password, "APP_VERSION": "v2.10.0", "NEXENT_MANAGEMENT_IMAGE": image, "DEPLOYMENT_IMAGE_SOURCE": "local-latest"}
    # Automatic mode must recover the source password from the original container.
    for key in ("SUPABASE_POSTGRES_PASSWORD", "SUPABASE_POSTGRES_HOST", "SUPABASE_DATA_DIR", "SUPABASE_DB"):
        env.pop(key, None)
    env.update(OWNED_RUN_ID=run_id, ROOT_DIR=old_root.as_posix(), SUPABASE_MIGRATION_PROJECT=recovery_project,
               SUPABASE_MIGRATION_NETWORK=recovery_network, SUPABASE_DB_CONFIG_VOLUME=recovery_volume,
               SUPABASE_PUBLISHED_PORT="0")
    env_file = temporary / ".env"
    env_file.write_text("")
    no_python = temporary / "no-host-python"
    no_python.mkdir()
    for executable in ("python", "python3"):
        path = no_python / executable
        path.write_text('#!/usr/bin/env bash\nprintf "host Python was invoked" >&2\nexit 97\n', encoding="utf-8")
        path.chmod(0o755)
    bash = "C:/Program Files/Git/bin/bash.exe" if os.name == "nt" else "bash"

    def migrate(*, success=True, warning=None):
        # Docker discovery is scoped to this fixture even on a host running another Supabase.
        shell = r"""
        docker() {
          if [[ "$*" == 'ps -a --format {{.Names}}' ]]; then
            command docker "$@" --filter "name=$OWNED_RUN_ID"
          else
            command docker "$@"
          fi
        }
        export -f docker
        source "$1/deploy/common/common.sh"
        export DEPLOYMENT_ROOT_ENV="$2"
        deployment_upgrade_local_accounts docker nexent "$3" "$4"
        """
        shell = 'export PATH="$(cygpath -u "$5" 2>/dev/null || printf "%s" "$5"):$PATH"; ' + shell
        result = subprocess.run([bash, "-c", shell, "case", release.as_posix(), env_file.as_posix(), target, worker, no_python.as_posix()],
                                env=env, capture_output=True, text=True, check=False)
        assert result.returncode == (0 if success else 1), result.stdout + result.stderr
        assert encoded not in result.stdout + result.stderr
        assert result.stderr.count("[account-migration][preflight] Inspecting target") == 1
        if warning:
            assert "[warning]" in result.stderr and all(value in result.stderr for value in warning)
        if not success:
            return result
        output = (result.stdout.strip().splitlines() or [""])[-1]
        return json.loads(output) if output.startswith("{") else {"skipped": True}

    def query(sql):
        return docker("exec", "-i", target, "psql", "-U", "postgres", "-qAt", "-v", "ON_ERROR_STOP=1", data=sql)

    build_worker_image(root, image, run_id)
    docker("network", "create", "--label", label, network)
    docker("network", "create", "--label", label, source_network)
    try:
        for name in [target, names["db"]]:
            storage = ["-v", f"{source_data.as_posix()}:/var/lib/postgresql/data",
                       "-e", "POSTGRES_INITDB_ARGS=--locale=C"] if name == names["db"] else ["--tmpfs", "/var/lib/postgresql/data"]
            docker("run", "-d", "--name", name, "--label", label, "--network", source_network if name == names["db"] else network,
                   "-e", "POSTGRES_PASSWORD=" + password, *storage, "postgres:15-alpine")
        for name in [names["auth"], names["kong"]]:
            docker("run", "-d", "--name", name, "--label", label,
                   "--tmpfs", "/var/lib/postgresql/data", "--entrypoint", "sh", "postgres:15-alpine", "-c", "sleep 600")
        docker("run", "-d", "--name", worker, "--label", label, "--network", network,
               "-e", "POSTGRES_HOST=" + target, "-e", "POSTGRES_USER=root", "-e", "POSTGRES_DB=postgres",
               "-e", "POSTGRES_PORT=5432", "-e", "NEXENT_POSTGRES_PASSWORD=" + password,
               "--entrypoint", "sh", image, "-c", "sleep 600")
        for name in [target, names["db"]]:
            deadline = time.monotonic() + 30
            while subprocess.run(["docker", "exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "postgres"], capture_output=True, check=False).returncode:
                if time.monotonic() >= deadline:
                    raise AutomationInfrastructureError("Owned historical PostgreSQL could not initialize its source-data bind mount")
                time.sleep(0.2)
        docker("exec", "-i", names["db"], "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1",
               data="CREATE SCHEMA auth; CREATE TABLE auth.users (id uuid,email text,encrypted_password text);"
                    f"INSERT INTO auth.users VALUES ('{user_id}','auto@example.com','{encoded}'),"
                    f"('{duplicate_email_id}','auto@example.com','{encoded}');")
        run_migrations("postgres", container=target, user="postgres", revision="v2.8.5")
        query(f"ALTER ROLE root PASSWORD '{password}'")
        assert query("SELECT to_regclass('nexent.user_account_t') IS NULL") == "t"
        assert migrate()["new"]
        query(f"INSERT INTO nexent.user_tenant_t (user_id,tenant_id,user_role,user_email,delete_flag) VALUES ('{user_id}','retained-tenant','SU','conflict@example.com','N'),('{duplicate_email_id}','retained-tenant','USER','auto@example.com','N');")
        query("INSERT INTO nexent.user_tenant_t (user_id,tenant_id,user_role,user_email,delete_flag) VALUES ('api-only','api-tenant','USER',NULL,'N'); INSERT INTO nexent.user_token_info_t (user_id,delete_flag) VALUES ('api-only','Y');")
        query("INSERT INTO nexent.tenant_invitation_code_t (code_type) VALUES ('DEV_INVITE');")
        docker("stop", names["db"])
        # An ambiguous legacy role is a schema error, distinct from an email warning.
        query(f"INSERT INTO nexent.user_tenant_t (user_id,tenant_id,user_role,user_email,delete_flag) VALUES ('{user_id}','ambiguous-role','ADMIN','conflict@example.com','N')")
        assert query("SELECT count(*) FROM nexent.schema_migrations WHERE migration_id LIKE 'v%'") != "0"
        assert query("SELECT to_regclass('nexent.user_account_t') IS NULL") == "t"
        rejected = migrate(success=False)
        assert user_id in rejected.stderr, rejected.stderr
        assert docker("inspect", "--format", "{{.State.Running}}", names["db"]) == "true"
        assert query("SELECT to_regclass('nexent.ix_user_tenant_tenant_email_active') IS NOT NULL") == "t"
        assert query("SELECT count(*) FROM nexent.schema_migrations WHERE migration_id='v2.9.0_merged_migrations.sql'") == "0"
        assert query("SELECT to_regclass('nexent.user_account_t') IS NULL") == "t"
        assert query(f"SELECT user_role,user_email FROM nexent.user_tenant_t WHERE user_id='{user_id}' AND tenant_id='retained-tenant'") == "SU|conflict@example.com"
        assert all(name in docker("ps", "-a", "--format", "{{.Names}}").splitlines() for name in names.values())
        assert not (temporary / ".migration-state").exists()
        docker("stop", names["db"])
        docker("rm", names["db"])
        empty_dir = temporary / "empty-source"
        empty_dir.mkdir()
        env.update(SUPABASE_DATA_DIR=empty_dir.as_posix(), SUPABASE_POSTGRES_PASSWORD=password)
        rejected = migrate(success=False)
        assert "refusing empty source initialization" in rejected.stderr, rejected.stdout + rejected.stderr
        assert not list(empty_dir.iterdir())
        assert names["db"] not in docker("ps", "-a", "--format", "{{.Names}}").splitlines()
        del env["SUPABASE_DATA_DIR"]
        rejected = migrate(success=False)
        assert user_id in rejected.stderr and "checking original PostgreSQL data" in rejected.stderr, rejected.stdout + rejected.stderr
        assert docker("inspect", "--format", '{{index .Config.Labels "com.docker.compose.project"}}', names["db"]) == recovery_project
        assert query("SELECT to_regclass('nexent.user_account_t') IS NULL") == "t"
        query("DELETE FROM nexent.user_tenant_t WHERE tenant_id='ambiguous-role'")
        assert migrate(warning=(user_id, duplicate_email_id, "auto@example.com", "conflict@example.com"))["updated"] == 2
        assert query(f"SELECT source_metadata->>'legacy_profile_email' FROM nexent.user_account_t WHERE user_id='{user_id}'") == "conflict@example.com"
        assert (source_data / "PG_VERSION").is_file()
        assert (source_data / "global/pg_control").is_file()
        assert query("SELECT source_metadata->>'system_identity' FROM nexent.user_account_t WHERE user_id='user_id'") == "speed"
        assert query("SELECT checksum FROM nexent.schema_migrations WHERE migration_id='v2.9.0_merged_migrations.sql'") == hashlib.sha256(bundle.read_bytes()).hexdigest()
        assert int(query("SELECT count(*) FROM nexent.schema_migrations WHERE migration_id LIKE 'v%'")) == len(list(migrations.glob("*.sql")))
        docker("cp", str(migrations), f"{worker}:/tmp/auth-migrations")
        for script in ("run-sql-migrations.sh", "start-backend.sh"):
            docker("cp", str(root / "deploy/common" / script), f"{worker}:/tmp/{script}")
        docker("cp", str(sql / "init.sql"), f"{worker}:/tmp/init-auth.sql")
        sql_environment = ["exec", "-e", "NEXENT_APP_VERSION=2.9.0", "-e", "NEXENT_SQL_MIGRATION_DIR=/tmp/auth-migrations", "-e", "NEXENT_SQL_INIT_FILE=/tmp/init-auth.sql"]
        sql_command = [*sql_environment, worker, "bash", "/tmp/run-sql-migrations.sh", "--migrate"]
        startup_command = [*sql_environment, "-e", "NEXENT_SQL_STARTUP_MODE=migrate", "-e", "NEXENT_SQL_SKIP_IF_CURRENT=true",
                           worker, "bash", "/tmp/start-backend.sh", "printf", "CONFIG_STARTED\\n"]
        docker(*sql_command)
        assert query("SELECT count(*) FROM nexent.schema_migrations WHERE migration_id='v2.9.0_merged_migrations.sql'") == "1"
        assert query("SELECT count(*) FROM nexent.user_account_t WHERE user_email='auto@example.com' AND delete_flag='N'") == "2"
        assert query("SELECT roles FROM nexent.tenant_invitation_code_t") == "{DEV}"
        assert int(query("SELECT count(*) FROM nexent.role_permission_t WHERE user_role='OPS'")) >= 12
        # Real historical full-chain records survive the target deployment.
        legacy_checksum = query("SELECT checksum FROM nexent.schema_migrations WHERE migration_id='v2.8.0_merged_migrations.sql'")
        init_execution = "SELECT executed_at FROM nexent.schema_migrations WHERE migration_id='__init.sql'"
        bootstrapped_at = query(init_execution)
        assert docker(*startup_command).endswith("CONFIG_STARTED")
        assert bootstrapped_at and query(init_execution) == bootstrapped_at
        query("UPDATE nexent.schema_migrations SET checksum='force-replay' WHERE migration_id='v2.9.0_merged_migrations.sql'")
        startup = docker(*startup_command)
        assert "[sql-migrations] reapply v2.9.0_merged_migrations.sql" in startup
        assert startup.endswith("CONFIG_STARTED")
        assert query(init_execution) != bootstrapped_at
        assert query("SELECT count(*) FROM information_schema.columns WHERE table_schema='nexent' AND table_name='user_account_t' AND column_name='account_status'") == "0"
        assert query("SELECT checksum FROM nexent.schema_migrations WHERE migration_id='v2.8.0_merged_migrations.sql'") == legacy_checksum
        # Historical replay reports stale membership emails while keeping their values.
        query("ALTER TABLE nexent.user_tenant_t ADD COLUMN user_email varchar(255); "
              f"UPDATE nexent.user_tenant_t SET user_email='conflict@example.com' WHERE user_id='{user_id}'; "
              "UPDATE nexent.schema_migrations SET checksum='replay-warning' WHERE migration_id='v2.9.0_merged_migrations.sql'")
        replay = subprocess.run(["docker", *startup_command], capture_output=True, check=False)
        assert replay.returncode == 0 and b"Conflicting legacy membership email" in replay.stderr, replay.stderr
        assert b"conflict@example.com" in replay.stderr and user_id.encode() in replay.stderr
        assert b"CONFIG_STARTED" in replay.stdout
        assert query("SELECT count(*) FROM information_schema.columns WHERE table_schema='nexent' AND table_name='user_account_t' AND column_name='account_status'") == "0"
        assert query(f"SELECT password_hash FROM nexent.user_account_t WHERE user_id='{user_id}'") == encoded
        assert query(f"SELECT source_metadata->'legacy_membership_emails'->0->>'user_email' FROM nexent.user_account_t WHERE user_id='{user_id}'") == "conflict@example.com"
        docker("exec", "-i", worker, "sh", "-c", "cat > /tmp/auth-migrations/zz-test-error.sql", data="SELECT 1/0;\n")
        failed = subprocess.run(["docker", *startup_command], capture_output=True, check=False)
        assert failed.returncode != 0 and b"division by zero" in failed.stderr
        assert b"CONFIG_STARTED" not in failed.stdout
        docker("exec", worker, "rm", "/tmp/auth-migrations/zz-test-error.sql")
        docker(*sql_command)
        assert all(name not in docker("ps", "-a", "--format", "{{.Names}}").splitlines() for name in names.values())
        stored = query(f"SELECT password_hash FROM nexent.user_account_t WHERE user_id='{user_id}'")
        assert stored == encoded and bcrypt.checkpw(b"original-password", stored.encode())
        assert query(f"SELECT tenant_id FROM nexent.user_tenant_t WHERE user_id='{user_id}'") == "retained-tenant"
        assert query("SELECT delete_flag FROM nexent.user_account_t WHERE user_id='api-only'") == 'N'
        assert query("SELECT delete_flag FROM nexent.user_token_info_t WHERE user_id='api-only'") == 'Y'
        # A coverage gap in an existing table is reported even without version history.
        query(f"UPDATE nexent.user_account_t SET password_hash=NULL,password_login_enabled=false WHERE user_id='{user_id}'; "
              "DROP TABLE nexent.schema_migrations")
        env["APP_VERSION"] = "unreadable"
        assert migrate(warning=(user_id, "auto@example.com")) == {"skipped": True, "complete": False}
        assert query(f"SELECT user_email FROM nexent.user_account_t WHERE user_id='{user_id}'") == "auto@example.com"
        assert not (temporary / ".migration-state").exists()

    finally:
        existing = docker("ps", "-a", "--format", "{{.Names}}").splitlines()
        for name in [*names.values(), target, worker]:
            if name in existing:
                labels = json.loads(docker("inspect", "--format", "{{json .Config.Labels}}", name))
                if labels.get("codex.test") == run_id or labels.get("com.docker.compose.project") == recovery_project:
                    docker("rm", "-f", name)
        if docker("image", "inspect", "--format", '{{index .Config.Labels "codex.test"}}', image) == run_id:
            docker("image", "rm", image)
        for owned_network in (network, source_network):
            if docker("network", "inspect", "--format", '{{index .Labels "codex.test"}}', owned_network) == run_id:
                docker("network", "rm", owned_network)
        for kind, resource in (("network", recovery_network), ("volume", recovery_volume)):
            resources = docker(kind, "ls", "--filter", f"label=com.docker.compose.project={recovery_project}", "--format", "{{.Name}}")
            if resource in resources.splitlines():
                docker(kind, "rm", resource)
