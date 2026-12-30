# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the actual Bash worker at the psql process boundary."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
TOOLS = ROOT / "deploy/sql/tools/supabase_to_postgres"


@pytest.fixture
def worker(tmp_path):
    bash = shutil.which("bash") or "bash"
    fake = tmp_path / "psql"
    fake.write_text(r"""#!/bin/bash
set -eu
if [[ "$*" == *"SELECT 1"* ]]; then exit 0; fi
if [ "$PGPASSWORD" = source-secret ]; then
    echo '{"email":"private-source-row"}'
    echo 'sensitive diagnostic' >&2
    exit "${SOURCE_STATUS:-0}"
fi
[ "$PGPASSWORD" = target-secret ]
while [ "$1" != -f ]; do shift; done
cp "$2" "$TEST_DIR/plan"
if grep -q 'nexent-account-bundle' "$2"; then
    cp "$(sed -n "s/.*'\(.*nexent-account-bundle[^']*\)'.*/\1/p" "$2" | head -1)" "$TEST_DIR/bundle"
fi
echo 'psql:bundle.sql:21: ERROR:  private-source-row' >&2
echo 'CONTEXT: COPY account_snapshot, line 1: source-secret' >&2
echo 'psql:bundle.sql:22: ERROR:  NEXENT_ACCOUNT_CONFLICT=["historical-user"]' >&2
echo 'psql:bundle.sql:23: WARNING:  [account-migration][warning] Incomplete account coverage {"user_id":"missing"}' >&2
if [ -n "${RECEIPT:-}" ]; then printf 'NEXENT_ACCOUNT_RESULT=%s\n' "$RECEIPT"; fi
exit "${TARGET_STATUS:-0}"
""", encoding="utf-8")
    fake.chmod(0o755)

    def run(*args, script="worker.sh", **overrides):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("NEXENT_", "POSTGRES_", "SUPABASE_", "PG"))}
        env.update(
            PATH=str(tmp_path) + os.pathsep + env["PATH"], TEST_DIR=str(tmp_path),
            POSTGRES_HOST="target", NEXENT_POSTGRES_PASSWORD="target-secret",
            SUPABASE_POSTGRES_HOST="source", SUPABASE_POSTGRES_PORT="5432",
            SUPABASE_POSTGRES_USER="postgres", SUPABASE_POSTGRES_DB="source",
            SUPABASE_POSTGRES_PASSWORD="source-secret", NEXENT_ACCOUNT_TOOLS=str(TOOLS),
            NEXENT_ACCOUNT_WAIT_SECONDS="1", RECEIPT='{"committed":true}',
        )
        env.update(overrides)
        result = subprocess.run(
            [bash, str(TOOLS / script), *args], cwd=ROOT, env=env, capture_output=True,
            text=True, check=False, timeout=15,
        )
        assert "target-secret" not in result.stdout + result.stderr
        assert "source-secret" not in result.stdout + result.stderr
        return result

    return run


@pytest.mark.parametrize("args,mode", [
    ([], "--preview-accounts"),
    (["--apply"], "--apply-accounts"),
    (["--deploy", "--apply"], "--migrate-with-accounts"),
])
@pytest.mark.parametrize("overrides", [{}, {
    "NEXENT_SQL_MIGRATION_DIR": "/mounted/sql/migrations",
    "NEXENT_SQL_INIT_FILE": "/mounted/sql/init.sql",
}])
@pytest.mark.parametrize("layout", ["installed", "repository"])
def test_worker_resolves_sql_tree_for_layout_and_preserves_overrides(worker, tmp_path, args, mode, overrides, layout):
    script = TOOLS / "worker.sh"
    defaults = {}
    runner = "/opt/nexent/scripts/run-sql-migrations.sh"
    if layout == "installed":
        script = tmp_path / "installed/sql/tools/supabase_to_postgres/worker.sh"
        script.parent.mkdir(parents=True)
        shutil.copyfile(TOOLS / "worker.sh", script)
    else:
        runner = str(ROOT / "deploy/common/run-sql-migrations.sh")
        defaults = {
            "NEXENT_SQL_MIGRATION_DIR": str(ROOT / "deploy/sql/migrations"),
            "NEXENT_SQL_INIT_FILE": str(ROOT / "deploy/sql/init.sql"),
        }
    # Capture the real worker's runner boundary without invoking a database client.
    nested_bash = tmp_path / "bash"
    nested_bash.write_text('''#!/bin/sh
set -eu
printf '%s\\n' "$@" > "$TEST_DIR/runner"
printf '%s\\n' "${NEXENT_SQL_MIGRATION_DIR-unset}" "${NEXENT_SQL_INIT_FILE-unset}" > "$TEST_DIR/sql-paths"
printf 'NEXENT_ACCOUNT_RESULT={"committed":true}\\n'
''', encoding="utf-8")
    nested_bash.chmod(0o755)
    result = worker(*args, script=str(script), **overrides)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"committed": True}
    selected_runner, selected_mode = (tmp_path / "runner").read_text().splitlines()
    assert Path(selected_runner).resolve() == Path(runner).resolve()
    assert selected_mode == mode
    assert (tmp_path / "sql-paths").read_text().splitlines() == [
        overrides.get("NEXENT_SQL_MIGRATION_DIR", defaults.get("NEXENT_SQL_MIGRATION_DIR", "unset")),
        overrides.get("NEXENT_SQL_INIT_FILE", defaults.get("NEXENT_SQL_INIT_FILE", "unset")),
    ]


@pytest.mark.parametrize("args", [[], ["--apply"], ["--deploy", "--apply"]])
def test_worker_limits_output_to_final_receipt_and_safe_warnings(worker, args):
    receipt = {"committed": "--apply" in args, "dry_run": "--apply" not in args}
    result = worker(*args, RECEIPT=json.dumps(receipt))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == receipt
    assert "private-source-row" not in result.stderr
    assert "historical-user" in result.stderr and "missing" in result.stderr


@pytest.mark.parametrize("overrides", [{"TARGET_STATUS": "3"}, {"RECEIPT": ""}])
def test_worker_failure_never_publishes_a_receipt(worker, overrides):
    result = worker("--apply", "--deploy", **overrides)
    assert result.returncode != 0
    assert not result.stdout and "retained" in result.stderr
    assert "private-source-row" not in result.stderr


@pytest.mark.parametrize("status", ["0", "1"])
def test_source_completion_marker_requires_a_successful_snapshot(worker, status):
    result = worker(script="export_accounts.sh", SOURCE_STATUS=status)
    assert result.returncode == int(status)
    assert "sensitive diagnostic" not in result.stderr
    assert result.stdout.startswith('{"email":"private-source-row"}')
    assert ('{"complete":true}' in result.stdout) == (status == "0")


@pytest.mark.parametrize("args", [["--deploy"], ["--wait-timeout", "0"], ["--wait-timeout", "301"], ["--other"]])
def test_worker_rejects_invalid_options_before_psql(worker, args, tmp_path):
    assert worker(*args).returncode == 2
    assert not (tmp_path / "plan").exists()


@pytest.mark.parametrize("key", ["POSTGRES_HOST", "NEXENT_POSTGRES_PASSWORD"])
def test_worker_rejects_missing_target_credentials(worker, key):
    result = worker(**{key: ""})
    assert result.returncode == 1 and "missing" in result.stderr


@pytest.mark.parametrize("port", ["0", "65536", "bad"])
def test_invalid_port_is_rejected_by_database_worker(worker, port):
    assert worker(SUPABASE_POSTGRES_PORT=port).returncode == 2


def test_worker_keeps_the_order_and_original_ledger_file(worker, tmp_path):
    result = worker("--deploy", "--apply")
    assert result.returncode == 0, result.stderr
    plan = (tmp_path / "plan").read_text()
    bundle = (tmp_path / "bundle").read_text()
    name = "v2.9.0_merged_migrations.sql"
    assert plan.index("check v2.5.0_merged") < plan.index("check " + name)
    assert plan.index("check " + name) < plan.index("check v2.10.0_merged_migrations.sql")
    assert f"/migrations/{name}'" in plan
    assert bundle.index("begin_import.sql") < bundle.index("001_local_user_accounts.sql")
    assert bundle.index("restore_legacy_account_emails") < bundle.index("009_system_configuration.sql")
    assert bundle.index("SET LOCAL nexent.account_import = off") < bundle.index("010_account_and_ops_roles.sql")
    assert bundle.index("010_account_and_ops_roles.sql") < bundle.index("import_accounts.sql")
    assert bundle.index("import_accounts.sql") < bundle.index("011_trajectory.sql")
    assert bundle.count("import_accounts.sql") == 1
    assert bundle.count("configuration_key = 'SANDBOX_NETWORK_ALLOWLIST'") == 1
    assert "ck_sys_configuration_value_type CHECK (\n    (configuration_key = 'SANDBOX_NETWORK_ALLOWLIST'" in bundle


@pytest.mark.parametrize("args", [[], ["--apply"]])
def test_manual_worker_never_runs_unrelated_migrations(worker, tmp_path, args):
    assert worker(*args).returncode == 0
    plan = (tmp_path / "plan").read_text()
    assert "account_preview" in plan and "ROLLBACK;" in plan
    assert "001_local_user_accounts.sql" in plan and "010_account_and_ops_roles.sql" in plan
    assert "system_configuration.sql" not in plan and "schema_migrations" not in plan
    assert "ck_sys_configuration_value_type" not in plan and "SANDBOX_NETWORK_ALLOWLIST" not in plan


@pytest.mark.parametrize("markers", ["", "001", "010 001", "001 001 010", "001 010 010"])
def test_missing_duplicate_or_reordered_account_sections_are_rejected_before_sql(worker, tmp_path, markers):
    names = {"001": "001_local_user_accounts.sql", "010": "010_account_and_ops_roles.sql"}
    (tmp_path / "v2.9.0_merged_migrations.sql").write_text(
        "".join(f"-- Source migration: v2.9.0_{names[item]}\n" for item in markers.split()), encoding="utf-8"
    )
    result = worker("--deploy", "--apply", NEXENT_SQL_MIGRATION_DIR=str(tmp_path))
    assert result.returncode != 0 and "section order" in result.stderr
    assert not (tmp_path / "plan").exists()
