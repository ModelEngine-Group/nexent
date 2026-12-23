# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run the public upgrade entry point with an isolated control plane."""

import shutil

import pytest
from test_k8s_helm import PROJECT_ROOT, _deploy_command, _run, isolated_k8s_project


@pytest.mark.parametrize("fault", [
    "", "BOOTSTRAP", "OFFICIAL_COPY", "LOCK_LOSS", "JOB_CREATE", "JOB_CLEANUP", "VERIFY", "SQL_WRITER",
])
def test_upgrade_keeps_active_release_until_job_completes(isolated_k8s_project, fault):
    root, env, log = isolated_k8s_project
    # The recovery adapter has its own daemon and storage fixtures.
    (root / "deploy/common/rollback.py").write_text(
        "import sys\nassert sys.argv[1] in ('capture', 'complete')\n"
    )
    shutil.copy2(PROJECT_ROOT / "deploy.sh", root)
    env.update(HOME=str(root.parent), MOCK_APP_EXISTS="true", MOCK_INFRA_EXISTS="true", MOCK_CHART_RUNTIME_REPLICAS="1")
    if fault:
        env[f"MOCK_FAIL_{fault}"] = "true"
    # Keep the real wrapper, migration preflight, deployment lock and Job monitor.
    if not fault and shutil.which("helm"):
        env["MOCK_RENDER_HELM"] = shutil.which("helm")
    (root / "deploy/k8s/backup.sh").write_text('echo backup >> "$MOCK_LOG"\n')
    verify = root.parent / "verify"
    verify.write_text('#!/bin/bash\necho "verify $1" >> "$MOCK_LOG"\n[ "${MOCK_FAIL_VERIFY:-}" != true ]\n')
    verify.chmod(0o755)
    result = _run([
        "bash", str(root / "deploy.sh"), "k8s", "--sandbox-network-policy-verified",
        "--verify-script", str(verify), *_deploy_command(root, "nexent" if fault else "all")[2:],
    ], check=False, env=env)
    commands = log.read_text()
    assert (result.returncode != 0) == bool(fault), result.stdout + result.stderr
    if not fault:
        progress, = (root.parent / "nexent-backups").glob("upgrade-k8s-*/progress.log")
        stages = progress.read_text().splitlines()
        assert stages[-1] == "result=verified"
        for command in commands.splitlines():
            if command.startswith(("helm template nexent ", "helm upgrade nexent ")):
                assert "global.sandboxNetworkPolicyVerified=true" in command
        assert [int(line.split()[0]) for line in stages[:-1]] == list(range(1, 7))
        assert commands.index("backup") < commands.index("upgrade --install nexent-infrastructure") < commands.index("migration psql")
    assert "kubectl scale " not in commands and "businessPaused=true" not in commands
    if fault == "SQL_WRITER":
        assert "nexent-sql-migrate-prior is not terminal" in result.stderr
        assert "backup" not in commands and "migration psql" not in commands
        assert "helm upgrade" not in commands
        assert "kubectl delete configmap/nexent-upgrade-lock" in commands
        return
    assert commands.index("backup") < commands.index("migration psql") < commands.index("kubectl create -n nexent -f ")
    assert commands.index("kubectl delete -n nexent -f ") < commands.index("kubectl delete configmap/nexent-upgrade-lock")
    if fault and fault != "VERIFY":
        assert "helm upgrade nexent " not in commands
        assert "verify k8s" not in commands
    else:
        assert commands.count("helm upgrade nexent ") == 1
        assert commands.index(".status.succeeded") < commands.index("helm upgrade nexent ")
        assert commands.index("rollout status deployment/nexent-web") < commands.index("verify k8s")


@pytest.mark.parametrize("offline", [False, True], ids=["source", "offline"])
def test_reuse_backup_failure_releases_lock_and_preserves_the_source(isolated_k8s_project, offline):
    root, env, log = isolated_k8s_project
    # The recovery adapter has its own daemon and storage fixtures.
    (root / "deploy/common/rollback.py").write_text(
        "import sys\nassert sys.argv[1] in ('capture', 'complete')\n"
    )
    env.update(MOCK_APP_EXISTS="true", MOCK_INFRA_EXISTS="true")
    entry = root / "deploy.sh"
    script = (PROJECT_ROOT / "deploy.sh").read_text()
    if offline:
        script = script.replace('DEPLOY_WRAPPER_DEFAULT_CONFIG_MODE=""', 'DEPLOY_WRAPPER_DEFAULT_CONFIG_MODE="defaults"')
    entry.write_text(script)
    old = root.parent / "previous release"
    (old / "deploy/env").mkdir(parents=True)
    original = (root / "deploy/env/.env").read_text()
    (root / "deploy/env/.env").rename(old / "deploy/env/.env")
    (root / "load-images.sh").write_text('echo "load $1" >> "$MOCK_LOG"\n')
    (root / "deploy/k8s/backup.sh").write_text('echo backup >> "$MOCK_LOG"\nexit 1\n')
    archive = root.parent / "archive"
    image_args = ["--load-images"] if offline else []
    result = _run([
        "bash", str(entry), *image_args, "--reuse-from", str(old), "k8s",
        "--backup-dir", str(archive), *_deploy_command(root)[2:],
    ], check=False, env=env)
    assert result.returncode != 0
    assert log.exists(), result.stdout + result.stderr
    commands = log.read_text()
    if offline:
        assert commands.index("load k8s") < commands.index("backup")
    else:
        assert "load k8s" not in commands
    assert commands.index("backup") < commands.index("kubectl delete configmap/nexent-upgrade-lock")
    assert "helm upgrade" not in commands and "migration psql" not in commands
    assert (old / "deploy/env/.env").read_text() == original
    snapshot, = archive.glob("upgrade-k8s-*/config/.env")
    assert snapshot.read_text() == original
