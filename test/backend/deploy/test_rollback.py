# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Recovery point lifecycle with disposable storage and a simulated daemon."""

import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
ENTRY = ROOT / "deploy/common/rollback.py"


@pytest.fixture()
def recovery(tmp_path):
    old = tmp_path / "old release"
    data = tmp_path / "data"
    point = tmp_path / "nexent-backups/upgrade-docker-20261221-000000-AaBbCc"
    backup = point / "docker-20261221-000000/data"
    config = point / "config"
    for folder in (config, old / "deploy/env", old / "deploy/docker/compose",
                   old / "deploy/docker/assets/official-skills-zip", data / "official-skills-zip",
                   data / "volumes/db/data", data / "trajectory", data / "minio"):
        folder.mkdir(parents=True)
    for name in ("postgresql/data", "skills", "nginx", "project-config"):
        for folder, value in ((backup, "old"), (data, "new")):
            (folder / name).mkdir(parents=True)
            (folder / name / ".test").write_text(value)
    (data / "volumes/db/data/PG_VERSION").write_text("15")
    (data / "trajectory/new").touch()
    (data / "minio/new").touch()
    (data / "skills/new").touch()
    (old / "deploy/docker/assets/official-skills-zip/test.zip").write_bytes(b"archive")
    (old / "deploy.sh").touch()
    (old / "deploy/docker/compose/docker-compose.yml").touch()
    (old / "deploy/docker/compose/docker-compose-supabase.yml").touch()
    (old / "VERSION").write_text("v2.6.0")
    (old / "deploy/env/.env").write_text("current")
    (config / "VERSION").write_text("v2.6.0")
    (config / ".env").write_text("previous")
    (config / ".env.generated").write_text("image")
    (config / "backup-paths.tsv").write_text("".join(
        f"data/{key}\t{data}/{key}\n" for key in ("postgresql/data", "skills", "nginx", "project-config")))
    pg = backup / "postgresql/data"
    (pg / "global").mkdir()
    (pg / "global/pg_control").write_bytes((123).to_bytes(8, sys.byteorder))
    for file in ("PG_VERSION", "backup_label", "backup_manifest"):
        (pg / file).write_text("15")
    fake = tmp_path / "docker"
    fake.write_text(r'''#!/usr/bin/env python3
import json, os, pathlib, shutil, sys, tarfile
home = pathlib.Path(os.environ["HOME"])
args = sys.argv[1:]
data = home / "data"
state = home / "state"
active = state.read_text().split()
with (home / "calls").open("a") as log:
    print(*args, file=log)
pg = "nexent-postgresql"
config = "nexent-config"
services = [pg, config, "db", "nexent-minio", "nexent-gateway"]
def image(name):
    return name + (os.environ.get("CONFIG_TAG", ":v2.6.0") if name == config else ":15")
def mounts(name):
    paths = {
        pg: {"/var/lib/postgresql/data": data / "postgresql/data"},
        config: {"/mnt/nexent-data/skills": data / "skills",
                 "/mnt/nexent/official-skills-zip": data / "official-skills-zip"},
        "db": {"/var/lib/postgresql/data": data / "volumes/db/data", "/etc/postgresql-custom": "db-config"},
        "nexent-minio": {"/data": data / "minio"}}
    return [{"Destination": k, "Source": str(v)} for k, v in paths.get(name, {}).items()]
if args[0] == "info":
    print(os.environ.get("DAEMON", "daemon"))
elif args[0] == "ps":
    print(*[n for n in (services if "-a" in args else active) if not (home / ("removed-" + n)).exists()])
elif args[:2] == ["inspect", "--format"]:
    print("pg-image")
elif args[0] == "inspect":
    print(json.dumps([{"Id": n, "Image": n + "-id", "State": {"Running": n in active}, "Mounts": mounts(n),
        "Config": {"Image": image(n), "Labels": {"com.docker.compose.project": "nexent",
        "com.docker.compose.service": n, "com.docker.compose.project.config_files": "/old/docker-compose.yml"}}}
        for n in args[1:]]))
elif args[0] == "rm":
    (home / ("removed-" + args[-1])).touch()
elif args[0] == "exec":
    if "curl" in args:
        assert args[-1] == "http://127.0.0.1:5010/health/ready"
        assert args[args.index("-w") + 1] == "%{http_code}"
        print(200)
    else:
        print(123)
elif args[0] == "volume":
    assert args[1] == "inspect" and args[-1] == "db-config"
    print("2026-12-01")
elif args[0] == "image":
    print("wrong" if (home / "retag").exists() else args[-1].split("/")[-1].split(":")[0] + "-id")
elif args[0] == "compose" and "config" in args:
    def compose_image(name):
        if name == "nexent-minio" and (home / "minio-alias").exists():
            return (home / "minio-alias").read_text()
        return image(name)
    print(json.dumps({"volumes": {"db-config": {"name": "db-config"}},
                      "services": {n: {"image": compose_image(n), "volumes":
        [{"source": m["Source"], "target": m["Destination"]} for m in mounts(n)]} for n in services}}))
elif args[0] == "compose" and "up" in args:
    assert args[args.index("--pull") + 1] == "never"
    state.write_text(" ".join(active + args[args.index("--force-recreate") + 1:]))
elif args[0] == "stop":
    owner = json.loads((data / ".nexent-upgrade.lock.d/owner.json").read_text())
    assert owner["operation"] == "rollback"
    state.write_text(" ".join(n for n in active if n not in args))
elif args[0] == "run":
    if "pg_controldata" in str(args):
        print(os.environ.get("CLUSTER", "123"))
    elif "tar -C" in str(args):
        target = pathlib.Path(args[args.index("--mount") + 1].split("src=")[1].split(",")[0])
        assert target.relative_to(data).as_posix() in ["postgresql/data", "skills", "nginx", "project-config",
                                                       "official-skills-zip"]
        assert active == ["nexent-minio"]
        shutil.rmtree(target)
        target.mkdir()
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
            archive.extractall(target, filter="data")
    elif "pg_verifybackup" in str(args) and (home / "corrupt").exists():
        sys.exit(1)
else:
    sys.exit(42)
''')
    fake.chmod(0o755)
    state = tmp_path / "state"
    state.write_text("nexent-postgresql nexent-config db nexent-minio")
    env = dict(os.environ, HOME=str(tmp_path), PATH=f"{tmp_path}:{os.environ['PATH']}",
               DOCKER_HOST="unix:///nonexistent-rollback-test.sock")

    def call(*args, check=True):
        return subprocess.run(args, env=env, capture_output=True, text=True, check=check, timeout=30)

    call(sys.executable, "-B", ENTRY, "capture", "docker", point, old, data)
    call(sys.executable, "-B", ENTRY, "complete", "docker", point)
    state.write_text("nexent-postgresql nexent-config nexent-gateway nexent-minio")
    (tmp_path / "calls").write_text("")

    def restore(*options):
        return call("bash", ROOT / "deploy.sh", "--rollback", "docker", *options, check=False)

    return restore, point, old, data, backup, env


@pytest.mark.parametrize("mapping", ["same", "different", "missing"])
def test_docker_desktop_skills_mount_requires_same_directory(tmp_path, monkeypatch, mapping):
    monkeypatch.syspath_prepend(str(ROOT / "deploy/common"))
    monkeypatch.syspath_prepend(str(ROOT / "deploy/docker"))
    docker = importlib.import_module("rollback_docker")
    skills = tmp_path / "skills"
    skills.mkdir()
    desktop = tmp_path / "desktop"
    desktop.mkdir()
    if mapping == "same":
        (desktop / "Ubuntu").symlink_to(tmp_path, target_is_directory=True)
    elif mapping == "different":
        (desktop / "Ubuntu/skills").mkdir(parents=True)
    monkeypatch.setattr(docker, "WSL_BIND_ROOT", desktop)
    alias = "/run/desktop/mnt/host/wsl/docker-desktop-bind-mounts/Ubuntu/skills"
    items = {
        docker.DATABASE: {"Mounts": [{"Destination": docker.PG, "Source": str(tmp_path / "postgresql/data")}]},
        docker.CONFIG: {"Mounts": [{"Destination": docker.SKILLS, "Source": str(skills)}]},
        "nexent-runtime": {"Mounts": [{"Destination": docker.SKILLS, "Source": alias}]},
    }
    if mapping == "same":
        docker.storage(tmp_path, items)
    else:
        with pytest.raises(RuntimeError, match="nexent-runtime.*skills"):
            docker.storage(tmp_path, items)


@pytest.mark.parametrize("alias", ["mirror/nexent-minio:15", "mirror/unrelated:15"])
def test_retained_minio_alias_must_resolve_to_original_image(recovery, tmp_path, alias):
    restore, *_ = recovery
    (tmp_path / "minio-alias").write_text(alias)
    result = restore()
    if "unrelated" in alias:
        assert result.returncode != 0
        assert "stop -t" not in (tmp_path / "calls").read_text()
    else:
        assert result.returncode == 0, result.stdout + result.stderr


def test_rollback_default_latest_preserves_unselected_data(recovery, tmp_path):
    restore, point, old, data, backup, env = recovery
    result = restore()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "v2.6.0" in result.stdout and "[rollback 7/7]" in result.stdout
    assert (old / "deploy/env/.env").read_text() == "previous"
    assert (old / "deploy/docker/.env.generated").read_text() == "image"
    for name in ("postgresql/data", "skills", "nginx", "project-config"):
        assert (data / name / ".test").read_text() == (backup / name / ".test").read_text() == "old"
    assert not (data / "skills/new").exists()
    assert (data / "minio/new").exists() and (data / "trajectory/new").exists()
    assert (data / "official-skills-zip/test.zip").read_bytes() == b"archive"
    assert (data / "volumes/db/data/PG_VERSION").read_text() == "15"
    assert (tmp_path / "removed-nexent-gateway").exists()
    assert set((tmp_path / "state").read_text().split()) == {"nexent-minio", "db", "nexent-postgresql", "nexent-config"}
    calls = (tmp_path / "calls").read_text()
    assert "stop -t 60 nexent-config nexent-gateway" in calls
    assert "down " not in calls and "volume rm" not in calls
    assert calls.index("pg_verifybackup") < calls.index("stop -t") < calls.index("tar -C")
    assert "--pull never" in calls and "nexent-upgrade-lock" not in calls
    (data / "skills/new").touch()
    assert restore().returncode != 0
    assert (data / "skills/new").exists()


def test_historical_latest_image_blocks_rollback_even_with_release_version(recovery, tmp_path):
    restore, point, old, data, *_ = recovery
    manifest = point / "config/rollback.json"
    meta = json.loads(manifest.read_text())
    assert meta["version"] == "v2.6.0"
    meta["image"] = "registry:5000/config:latest@sha256:" + "a" * 64
    manifest.write_text(json.dumps(meta))
    (point / "rollback.sha256").write_text(json.dumps(hashlib.sha256(manifest.read_bytes()).hexdigest()))
    for args in ([], ["--backup-dir", point], ["--backup-dir", point, "--reuse-from", old]):
        result = restore(*args)
        assert result.returncode != 0 and "latest" in result.stderr
    assert "stop -t" not in (tmp_path / "calls").read_text()
    assert not (point / "rollback-state.json").exists()
    assert (data / "skills/new").exists() and (old / "deploy/env/.env").read_text() == "current"


def test_skipped_upgrade_blocks_default_but_allows_explicit_release(recovery, tmp_path, monkeypatch):
    restore, point, _, data, *_ = recovery
    monkeypatch.syspath_prepend(str(ENTRY.parent))
    monkeypatch.setenv("HOME", str(tmp_path))
    rollback = importlib.import_module("rollback")
    stamp = rollback.time.strptime("20261222", "%Y%m%d")
    monkeypatch.setattr(rollback.time, "gmtime", lambda: stamp)
    rollback.record_skipped_upgrade("docker", "daemon")
    result = restore()
    assert result.returncode != 0 and "latest" in result.stderr
    assert "stop -t" not in (tmp_path / "calls").read_text()
    assert (data / "skills/new").exists()
    assert restore("--backup-dir", point).returncode == 0


@pytest.mark.parametrize("failure", ["changed-image", "wrong-root"])
def test_skip_verifies_running_docker_image_and_storage_before_marking(recovery, tmp_path, failure):
    _, point, old, data, _, env = recovery
    env["CONFIG_TAG"] = ":latest" if failure == "wrong-root" else ":v2.6.0"
    result = subprocess.run(
        [sys.executable, "-B", ENTRY, "skip", "docker", old if failure == "wrong-root" else data],
        env=env, capture_output=True, text=True, timeout=10,
    )
    expected = "PostgreSQL mount mismatch" if failure == "wrong-root" else "image changed"
    assert result.returncode != 0 and expected in result.stderr
    assert list(point.parent.iterdir()) == [point]
    assert "stop -t" not in (tmp_path / "calls").read_text()


def test_rollback_blocks_on_busy_upgrade_lock_then_retries(recovery, tmp_path):
    restore, point, old, data, *_ = recovery
    command = [sys.executable, "-B", ENTRY.with_name("upgrade_lock.py")]
    token = subprocess.check_output([*command, "acquire", data, str(os.getpid())], text=True).strip()
    owner = data / ".nexent-upgrade.lock.d/owner.json"
    try:
        result = restore("--backup-dir", point)
        assert result.returncode != 0 and "upgrade or rollback" in result.stderr
        assert json.loads(owner.read_text())["token"] == token
        assert not (point / "rollback.log").exists()
        assert "stop -t" not in (tmp_path / "calls").read_text()
        assert (data / "skills/new").exists() and (old / "deploy/env/.env").read_text() == "current"
    finally:
        subprocess.run([*command, "release", data, token], check=True)
    result = restore("--backup-dir", point)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not owner.parent.exists()


@pytest.mark.parametrize("fault", ["corrupt", "retag", "wrong-daemon", "wrong-db", "old", "version",
                                   "tampered", "paths", "symlink", "bad-option", "incomplete", "missing-supabase"])
def test_preflight_fails_without_stopping_or_overwriting(recovery, tmp_path, fault):
    restore, point, old, data, backup, env = recovery
    options = ["--backup-dir", point]
    if fault in ("corrupt", "retag"):
        (tmp_path / fault).touch()
    elif fault == "wrong-daemon":
        env["DAEMON"] = "other"
    elif fault == "wrong-db":
        env["CLUSTER"] = "999"
    elif fault == "old":
        (point / "config/rollback.json").unlink()
    elif fault == "version":
        (old / "VERSION").write_text("v3")
    elif fault == "tampered":
        (backup / "skills/.test").write_text("changed")
    elif fault == "paths":
        (point / "config/backup-paths.tsv").write_text("data/skills\t/\n")
    elif fault == "symlink":
        (backup / "skills/link").symlink_to(data / "minio")
    elif fault == "bad-option":
        options.append("--load-images")
    elif fault == "missing-supabase":
        (data / "volumes/db/data/PG_VERSION").unlink()
    else:
        meta = point / "config/rollback.json"
        meta.write_text(json.dumps(dict(json.loads(meta.read_text()), status="incomplete")))
    assert restore(*options).returncode != 0
    assert not (data / ".nexent-upgrade.lock.d").exists()
    calls = (tmp_path / "calls").read_text()
    assert "stop -t" not in calls and "tar -C" not in calls
    assert (data / "skills/new").exists() and (old / "deploy/env/.env").read_text() == "current"


def test_failed_acceptance_stops_writers_and_retries_same_point(recovery, tmp_path):
    restore, point, old, data, backup, env = recovery
    verify = tmp_path / "verify"
    verify.write_text('#!/bin/sh\necho "$1" > "$HOME/verified"\n[ -f "$HOME/accept" ]\n')
    verify.chmod(0o755)
    relocated = tmp_path / "prepared"
    old.rename(relocated)
    args = ["--backup-dir", point, "--reuse-from", relocated, "--verify-script", verify]
    assert restore(*args).returncode != 0
    assert not (data / ".nexent-upgrade.lock.d").exists()
    assert (tmp_path / "verified").read_text().strip() == "docker"
    assert (tmp_path / "state").read_text() == "nexent-minio"
    assert json.loads((point / "rollback-state.json").read_text()) == "failed"
    (tmp_path / "accept").touch()
    result = restore(*args)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (point / "rollback.log").read_text().count("[rollback 1/7]") == 2


@pytest.fixture()
def k8s(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "deploy/common"))
    monkeypatch.syspath_prepend(str(ROOT / "deploy/k8s"))
    return importlib.import_module("rollback_k8s")


def test_k8s_restores_pvc_contents_and_releases_helpers_on_failure(k8s, tmp_path, monkeypatch):
    mounts = {k8s.PG: "external-pg", k8s.SKILLS: "custom-skills", k8s.PROJECT: "branding",
              k8s.WORKSPACE: "external-workspace"}
    meta = {"bindings": {"external-pg": ["uid", "pv", "id", True]}, "claims": mounts,
            "nodes": {"external-pg": "db-node"}}
    plan = {"meta": meta, "image": "postgres:15-alpine", "pullSecrets": []}
    sources = {path: tmp_path / claim for path, claim in mounts.items() if path != k8s.WORKSPACE}
    assert k8s.targets(meta) == {v: k for k, v in mounts.items() if k != k8s.WORKSPACE}
    calls = []
    specs = []
    copies = []

    def kube(*args, **kwargs):
        calls.append(args)
        if args[0] == "create":
            specs.append(json.loads(kwargs["data"])["spec"])
            return "pod/nexent-restore-test"

    monkeypatch.setattr(k8s, "bindings", lambda names: names)
    monkeypatch.setattr(k8s, "pods", lambda: [])
    monkeypatch.setattr(k8s, "kube", kube)
    monkeypatch.setattr(k8s, "run", lambda *args: calls.append(args))
    monkeypatch.setattr(k8s, "stream", lambda *args: copies.append(args))
    k8s.restore_data(plan, sources, tmp_path / "official")
    assert [spec["volumes"][0]["persistentVolumeClaim"]["claimName"] for spec in specs] == list(mounts.values())
    assert specs[0]["nodeName"] == "db-node" and "nodeName" not in specs[1]
    assert sum(call[0] == "delete" for call in calls) == 4
    assert "pg_verifybackup" in copies[0][-3]
    assert copies[-1][-1] == "/restore/official-skills-zip"
    monkeypatch.setattr(k8s, "stream", lambda *args: pytest.fail("stream failed"))
    with pytest.raises(pytest.fail.Exception, match="stream failed"):
        k8s.restore_data(plan, sources, tmp_path / "official")
    assert calls[-1][:2] == ("delete", "pod/nexent-restore-test")
    monkeypatch.setattr(k8s, "bindings", lambda names: {})
    with pytest.raises(RuntimeError, match="Storage changed"):
        k8s.restore_data(plan, sources, tmp_path / "official")


def test_k8s_preflight_rejects_rebound_claim_and_foreign_mount(k8s, tmp_path, monkeypatch):
    monkeypatch.setattr(k8s, "deployments", lambda: {})
    monkeypatch.setattr(k8s, "bindings", lambda names: {"pg": ["new"]})
    meta = {"bindings": {"pg": ["previous"]}, "claims": {k8s.PG: "pg"}}
    with pytest.raises(RuntimeError, match="PVC or PV"):
        k8s.prepare(meta, tmp_path, tmp_path, {}, tmp_path, False)
    monkeypatch.setattr(k8s, "bindings", lambda names: names)
    monkeypatch.setattr(k8s, "pods", lambda: [{"spec": {"volumes": [{"persistentVolumeClaim": {"claimName": "pg"}}]}}])
    with pytest.raises(RuntimeError, match="Another Pod"):
        k8s.restore_data({"meta": meta}, {}, tmp_path)


def test_k8s_stop_waits_for_termination_then_restores_in_order(k8s, monkeypatch):
    items = {}
    services = {}
    calls = []
    for name, release in ((k8s.CONFIG, k8s.APP), ("nexent-runtime", k8s.APP), (k8s.DATABASE, k8s.INFRA)):
        items[name] = {"metadata": {"annotations": {"meta.helm.sh/release-namespace": "nexent",
                                                    "meta.helm.sh/release-name": release}},
                       "spec": {"replicas": 1}}
        services[name] = {"release": release, "replicas": 3 if name == "nexent-runtime" else 1}

    def kube(*args):
        calls.append(args)
        if args[0] == "scale":
            for item in args[1:-1]:
                items[item.split("/")[1]]["spec"]["replicas"] = int(args[-1].split("=")[1])

    pending = [[{"metadata": {"labels": {"app": "nexent-runtime"}}}], [], []]
    monkeypatch.setattr(k8s, "deployments", lambda: items)
    monkeypatch.setattr(k8s, "pods", lambda: pending.pop(0))
    monkeypatch.setattr(k8s, "kube", kube)
    monkeypatch.setattr(k8s.time, "sleep", lambda seconds: calls.append(("waiting",)))
    monkeypatch.setattr(k8s, "run", lambda *args: calls.append(args))
    monkeypatch.setattr(k8s, "database_id", lambda: "123")
    k8s.stop()
    assert calls[1] == ("waiting",) and calls[2] == ("scale", "deployment/nexent-postgresql", "--replicas=0")
    k8s.start({"meta": {"cluster": "123", "services": services},
               "commands": {k8s.INFRA: ["helm", "infra"], k8s.APP: ["helm", "app"]}})
    assert calls.index(("helm", "infra")) < calls.index(("helm", "app"))
    assert ("scale", "deployment/nexent-runtime", "--replicas=3") in calls


@pytest.mark.skipif(not shutil.which("helm"), reason="Helm CLI required")
def test_helm_rollback_preserves_new_only_storage_and_omits_migrations(k8s, tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    values = tmp_path / "nexent.json"
    values.write_text(json.dumps({
        "global": {"sandboxNetworkPolicyVerified": True},
        "nexent-common": {"secrets": {"jwtSecret": "test-only"}},
    }))
    original = k8s.run
    rendered = original("helm", "template", "nexent", ROOT / "deploy/k8s/helm/nexent", "-n", "nexent",
                        "--no-hooks", "--is-upgrade", "-f", values)
    resources = k8s.objects(work, rendered)
    assert any(obj["kind"] == "Job" for obj in resources)
    services = {obj["metadata"]["name"]: {"release": "nexent", "images": k8s.images(obj)}
                for obj in resources if obj["kind"] == "Deployment"}
    meta = {"revisions": {"nexent": 2}, "services": services}

    def fake(*args):
        if args[:2] == ("helm", "template"):
            return original(*args)
        if args[:3] == ("helm", "get", "manifest"):
            return "---\napiVersion: v1\nkind: PersistentVolumeClaim\nmetadata:\n  name: retained-claim\n"
        assert args[:2] == ("helm", "upgrade") and args[-1] == "--dry-run=server"

    monkeypatch.setattr(k8s, "run", fake)
    monkeypatch.setattr(k8s, "revision", lambda release: 4)
    command, items = k8s.chart_plan(meta, "nexent", ROOT, tmp_path, work)
    assert "--reset-values" in command and "--no-hooks" in command and "nexent-config" in items
    checked = k8s.objects(work, original("helm", "template", "nexent", work / "nexent", "-f", values,
                                         "-n", "nexent", "--is-upgrade", "--no-hooks"))
    assert not any(obj["kind"] == "Job" for obj in checked)
    assert any(obj["metadata"]["name"] == "retained-claim" for obj in checked)
    assert (ROOT / "deploy/k8s/helm/nexent/templates/sql-migration-job.yaml").exists()


def test_latest_incomplete_point_blocks_fallback_to_older_backup(recovery, tmp_path):
    restore, point, old, data, backup, env = recovery
    incomplete = point.parent / "upgrade-docker-20261222-000000-AAAAAA"
    (incomplete / "config").mkdir(parents=True)
    (incomplete / "config/VERSION").write_text("v2.6.0")
    subprocess.run([sys.executable, "-B", ENTRY, "capture", "docker", incomplete, old, data],
                   env=env, check=True, timeout=10)
    result = restore()
    assert result.returncode and "Incomplete recovery point" in result.stderr
    assert (data / "skills/new").exists()
    assert restore("--backup-dir", point).returncode == 0


@pytest.mark.parametrize("changed", [True, False])
def test_k8s_image_probe_has_no_real_volumes_and_always_cleans_up(k8s, monkeypatch, changed):
    calls = []
    plan = {"meta": {"nodes": {}, "services": {k8s.DATABASE: {"ids": {"postgresql": "pg-id"}}}},
            "image": "postgres:15-alpine", "pullSecrets": [], "probes": {("old:v1", "Never"): "old-id"}}

    def kube(*args, **kwargs):
        calls.append(args)
        if args[0] == "create":
            spec = json.loads(kwargs["data"])["spec"]
            assert spec["volumes"] == [{"name": "data", "emptyDir": {}}]
            assert spec["initContainers"][0]["imagePullPolicy"] == "Never"
            assert not spec["automountServiceAccountToken"]
            return "pod/nexent-restore-probe"

    monkeypatch.setattr(k8s, "kube", kube)
    monkeypatch.setattr(k8s, "get", lambda pod: {"status": {
        "containerStatuses": [{"imageID": "pg-id"}],
        "initContainerStatuses": [{"name": "image-0", "imageID": "other" if changed else "old-id"}],
    }})
    if changed:
        with pytest.raises(RuntimeError, match="image ID mismatch"), k8s.helper(plan):
            pytest.fail("Wrong old image must block rollback")
    else:
        with k8s.helper(plan) as execute:
            assert "pod/nexent-restore-probe" in execute
    assert calls[-1][0] == "delete"


@pytest.mark.parametrize("manager", ["nexent-config", "nexent-management"])
def test_k8s_records_actual_mounts_revisions_and_storage_identity(k8s, tmp_path, monkeypatch, manager):
    volumes = {k8s.PG: "external-db", k8s.PROJECT: "branding", k8s.SKILLS: "skills", k8s.WORKSPACE: "workspace"}
    items = {}
    pods = []
    for name, release, mounts in ((k8s.DATABASE, k8s.INFRA, [k8s.PG]), (k8s.CONFIG, k8s.APP, [k8s.SKILLS, k8s.WORKSPACE]),
                                  ("nexent-web", k8s.APP, [k8s.PROJECT])):
        container_name = manager if name == k8s.CONFIG else name
        container = {"name": container_name, "image": container_name + ":v2.6.0",
                     "volumeMounts": [{"name": volumes[path], "mountPath": path} for path in mounts]}
        spec = {"containers": [container], "nodeName": "original-node", "volumes": [
            {"name": volumes[path], "persistentVolumeClaim": {"claimName": volumes[path]}} for path in mounts]}
        items[name] = {"metadata": {"name": name, "annotations": {"meta.helm.sh/release-name": release,
                                                                  "meta.helm.sh/release-namespace": "nexent"}},
                       "spec": {"replicas": 1, "template": {"spec": spec}}}
        pods.append({"metadata": {"name": name, "labels": {"app": name}}, "spec": spec,
                     "status": {"phase": "Running", "containerStatuses": [{"name": container_name, "imageID": "original-id"}]}})

    def get(kind, *args):
        if kind == "deployments":
            return {"items": list(items.values())}
        if kind == "pods":
            return {"items": pods}
        if kind == "pvc":
            return {"metadata": {"uid": args[0]}, "spec": {"volumeName": "pv-" + args[0]}, "status": {"phase": "Bound"}}
        assert kind == "pv"
        return {"metadata": {"uid": args[0]}, "spec": {"claimRef": {"uid": args[0][3:]}, "hostPath": {}}}

    def run(*args):
        if args[0] == "kubectl":
            assert args[1] == "exec" and "pg_controldata" in str(args)
            return "123"
        if args[1] == "status":
            return json.dumps({"name": args[2], "namespace": "nexent", "version": 9})
        assert args[1:3] == ("get", "values") and args[args.index("--revision") + 1] == "9"
        return '{"original": true}'

    monkeypatch.setattr(k8s, "run", run)
    monkeypatch.setattr(k8s, "get", get)
    meta = k8s.capture(tmp_path, "")
    assert meta["claims"] == volumes and meta["cluster"] == "123"
    assert meta["nodes"] == dict.fromkeys(volumes.values(), "original-node")
    assert meta["bindings"]["external-db"] == ["external-db", "pv-external-db", "pv-external-db", True]
    assert meta["services"][k8s.CONFIG]["ids"][manager] == "original-id"
    assert meta["image"] == manager + ":v2.6.0"
    assert meta["revisions"] == {k8s.APP: 9, k8s.INFRA: 9}
    for release in meta["revisions"]:
        assert json.loads((tmp_path / (release + ".json")).read_text()) == {"original": True}
    container["volumeMounts"][0]["subPath"] = "partial"
    with pytest.raises(RuntimeError, match="Partial recovery"):
        k8s.claims(items)


@pytest.mark.parametrize("language", ["zh", "en"])
def test_custom_backup_requires_exact_path_without_external_index(recovery, tmp_path, language):
    restore, point, old, data, backup, env = recovery
    env["DEPLOYMENT_LANG"] = language
    assert not (tmp_path / ".local").exists()
    moved = tmp_path / "custom backup" / point.name
    moved.parent.mkdir()
    point.rename(moved)
    point.parent.rmdir()
    result = restore()
    assert result.returncode != 0 and "nexent-backups" in result.stderr
    assert "--backup-dir" in result.stderr and "config/rollback.json" in result.stderr
    assert restore("--backup-dir", moved.parent).returncode != 0
    assert "stop -t" not in (tmp_path / "calls").read_text()
    assert restore("--backup-dir", moved).returncode == 0
    assert not (tmp_path / ".local").exists()


def test_default_scan_uses_name_and_skips_other_instances_and_platforms(recovery, tmp_path):
    restore, point, old, data, backup, env = recovery
    other = point.parent / "upgrade-docker-20261224-010203-abcdef"
    shutil.copytree(point, other)
    other_env = dict(env, DAEMON="another-daemon")
    for action, extra in [("capture", [old, data]), ("complete", [])]:
        subprocess.run([sys.executable, "-B", ENTRY, action, "docker", other, *extra],
                       env=other_env, check=True, timeout=10)
    (point.parent / "upgrade-k8s-20261225-120000-abcdef").mkdir()
    (point.parent / "docker-20261227-000000").mkdir()
    older = point.parent / "upgrade-docker-20261220-235959-zzzzzz"
    shutil.copytree(point, older)
    os.utime(older, None)
    result = restore()
    assert result.returncode == 0, result.stderr
    assert (point / "rollback-state.json").is_file()
    assert not (older / "rollback.log").exists() and not (other / "rollback.log").exists()
    assert not (tmp_path / ".local").exists()


@pytest.mark.parametrize("fault", ["invalid", "legacy", "symlink", "ambiguous", "used", "damaged"])
def test_default_scan_never_silently_selects_an_older_point(recovery, tmp_path, fault):
    restore, point, old, data, backup, env = recovery
    stamp = "20261221-000000" if fault == "ambiguous" else "20261222-000000"
    newer = point.parent / f"upgrade-docker-{stamp}-AAAAAA"
    if fault == "symlink":
        newer.symlink_to(point, target_is_directory=True)
    else:
        shutil.copytree(point, newer)
    manifest = newer / "config/rollback.json"
    if fault == "invalid":
        manifest.write_text("{")
    elif fault == "legacy":
        manifest.unlink()
    elif fault == "used":
        (newer / "rollback-state.json").write_text('"done"')
    elif fault == "damaged":
        manifest.write_text(json.dumps(dict(json.loads(manifest.read_text()), instance="incorrect")))
    result = restore()
    assert result.returncode != 0
    if fault == "legacy":
        assert "config/rollback.json" in result.stderr
    if fault == "ambiguous":
        assert "--backup-dir" in result.stderr
    assert not (point / "rollback.log").exists()
    assert "stop -t" not in (tmp_path / "calls").read_text()
    assert (data / "skills/new").exists()


def test_k8s_scan_filters_by_namespace_and_platform_without_index(tmp_path, monkeypatch, k8s):
    rollback = importlib.import_module("rollback")
    monkeypatch.setenv("HOME", str(tmp_path))
    base = tmp_path / "nexent-backups"
    (base / "upgrade-docker-20261224-120000-abcdef").mkdir(parents=True)
    point = base / "upgrade-k8s-20261222-120000-abcdef"
    (point / "config").mkdir(parents=True)
    (point / "config/VERSION").write_text("v2.6.0")
    monkeypatch.setattr(k8s, "identity", lambda: "namespace-uid")
    monkeypatch.setattr(k8s, "capture", lambda config, root: {"image": "config:v2.6.0"})
    rollback.capture(k8s, "k8s", point, tmp_path, "")
    assert not (tmp_path / ".local").exists()
    assert rollback.latest_point("k8s", "namespace-uid")[0] == point
    with pytest.raises(RuntimeError, match="--backup-dir"):
        rollback.latest_point("k8s", "other-namespace")
