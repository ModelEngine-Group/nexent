# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run Docker upgrade orchestration against disposable data and a fake daemon."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("fault", ["", "account", "bootstrap", "verify"])
def test_docker_online_upgrade(tmp_path, fault):
    target = tmp_path / "release"
    shutil.copytree(ROOT / "deploy", target / "deploy", ignore=shutil.ignore_patterns(
        ".env", "monitoring.env", "deploy.options", ".env.generated", "generated-*.yaml"
    ))
    # The recovery adapter has its own daemon and storage fixtures.
    (target / "deploy/common/rollback.py").write_text(
        "import sys\nassert sys.argv[1] in ('capture', 'complete')\n"
    )
    for item in ("VERSION", "deploy.sh"):
        shutil.copy2(ROOT / item, target)
    data = tmp_path / "data"
    workspace = tmp_path / "workspace"
    for folder in (data, workspace):
        folder.mkdir()
        (folder / "retained").write_text("original")
    (data / "skills").mkdir()
    (data / "skills/retained").write_text("original")
    (data / "postgresql/data/global").mkdir(parents=True)
    for name in ("PG_VERSION", "global/pg_control", "backup_label", "backup_manifest"):
        (data / "postgresql/data" / name).write_text("physical")
    (target / "deploy/env/.env").write_text(
        f'ROOT_DIR="{data}"\nNEXENT_USER_DIR="{workspace}"\n'
        'MINIO_ACCESS_KEY=test-access\nMINIO_SECRET_KEY=test-secret\nELASTICSEARCH_API_KEY=test-key\n'
        'ELASTIC_PASSWORD=test-pass\nNEXENT_POSTGRES_PASSWORD=test-pg\n'
    )
    log = tmp_path / "commands"
    fake = tmp_path / "docker"
    fake.write_text(r'''#!/bin/bash
echo "$*" >> "$TRACE"
case "$*" in
  "compose "*" config --quiet")
    if [ -n "$COMPOSE_CLI" ]; then exec "$COMPOSE_CLI" "$@"; fi ;;
  "compose version") echo "Docker Compose version v2.40.0" ;;
  "ps -aq "*com.docker.compose.service=nexent-sql-migrate*) echo legacy-sql-id ;;
  "inspect "*legacy-sql-id) echo exited:0 ;;
  "ps -a --format "*com.docker.compose.service=nexent-config*) echo nexent-config ;;
  "ps -aq "*com.docker.compose.service=nexent-data-process*) echo old-worker ;;
  "ps -a --format "*) echo "nexent-config nexent" ;;
  "inspect --format "*State.Status*) echo "running:healthy" ;;
  "inspect --format "*Mounts*) echo "$ROOT_DIR/postgresql/data" ;;
  "exec nexent-postgresql du "*) echo "16 /var/lib/postgresql/data" ;;
  "exec nexent-postgresql "*pg_basebackup*) tar -cf - -C "$ROOT_DIR/postgresql/data" . ;;
  "inspect --format "*Health*) echo healthy ;;
  "inspect --format "*State.Running*nexent-management) echo; exit 1 ;;
  "inspect --format "*Running*) echo true ;;
  "inspect --format "*nexent-northbound) exit 1 ;;
  "inspect --format "*) echo old-image ;;
  "ps -a "*) echo "nexent-config old-image" ;;
  "container inspect"*) exit 1 ;;
  "compose "*"ps nexent-elasticsearch"*) echo healthy ;;
  *"_security/_authenticate"*) echo 200 ;;
  *"migration psql"*)
    cat >/dev/null
    [ "$FAIL" != account ] || exit 3
    echo '{"legacy":false}' ;;
  *"system.initialize && "*) [ "$FAIL" != bootstrap ] ;;
esac
''')
    fake.chmod(0o755)
    verify = tmp_path / "verify"
    verify.write_text('#!/bin/bash\necho "verify $1" >> "$TRACE"\n[ "$FAIL" != verify ]\n')
    verify.chmod(0o755)
    archive = tmp_path / ("backup" if fault else "nexent-backups")
    backup_args = ["--backup-dir", str(archive)] if fault else []
    env = dict(os.environ, HOME=str(tmp_path), FAIL=fault, TRACE=str(log), PATH=f"{tmp_path}:{os.environ['PATH']}")
    # Validate the real Compose files when the plugin is available. The socket
    # points at a nonexistent path even for this client-only command.
    env.update(DOCKER_HOST=f"unix://{tmp_path}/unused.sock", COMPOSE_CLI="")
    docker = shutil.which("docker")
    if docker and subprocess.run([docker, "compose", "version"], env=env, capture_output=True).returncode == 0:
        env["COMPOSE_CLI"] = docker
    result = subprocess.run(
        ["bash", "deploy.sh", "docker", *backup_args,
         "--verify-script", str(verify), "--components", "infrastructure,application",
         "--image-source", "local-latest", "--sandbox-mode", "disabled"],
        cwd=target, env=env, stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout=45,
    )
    trace = log.read_text()
    assert (result.returncode != 0) == bool(fault), result.stdout + result.stderr
    assert "inspect --format {{.State.Running}} nexent-management" not in trace
    assert trace.count("inspect --format {{.State.Running}} nexent-config") >= 2
    assert trace.index("rm legacy-sql-id") < trace.index("migration psql")
    assert trace.count("run --rm --no-deps") == (0 if fault == "account" else 1)
    assert trace.count("NEXENT_SQL_STARTUP_MODE=migrate") == (0 if fault == "account" else 1)
    assert trace.count("NEXENT_SQL_SKIP_IF_CURRENT=true") == (0 if fault == "account" else 1)
    assert "run-sql-migrations.sh --migrate" not in trace
    backup, = archive.glob("upgrade-*/docker-*")
    assert (backup / "data/skills/retained").read_text() == "original"
    assert (backup / "data/postgresql/data/backup_label").read_text() == "physical"
    paths = (backup.parent / "config/backup-paths.tsv").read_text().splitlines()
    assert paths == [f"data/postgresql/data\t{data}/postgresql/data", f"data/skills\t{data}/skills"]
    assert not (backup / "workspace").exists() and not (backup / "data/retained").exists()
    assert (workspace / "retained").read_text() == "original"
    assert sorted(workspace.iterdir()) == [workspace / "retained"]
    assert (data / "official-agents").is_dir()
    assert not (tmp_path / "nexent").exists()
    if fault != "account":
        assert list((data / "official-skills-zip").glob("*.zip"))
    assert "stop nexent-config" not in trace and " down " not in trace
    assert "migration psql" in trace and "nexent-upgrade-lock" not in trace
    assert not (data / ".nexent-upgrade.lock.d").exists()
    progress, = archive.glob("upgrade-*/progress.log")
    stages = progress.read_text().splitlines()
    assert stages[-1] == ("result=failed" if fault else "result=verified")
    last_stage = 4 if fault in {"account", "bootstrap"} else 6
    assert [int(line.split()[0]) for line in stages[:-1]] == list(range(1, last_stage + 1))
    if fault == "account":
        assert "system.initialize &&" not in trace
    else:
        assert trace.index("migration psql") < trace.index("system.initialize &&")
    if fault in {"bootstrap", "account"}:
        assert "up -d nexent-management" not in trace
        assert "container inspect nexent-runtime-sandbox" not in trace
        assert "stop -t 30 old-worker" not in trace and "stop -t 30 nexent-config" not in trace
        assert "verify docker" not in trace
    else:
        start = trace.index("up -d nexent-management")
        for name in ("old-worker", "nexent-config"):
            assert trace.index("system.release") < trace.index(f"stop -t 30 {name}") < trace.index(f"rm {name}") < start
        assert start < trace.index("verify docker")
