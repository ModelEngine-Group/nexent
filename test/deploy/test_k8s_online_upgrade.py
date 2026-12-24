# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Run the public upgrade entry point with an isolated control plane."""

import shutil

import pytest
import yaml
from test_k8s_helm import PROJECT_ROOT, _deploy_command, _run, isolated_k8s_project


@pytest.mark.parametrize(("fault", "current_tag", "image_source"), [
    ("", "v2.8.3", "local-latest"), ("BOOTSTRAP", "v2.8.3", "local-latest"),
    ("OFFICIAL_COPY", "v2.8.3", "local-latest"), ("LOCK_LOSS", "v2.8.3", "local-latest"),
    ("JOB_CREATE", "v2.8.3", "local-latest"), ("JOB_CLEANUP", "v2.8.3", "local-latest"),
    ("VERIFY", "develop", "local-latest"), ("SQL_WRITER", "v2.8.3", "local-latest"),
    ("", "latest", "local-latest"), ("", "latest", "general"), ("BOOTSTRAP", "latest", "local-latest"),
])
def test_upgrade_keeps_active_release_until_job_completes(isolated_k8s_project, fault, current_tag, image_source):
    root, env, log = isolated_k8s_project
    development = current_tag == "latest"
    if development:
        env["MOCK_CONFIG_CONTAINER"] = "nexent-management"
    else:
        # Full recovery has its own release and storage fixtures.
        (root / "deploy/common/rollback.py").write_text(
            "import sys\nassert sys.argv[1] in ('capture', 'complete')\n"
        )
    shutil.copy2(PROJECT_ROOT / "deploy.sh", root)
    env.update(HOME=str(root.parent), MOCK_APP_EXISTS="true", MOCK_INFRA_EXISTS="true", MOCK_CHART_RUNTIME_REPLICAS="1",
               MOCK_CONFIG_TAG=current_tag, TMPDIR=str(root.parent))
    if fault:
        env[f"MOCK_FAIL_{fault}"] = "true"
    # Keep the real wrapper, migration preflight, deployment lock and Job monitor.
    if not fault and shutil.which("helm"):
        env["MOCK_RENDER_HELM"] = shutil.which("helm")
    (root / "deploy/k8s/backup.sh").write_text('echo backup >> "$MOCK_LOG"\n')
    verify = root.parent / "verify"
    verify.write_text('#!/bin/bash\necho "verify $1" >> "$MOCK_LOG"\n[ "${MOCK_FAIL_VERIFY:-}" != true ]\n')
    verify.chmod(0o755)
    archive = root.parent / ("archive" if development and fault else "nexent-backups")
    backup_args = ["--backup-dir", str(archive)] if development and fault else []
    options = _deploy_command(root, "nexent" if fault else "all")[2:]
    options[options.index("--image-source") + 1] = image_source
    result = _run([
        "bash", str(root / "deploy.sh"), "k8s", "--sandbox-network-policy-verified", *backup_args,
        "--verify-script", str(verify), *options,
    ], check=False, env=env)
    commands = log.read_text()
    assert (result.returncode != 0) == bool(fault), result.stdout + result.stderr
    target_tag = "latest" if image_source == "local-latest" else (root / "VERSION").read_text().strip()
    values = yaml.safe_load((root / "deploy/k8s/helm/nexent/generated-values.yaml").read_text())
    assert values["nexent-config"]["images"]["backend"]["tag"] == target_tag
    if development:
        assert "backup" not in commands.splitlines()
        marker, = (root.parent / "nexent-backups").iterdir()
        assert marker.match(".no-backup-k8s-*.json")
        if backup_args:
            assert not archive.exists()
        assert not list(root.parent.glob("nexent-upgrade-k8s-*"))
        assert "[upgrade 2/6] Skipping automatic backup for the :latest" in result.stdout
        for stage in range(1, 5 if fault else 7):
            assert f"[upgrade {stage}/6]" in result.stdout
    elif not fault:
        progress, = archive.glob("upgrade-k8s-*/progress.log")
        stages = progress.read_text().splitlines()
        assert stages[-1] == "result=verified"
        assert [int(line.split()[0]) for line in stages[:-1]] == list(range(1, 7))
        assert commands.index("backup") < commands.index("upgrade --install nexent-infrastructure")
    if not fault:
        for command in commands.splitlines():
            if command.startswith(("helm template nexent ", "helm upgrade nexent ")):
                assert "global.sandboxNetworkPolicyVerified=true" in command
        assert commands.index("upgrade --install nexent-infrastructure") < commands.index("migration psql")
    assert "kubectl scale " not in commands and "businessPaused=true" not in commands
    if fault == "SQL_WRITER":
        assert "nexent-sql-migrate-prior is not terminal" in result.stderr
        assert "backup" not in commands and "migration psql" not in commands
        assert "helm upgrade" not in commands
        assert "kubectl delete configmap/nexent-upgrade-lock" in commands
        return
    if not development:
        assert commands.index("backup") < commands.index("migration psql")
    assert commands.index("migration psql") < commands.index("kubectl create -n nexent -f ")
    assert commands.index("kubectl delete -n nexent -f ") < commands.index("kubectl delete configmap/nexent-upgrade-lock")
    if fault and fault != "VERIFY":
        assert "helm upgrade nexent " not in commands
        assert "verify k8s" not in commands
    else:
        assert commands.count("helm upgrade nexent ") == 1
        assert commands.index(".status.succeeded") < commands.index("helm upgrade nexent ")
        assert commands.index("rollout status deployment/nexent-web") < commands.index("verify k8s")


@pytest.mark.parametrize(("manager", "sidecar", "rollout"), [
    ("unrelated", "sidecar", "2:2:1:1:1:1"),
    ("nexent-config", "nexent-management", "2:2:1:1:1:1"),
    ("nexent-config", "sidecar", "2:1:1:1:1:1"),
    ("nexent-config", "sidecar", "2:2:1:1:0:1"),
], ids=["missing", "ambiguous", "unobserved-generation", "old-replica-still-ready"])
def test_upgrade_rejects_unidentified_management_image(isolated_k8s_project, manager, sidecar, rollout):
    root, env, log = isolated_k8s_project
    shutil.copy2(PROJECT_ROOT / "deploy.sh", root)
    env.update(HOME=str(root.parent), MOCK_APP_EXISTS="true", MOCK_INFRA_EXISTS="true",
               MOCK_CONFIG_CONTAINER=manager, MOCK_CONFIG_SIDECAR=sidecar,
               MOCK_CONFIG_TAG="latest", MOCK_CONFIG_ROLLOUT=rollout)
    result = _run(["bash", str(root / "deploy.sh"), "k8s", *_deploy_command(root)[2:]], check=False, env=env)
    assert result.returncode != 0 and "Cannot identify a single running Management/Config image" in result.stderr
    commands = log.read_text()
    assert commands.index("create configmap nexent-upgrade-lock") < commands.index(".spec.template.spec.containers[")
    assert "kubectl delete configmap/nexent-upgrade-lock" in commands
    assert "migration psql" not in commands and "helm upgrade" not in commands
    assert not (root.parent / "nexent-backups").exists()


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
