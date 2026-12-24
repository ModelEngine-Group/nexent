# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Production Shell preflight, ordered migration and storage cleanup boundaries."""

import json
from pathlib import Path

import pytest
import yaml

from test.backend.services.migration_shell_fixture import run_migration


@pytest.mark.parametrize("mode", ["docker", "kubernetes"])
def test_single_invocation_starts_stopped_source_and_runs_worker(tmp_path, mode):
    values = tmp_path / "values.yaml"
    values.write_text("nexent-common:\n  sqlFiles:\n    init: SELECT 1;\n", encoding="utf-8")
    result = run_migration(tmp_path, ["--deploy", "--apply", "--deployment", mode], {
        "FAKE_RUNNING": "false", "FAKE_REPLICAS": "0", "NEXENT_ACCOUNT_SQL_VALUES": str(values),
    })
    assert result.code == 0, result.stderr
    assert json.loads(result.stdout)["committed"]
    assert result.stderr.count("[account-migration][preflight] Inspecting target") == 1
    assert result.stderr.count("[account-migration][source] Original source selected") == 1
    assert result.stderr.count("[account-migration][worker] Starting isolated") == 1
    starts = [c for c in result.commands if "scale" in c or ("start" in c and "-a" not in c)]
    assert len(starts) == 1
    assert result.connections["secret_match"] == "source-secret-matched"


@pytest.mark.parametrize("mode", ["docker", "kubernetes"])
@pytest.mark.parametrize("state", [
    {"legacy": False, "account_table": False, "complete": False},
    {"legacy": True, "account_table": True, "complete": True},
    {"legacy": True, "account_table": True, "complete": False},
])
def test_non_legacy_target_never_resolves_source_or_runs_worker(tmp_path, mode, state):
    result = run_migration(tmp_path, ["--deploy", "--apply", "--deployment", mode],
                           {"FAKE_STATE": json.dumps(state), "SUPABASE_POSTGRES_PASSWORD": None})
    assert result.code == 0 and json.loads(result.stdout)["skipped"]
    assert not result.connections and not result.job
    assert not any("supabase-db" in str(c) for c in result.commands)


def test_docker_worker_uses_the_deployment_sql_read_only(tmp_path):
    result = run_migration(tmp_path, ["--deploy", "--apply"])
    assert result.code == 0, result.stderr
    create = next(c for c in result.commands if c[1] == "create")
    mount = create[create.index("--mount") + 1]
    assert mount.endswith("/deploy/sql,dst=/opt/nexent/sql,readonly")
    assert "--apply" in create and "--deploy" in create


@pytest.mark.parametrize("status", ["0", "1"])
def test_kubernetes_worker_uses_private_bootstrap_sql_and_cleans_resources(tmp_path, status):
    values = tmp_path / "values.yaml"
    values.write_text(yaml.safe_dump({"nexent-common": {"sqlFiles": {
        "init": "SELECT 1;\n", "migrations": {"v2.9.0_merged_migrations.sql": "SELECT 2;\n"}
    }}}), encoding="utf-8")
    result = run_migration(tmp_path, ["--deployment", "kubernetes", "--deploy", "--apply"], {
        "NEXENT_ACCOUNT_SQL_VALUES": str(values), "FAKE_WORKER_STATUS": status,
    })
    assert result.code == int(status), result.stderr
    job = yaml.safe_load(result.job)
    spec = job["spec"]["template"]["spec"]
    container, = spec["containers"]
    assert "--deploy" in container["command"] and "python" not in container["command"]
    assert container["volumeMounts"] == [{"name": "sql", "mountPath": "/opt/nexent/sql", "readOnly": True}]
    sql = spec["volumes"][0]["configMap"]
    config = yaml.safe_load((tmp_path / "job.yaml.sql").read_text())
    assert config["metadata"]["name"] == sql["name"] == "nexent-sql-files-" + job["metadata"]["name"]
    assert config["data"]["migrations-v2.9.0_merged_migrations.sql"].strip() == "SELECT 2;"
    files = {item["path"] for item in sql["items"]}
    expected = {f"migrations/{p.name}" for p in (Path(__file__).parents[3] / "deploy/sql/migrations").glob("*.sql")}
    assert files == expected | {"init.sql"}
    assert any("delete" in c and "configmap" in c and sql["name"] in c for c in result.commands)
    assert any("deployment,service" in c for c in result.commands) == (status == "0")


def test_kubernetes_missing_manifest_cannot_start_or_reclaim_source(tmp_path):
    result = run_migration(tmp_path, ["--deployment", "kubernetes", "--deploy", "--apply"])
    assert result.code != 0 and "SQL values are missing" in result.stderr
    assert not result.job
    assert not any("delete" in c for c in result.commands)


@pytest.mark.parametrize("mode", ["docker", "kubernetes"])
def test_progress_messages_cannot_authorize_source_cleanup(tmp_path, mode):
    result = run_migration(tmp_path, ["--apply", "--deployment", mode], {
        "FAKE_RESULT": '[warning] {"committed":true}\n{"dry_run":false,"committed":false}',
    })
    assert result.code != 0
    assert not any("stop" in c or "deployment,service" in c for c in result.commands)
