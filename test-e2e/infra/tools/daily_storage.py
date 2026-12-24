# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Host maintenance for completed Daily runs. Preview unless --apply is given."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import stat
import time

RETENTION = 30 * 86400
TERMINAL = {"PASSED", "FAILED", "INCOMPLETE"}
MEDIA = {".zip", ".png", ".jpg", ".jpeg", ".webm", ".mp4", ".har", ".log", ".trace"}
MARKER = "evidence-expired.marker"


def directory(path):
    return not path.is_symlink() and path.is_dir() and not os.path.ismount(path)


def metadata(path):
    if path.is_symlink() or not path.is_file():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    return value if isinstance(value, dict) else {}


def finished(batch, cutoff):
    for name in ("summary.json", "status.json"):
        value = metadata(batch / name)
        if value.get("status") not in TERMINAL or not value.get("finished_at"):
            return False
        stamp = datetime.fromisoformat(value["finished_at"].replace("Z", "+00:00"))
        if stamp.tzinfo is None or stamp.timestamp() >= cutoff:
            return False
    return True


def expired_files(folder, cutoff):
    for path in folder.iterdir():
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode) and not os.path.ismount(path):
            yield from expired_files(path, cutoff)
        elif (stat.S_ISREG(info.st_mode) and path.suffix.lower() in MEDIA
              and (path.suffix.lower() != ".zip" or path.name.lower().endswith("trace.zip"))
              and info.st_mtime < cutoff):
            yield path, info.st_size


def clean(home, apply=False, now=None):
    cutoff = (time.time() if now is None else now) - RETENTION
    runs = home / "runs" / "repository-daily"
    if not directory(home / "runs") or not directory(runs):
        raise ValueError("Expected a local repository-daily directory")
    stats = Counter()
    for batch in runs.iterdir():
        try:
            if not directory(batch) or (batch / ".keep").exists() or not finished(batch, cutoff):
                continue
            finalized = batch / "checkpoints"
            if not directory(finalized) or not (finalized / "results.jsonl").is_file():
                continue
            stats["eligible_batches"] += 1
            profiles = batch / "profiles"
            groups = [batch]
            if directory(profiles):
                groups.extend(p for p in profiles.iterdir() if directory(p))
            for group in groups:
                cases = group / "cases"
                if not directory(cases):
                    continue
                for case in cases.iterdir():
                    if not directory(case) or (case / ".keep").exists():
                        continue
                    marked = False
                    for path, size in expired_files(case, cutoff):
                        if apply:
                            if not marked:
                                marker = case / MARKER
                                if not marker.exists():
                                    marker.touch(exist_ok=False)
                                marked = True
                            path.unlink()
                        stats["files"] += 1
                        stats["logical_bytes"] += size
        except (OSError, ValueError, TypeError, AttributeError) as error:
            stats[type(error).__name__] += 1
    return dict(stats)


def sample(home):
    usage = shutil.disk_usage(home)
    state = {"utc": datetime.now(timezone.utc).isoformat(), "free_bytes": usage.free,
             "used_bytes": usage.used}
    launches = home / "runs/daily-launch"
    latest_start = 0
    launch = {}
    if launches.is_dir():
        for path in launches.glob("20*/status.json"):
            if not directory(path.parent):
                continue
            try:
                info = metadata(path)
                start = datetime.fromisoformat(info["started_at"].replace("Z", "+00:00")).timestamp()
            except (KeyError, OSError, AttributeError, ValueError):
                continue
            if start > latest_start:
                state["launch"] = path.parent.name
                state["launch_status"] = info.get("status")
                latest_start, launch = start, info
    runs = home / "runs/repository-daily"
    if launch:
        name = Path(launch.get("batch") or "").name
        latest = runs / name if name.startswith("deployment-20") and directory(runs / name) else None
    else:
        latest = max((p for p in runs.glob("deployment-20*") if directory(p)), default=None)
    if latest:
        info = metadata(latest / "status.json")
        state.update(batch=latest.name, status=info.get("status"),
                     active=[s for s, v in info.get("stages", {}).items() if v == "RUNNING"])
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--sample", action="store_true")
    args = parser.parse_args()
    home = args.home.resolve(strict=True)
    if args.sample:
        print(json.dumps(sample(home)))
        return
    before = shutil.disk_usage(home).free
    if args.apply:
        import fcntl
        with (home / "state/daily.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print(json.dumps({"skipped": "daily-active"}))
                return
            stats = clean(home, apply=True)
    else:
        stats = clean(home)
    print(json.dumps({"apply": args.apply, "free_before": before, "free_after": shutil.disk_usage(home).free,
                      "retention_days": 30, **stats}))


if __name__ == "__main__":
    main()
