# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Create and consume upgrade recovery points without running installation code."""

import argparse
from contextlib import ExitStack
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

DEPLOY = Path(__file__).resolve().parents[1]
PG = "/var/lib/postgresql/data"
SKILLS = "/mnt/nexent-data/skills"
PROJECT = "/mnt/nexent-data/project-config"
WORKSPACE = "/mnt/nexent"
OFFICIAL = "official-skills-zip"
UPGRADE_TIMESTAMP = "%Y%m%d-%H%M%S"


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*args, data=None, **options):
    # Helm and Compose can include secrets even in command diagnostics.
    result = subprocess.run(args, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options)
    require(result.returncode == 0, f"{args[0]} {args[1]} failed (exit {result.returncode})")
    return result.stdout.decode(errors="replace").strip()


def stream(source, *args):
    with subprocess.Popen(["tar", "-C", source, "-cf", "-", "."], stdout=subprocess.PIPE) as archive:
        output = run(*args, stdin=archive.stdout)
        require(archive.wait() == 0, "Could not stream recovery files")
        return output


def write(path, obj):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
        json.dump(obj, out, sort_keys=True, indent=2)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, path)


def read(path):
    require(path.is_file() and not path.is_symlink(), f"Missing or invalid recovery metadata: {path}")
    return json.loads(path.read_text())


def safe_dir(path):
    require(path.is_absolute() and path != Path(path.anchor) and path.resolve(strict=True) == path
            and path.is_dir(), f"Unsafe or missing directory: {path}")
    return path


def fingerprint(directory, exclude=()):
    """Include empty folders, modes and file contents. Never follow links."""
    safe_dir(directory)
    digest = hashlib.sha256()
    for base, dirs, files in os.walk(directory, onerror=lambda error: require(False, str(error))):
        for name in sorted(dirs + files):
            path = Path(base) / name
            relative = str(path.relative_to(directory))
            if relative in exclude:
                continue
            require(not path.is_symlink() and (path.is_dir() or path.is_file()), f"Unsupported entry: {path}")
            stat = path.stat()
            digest.update(json.dumps([relative, stat.st_mode, stat.st_size if path.is_file() else 0]).encode())
            if path.is_file():
                with path.open("rb") as handle:
                    for block in iter(lambda: handle.read(1024 * 1024), b""):
                        digest.update(block)
        dirs.sort()
    return digest.hexdigest()


def version(path):
    value = (path / "VERSION").read_text().strip()
    require(value and "/" not in value, f"Invalid VERSION in {path}")
    return value


def recovery_metadata(point, platform):
    config = safe_dir(safe_dir(point) / "config")
    manifest = config / "rollback.json"
    zh = os.environ.get("DEPLOYMENT_LANGUAGE") == "zh"
    require(manifest.is_file(),
            f"{point} 缺少 config/rollback.json，历史备份只能手工恢复。" if zh else
            f"Missing config/rollback.json in {point}. Historical backups require manual recovery.")
    try:
        meta = read(manifest)
    except ValueError as error:
        raise RuntimeError(f"Invalid recovery metadata in {manifest}") from error
    require(isinstance(meta, dict) and meta.get("format") == 1 and meta.get("platform") == platform
            and isinstance(meta.get("instance"), str) and meta["instance"]
            and meta.get("status") in ("incomplete", "complete"), f"Invalid recovery metadata in {manifest}")
    # Check the identity before excluding a finished backup belonging to another instance.
    if meta["status"] == "complete":
        require(read(point / "rollback.sha256") == hashlib.sha256(manifest.read_bytes()).hexdigest(),
                f"Recovery manifest changed after backup: {manifest}")
    return meta


def skip_marker(platform, identity):
    key = hashlib.sha256(identity.encode()).hexdigest()
    return Path.home() / "nexent-backups" / f".no-backup-{platform}-{key}.json"


def record_skipped_upgrade(platform, identity):
    """Prevent default rollback from silently selecting a previous upgrade."""
    marker = skip_marker(platform, identity)
    marker.parent.mkdir(mode=0o700, exist_ok=True)
    safe_dir(marker.parent)
    write(marker, time.strftime(UPGRADE_TIMESTAMP, time.gmtime()))


def latest_point(platform, identity):
    base = Path.home() / "nexent-backups"
    zh = os.environ.get("DEPLOYMENT_LANGUAGE") == "zh"
    # upgrade_begin embeds a UTC timestamp. Copying a point or writing rollback.log changes its mtime.
    pattern = re.compile(rf"upgrade-{platform}-(\d{{8}}-\d{{6}})-[A-Za-z0-9]+")
    selected = None
    if base.exists():
        for point in sorted(safe_dir(base).iterdir(), reverse=True):
            match = pattern.fullmatch(point.name)
            if not match:
                continue
            if selected and match[1] != selected[0]:
                break
            meta = recovery_metadata(point, platform)
            if meta["instance"] != identity:
                continue
            require(not selected,
                    "同一秒内存在多个恢复点，请用 --backup-dir 指定具体升级目录。" if zh else
                    "Multiple recovery points share the latest timestamp. Select one with --backup-dir.")
            selected = (match[1], point, meta)
    marker = skip_marker(platform, identity)
    if marker.exists() or marker.is_symlink():
        skipped = read(marker)
        try:
            stamp = time.strptime(skipped, UPGRADE_TIMESTAMP)
        except (TypeError, ValueError) as error:
            raise RuntimeError(f"Invalid upgrade timestamp in {marker}") from error
        require(time.strftime(UPGRADE_TIMESTAMP, stamp) == skipped, f"Invalid upgrade timestamp in {marker}")
        require(selected and selected[0] > skipped,
                "当前实例从 :latest 升级时未备份。若要恢复其他版本，请用 --backup-dir 指定有效恢复点。" if zh else
                "No backup was created for the :latest upgrade. Select a supported recovery point with --backup-dir.")
    if selected:
        return selected[1], selected[2]
    raise RuntimeError(
        f"在 {base} 未找到当前 {platform} 实例的恢复点。自定义备份请用 --backup-dir 指定包含 config/rollback.json 的升级目录。"
        if zh else f"No recovery point for this {platform} instance in {base}. "
        "For custom backups, use --backup-dir to select the upgrade directory containing config/rollback.json.")


def is_latest_image(image):
    require(isinstance(image, str) and image.strip(), "Missing Management/Config image")
    return image.partition("@")[0].endswith(":latest")


def require_supported_image(image):
    # Historical manifests may have used the checkout VERSION for a mutable tag.
    require(not is_latest_image(image),
            "不支持回退到 :latest 镜像。" if os.environ.get("DEPLOYMENT_LANGUAGE") == "zh" else
            "Rollback to a :latest image is not supported.")


def capture(adapter, platform, point, source, root):
    identity = adapter.identity()
    config = point / "config"
    meta = {"format": 1, "platform": platform, "instance": identity, "source": str(source),
            "target_version": version(DEPLOY.parent), "status": "incomplete"}
    write(config / "rollback.json", meta)
    meta.update(adapter.capture(config, root))
    require_supported_image(meta["image"])
    tag = meta["image"].split("@")[0].rsplit(":", 1)[-1]
    meta["version"] = tag if re.fullmatch(r"v?\d+\.\d+\.\d+([-.][\w.-]+)?", tag) else version(config)
    write(config / "rollback.json", meta)


def paths(adapter, meta, point):
    config = safe_dir(point / "config")
    expected = adapter.targets(meta)
    rows = [line.split("\t") for line in (config / "backup-paths.tsv").read_text(encoding="utf-8").splitlines()]
    require(all(len(row) == 2 for row in rows) and len(rows) == len(dict(rows))
            and dict(rows) == expected, "Backup paths do not match the recorded storage")
    folders = [p for p in point.iterdir() if p.name.startswith(meta["platform"] + "-")]
    require(len(folders) == 1 and re.fullmatch(r"(docker|k8s)-\d{8}-\d{6}", folders[0].name),
            "Expected one complete platform backup")
    folder = safe_dir(folders[0])
    sources = {}
    for name, target in expected.items():
        path = folder / name
        require(folder in path.parents and ".." not in path.parts, "Invalid backup path")
        sources[target] = safe_dir(path)
    return folder, sources


def seal(adapter, meta, point):
    folder, sources = paths(adapter, meta, point)
    pg = sources[adapter.pg_target(meta)]
    for name in ("PG_VERSION", "global/pg_control", "backup_label", "backup_manifest"):
        require((pg / name).is_file() and (pg / name).stat().st_size, f"Missing PostgreSQL {name}")
    with (pg / "global/pg_control").open("rb") as control:
        cluster = str(int.from_bytes(control.read(8), sys.byteorder))
    require(cluster == meta["cluster"], "PostgreSQL cluster identity mismatch")
    return {"backup": folder.name, "data_hash": fingerprint(folder),
            "config_hash": fingerprint(point / "config", {"rollback.json"})}


def restore_config(config, old, platform):
    for name, directory in ((".env", "env"), ("monitoring.env", "env"), ("deploy.options", platform),
                            (".env.generated", "docker")):
        if (config / name).is_file():
            target = safe_dir(old / "deploy" / directory) / name
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
                with (config / name).open("rb") as source:
                    shutil.copyfileobj(source, tmp)
            os.replace(tmp.name, target)


def select_point(args, identity):
    if not args.backup_dir:
        return latest_point(args.platform, identity)
    point = Path(os.path.abspath(args.backup_dir))
    meta = recovery_metadata(point, args.platform)
    require(meta["instance"] == identity, "Recovery point belongs to another instance")
    return point, meta


def restore(adapter, args):
    platform = args.platform
    with ExitStack() as locks:
        if platform == "k8s":
            locks.enter_context(adapter.lock())
        identity = adapter.identity()
        point, meta = select_point(args, identity)
        require(meta["status"] == "complete", "Incomplete recovery point")
        require_supported_image(meta["image"])
        if platform == "docker":
            # The recovery point identifies the original data root. Recheck it under the lock.
            locks.enter_context(adapter.lock(meta["root"]))
            require(select_point(args, identity) == (point, meta), "Recovery point changed. Retry rollback.")
        config = point / "config"
        log = point / "rollback.log"
        state = point / "rollback-state.json"
        require(not log.is_symlink() and not state.is_symlink(), "Unsafe rollback state")

        def report(message):
            print(message, flush=True)
            with log.open("a", encoding="utf-8") as output:
                print(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), message, file=output)

        started = False
        try:
            report(f"[rollback 1/7] Recovery point {point}")
            prior = read(state) if state.exists() else "new"
            require(prior in ("new", "restoring", "failed"), "This recovery point was already rolled back")
            old = safe_dir((args.reuse_from or Path(meta["source"])).resolve(strict=True))
            require(point != old and point not in old.parents, "Old deployment must be separate from the backup")
            report(f"[rollback 2/7] {meta['target_version']} -> {meta['version']} using {old}")
            require(version(old).lstrip("v") == meta["version"].lstrip("v"), "Old deployment version mismatch")
            require((old / "deploy.sh").is_file(), "Old deployment entrypoint missing")
            for directory in ("env", platform):
                require(os.access(safe_dir(old / "deploy" / directory), os.W_OK), "Configuration is read-only")
            if args.verify_script:
                require(args.verify_script.is_file() and os.access(args.verify_script, os.X_OK),
                        "Expected an executable verification script")
            require(meta["seal"] == seal(adapter, meta, point), "Recovery files changed after backup")
            _, sources = paths(adapter, meta, point)
            official = safe_dir(old / "deploy/docker/assets" / OFFICIAL)
            require(any(official.glob("*.zip")), "Missing official Skills")
            fingerprint(official)
            report("Overwrite without saving current data: " + ", ".join(sources) +
                   ", saved deployment configuration and official Skill archives. "
                   "Keep Elasticsearch, MinIO, Redis, logs, trajectory, workspace and Supabase storage in place.")
            with tempfile.TemporaryDirectory() as work:
                plan = adapter.prepare(meta, config, old, sources, Path(work), prior != "new")
                report("[rollback 3/7] Stopping writers and PostgreSQL")
                write(state, "restoring")
                started = True
                adapter.stop()
                report("[rollback 4/7] Restoring selected data")
                adapter.restore_data(plan, sources, official)
                report("[rollback 5/7] Restoring deployment configuration")
                restore_config(config, old, platform)
                report("[rollback 6/7] Starting the previous release")
                adapter.start(plan)
                report("[rollback 7/7] Checking service health and acceptance")
                adapter.verify(plan)
                if args.verify_script:
                    run(str(args.verify_script.resolve()), platform)
            write(state, "done")
            started = False
            report("Rollback complete. Verify login, history, attachments and tools before resuming writes.")
        except BaseException as error:
            if started:
                try:
                    adapter.stop()
                except Exception:
                    report("WARNING: could not confirm shutdown. Check all writers immediately.")
                write(state, "failed")
            report(f"Rollback failed ({error}). Keep writes paused. Correct the error and retry the same command.")
            raise


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("capture", "complete", "restore", "skip"):
        sub = commands.add_parser(name, allow_abbrev=False)
        sub.add_argument("platform", choices=("docker", "k8s"))
        if name == "restore":
            sub.add_argument("--rollback", required=True, action="store_true")
            for option in ("--backup-dir", "--reuse-from", "--verify-script"):
                sub.add_argument(option, type=Path)
        elif name == "skip":
            sub.add_argument("root")
        else:
            sub.add_argument("point", type=Path)
            if name == "capture":
                sub.add_argument("source", type=Path)
                sub.add_argument("root")
    args = parser.parse_args()
    require((DEPLOY / args.platform / ("rollback_" + args.platform + ".py")).is_file(), "Platform missing in package")
    sys.path.insert(0, str(DEPLOY / args.platform))
    adapter = importlib.import_module("rollback_" + args.platform)
    if args.command == "restore":
        restore(adapter, args)
    elif args.command == "skip":
        if args.platform == "docker":
            # Keep the bind-mount checks even when there is no recovery snapshot.
            items = adapter.containers()
            managers = [items[name] for name in (adapter.MANAGEMENT, adapter.CONFIG) if name in items]
            require(len(managers) == 1 and is_latest_image(managers[0]["Config"]["Image"]),
                    "Management/Config image changed during upgrade. Retry the deployment.")
            adapter.storage(safe_dir(Path(args.root)), items)
        record_skipped_upgrade(args.platform, adapter.identity())
    elif args.command == "capture":
        capture(adapter, args.platform, args.point, args.source.resolve(), args.root)
    else:
        path = args.point / "config/rollback.json"
        meta = read(path)
        require(meta["status"] == "incomplete" and meta["instance"] == adapter.identity()
                and meta["platform"] == args.platform, "Unexpected upgrade instance")
        meta["seal"] = seal(adapter, meta, args.point)
        meta["status"] = "complete"
        write(path, meta)
        write(args.point / "rollback.sha256", hashlib.sha256(path.read_bytes()).hexdigest())


if __name__ == "__main__":
    for name in ("SIGHUP", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is not None:
            signal.signal(sig, signal.default_int_handler)
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, ImportError, KeyboardInterrupt) as error:
        sys.exit(f"Recovery error: {error or 'interrupted'}")
