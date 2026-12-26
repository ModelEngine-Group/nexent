# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Weekly cache maintenance and daily rotation of isolated Daily resources."""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import subprocess
import time

DAY = 86400
NACOS = "nexent-mock-a2a-nacos-a2a-test-1"
LOG_ROOT = "/home/nacos/logs"
TEMP_LABEL = "nexent.daily.ephemeral"
TFP = re.compile(r"nexent-tfp-[a-f0-9]{10}_anchor(?:_r[0-9]+)?")
TFP_VOLUME = re.compile(r"langfuse-(?:clickhouse-data|clickhouse-logs|minio-data|postgres-data|redis-data)")
ROTATED = re.compile(r"[\w.-]+\.log\.\d{4}-\d\d-\d\d\.\d+(?:\.gz)?")


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=60).strip()


def expired_logs(lines, now, limit=2 * 1024**3):
    files = []
    for line in lines:
        stamp, size, name = line.split(" ", 2)
        if ROTATED.fullmatch(name):
            files.append((float(stamp), int(size), name))
    total = 0
    for stamp, size, name in sorted(files, reverse=True):
        total += size
        if stamp < now - 7 * DAY or (total > limit and stamp < now - DAY):
            yield name


def rotate_logs(apply):
    if NACOS not in docker("ps", "--format", "{{.Names}}").split():
        return 0
    info = json.loads(docker("inspect", NACOS))[0]
    labels = info["Config"]["Labels"]
    if (labels.get("com.docker.compose.project") != "nexent-mock-a2a"
            or labels.get("com.docker.compose.service") != "nacos-a2a-test"):
        return 0
    command = ("exec", info["Id"])
    rows = docker(*command, "find", LOG_ROOT, "-maxdepth", "1", "-type", "f",
                  "-name", "*.log.*", "-printf", "%T@ %s %f\n").splitlines()
    names = list(expired_logs(rows, time.time()))
    if apply and names:
        docker(*command, "rm", "--", *(f"{LOG_ROOT}/{name}" for name in names))
    return len(names)


def old(value, now):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() < now - 7 * DAY


def disposable(volume, now):
    labels = volume.get("Labels") or {}
    project = labels.get("com.docker.compose.project", "")
    role = labels.get("com.docker.compose.volume", "")
    if volume["Driver"] != "local" or volume.get("Options") or not old(volume["CreatedAt"], now):
        return False
    return bool((TFP.fullmatch(project) and TFP_VOLUME.fullmatch(role)
                 and volume["Name"] == f"{project}_{role}") or
                (volume["Name"].startswith("nexent-e2e-") and labels.get(TEMP_LABEL) == "true"))


def prune_volumes(apply):
    names = [v for v in docker("volume", "ls", "-q", "--filter", "dangling=true").split()
             if v.startswith(("nexent-tfp-", "nexent-e2e-"))]
    removed = 0
    for name in names:
        volume = json.loads(docker("volume", "inspect", name))[0]
        if not disposable(volume, time.time()):
            continue
        project = (volume.get("Labels") or {}).get("com.docker.compose.project")
        if project:
            scope = f"label=com.docker.compose.project={project}"
            if docker("ps", "-aq", "--filter", scope) or docker("network", "ls", "-q", "--filter", scope):
                continue
        if apply:
            docker("volume", "rm", name)
        removed += 1
    return removed


def image_candidates(images, used, now):
    groups = defaultdict(list)
    for image in images:
        tags = image.get("RepoTags") or []
        if len(tags) != 1 or not tags[0].startswith("nexent-e2e-"):
            continue
        if (image["Config"].get("Labels") or {}).get(TEMP_LABEL) == "true":
            groups[tags[0].rsplit(":", 1)[0]].append(image)
    for group in groups.values():
        for image in sorted(group, key=lambda item: item["Created"], reverse=True)[2:]:
            if image["Id"] not in used and old(image["Created"], now):
                yield image["Id"]


def weekly(home, apply):
    ids = set(docker("image", "ls", "-q", "--filter", f"label={TEMP_LABEL}=true").split())
    images = json.loads(docker("image", "inspect", *ids)) if ids else []
    used = set()
    if images:
        containers = docker("ps", "-aq").split()
        if containers:
            used = set(docker("inspect", "--format", "{{.Image}}", *containers).split())
    candidates = list(image_candidates(images, used, time.time()))
    if apply:
        for image in candidates:
            docker("image", "rm", image)
    cache = home / "runtime/uv-cache"
    uv = home / "runtime/uv-bin/uv"
    result = {"expired_images": len(candidates)}
    if apply and cache.is_dir() and cache.resolve() == cache and uv.is_file():
        subprocess.run([str(uv), "cache", "prune", "--offline", "--cache-dir", str(cache)],
                       cwd=home, check=True)
        result["uv"] = "pruned"
    return result


def main():
    import fcntl
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--weekly", action="store_true")
    args = parser.parse_args()
    home = args.home.resolve(strict=True)
    with (home / "state/daily.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({"skipped": "daily-active"}))
            return
        stats = {"apply": args.apply, "rotated_logs": rotate_logs(args.apply),
                 "expired_volumes": prune_volumes(args.apply)}
        if args.weekly or datetime.now(timezone(timedelta(hours=8))).weekday() == 6:
            stats.update(weekly(home, args.apply))
        print(json.dumps(stats))


if __name__ == "__main__":
    main()
