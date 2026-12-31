# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Compose recovery using recorded bind mounts and local image identities."""

from contextlib import contextmanager
import json
import os
from pathlib import Path, PureWindowsPath
import re
import time

import upgrade_lock
from rollback import OFFICIAL, PG, PROJECT, SKILLS, WORKSPACE, require, run, safe_dir, stream

DATABASE = "nexent-postgresql"
CONFIG = "nexent-config"
MANAGEMENT = "nexent-management"
DESKTOP_BIND_PREFIX = "/run/desktop/mnt/host/wsl/docker-desktop-bind-mounts/"
WSL_BIND_ROOT = Path("/mnt/wsl/docker-desktop-bind-mounts")
REUSED = {"nexent-elasticsearch", "nexent-minio", "redis"}
AUTH = {"db", "auth", "kong"}
APPS = {CONFIG, MANAGEMENT, "nexent-gateway", "nexent-ops", "nexent-runtime", "nexent-mcp",
        "nexent-data-process", "nexent-northbound", "nexent-web", "nexent-openssh-server"}
CONTROL = 'LC_ALL=C pg_controldata "$1" | awk -F ": *" \'/Database system identifier/{print $2}\''


def identity():
    daemon = run("docker", "info", "--format", "{{.ID}}")
    require(daemon, "Cannot identify Docker daemon")
    return daemon


@contextmanager
def lock(root):
    root = safe_dir(Path(root))
    token = upgrade_lock.acquire(root, "rollback", os.getpid())
    try:
        yield
    finally:
        upgrade_lock.release(root, token)


def containers(all_states=False):
    ids = run("docker", "ps", *(["-a"] if all_states else []), "--filter",
              "label=com.docker.compose.project=nexent", "--format", "{{.ID}}").split()
    result = {}
    for item in json.loads(run("docker", "inspect", *ids)) if ids else []:
        labels = item["Config"]["Labels"]
        name = labels["com.docker.compose.service"]
        require(labels["com.docker.compose.project"] == "nexent", "Unexpected Compose project")
        if name == "nexent-sql-migrate" or labels.get("com.docker.compose.oneoff", "").lower() == "true":
            require(not item["State"]["Running"], "A deployment job is still running")
            continue
        if name in APPS | AUTH | REUSED | {DATABASE}:
            require(name not in result, f"Duplicate Compose service: {name}")
            result[name] = item
    return result


def mounts(item):
    return {m["Destination"]: m.get("Name") or m["Source"] for m in item["Mounts"]}


def bind_path(source):
    """Translate Docker Desktop drive aliases only on a Windows host."""
    path = Path(source)
    if isinstance(path, PureWindowsPath):
        match = re.fullmatch(r"(?:/run/desktop/mnt/host|/host_mnt)?/([a-zA-Z])/(.+)", source)
        if match:
            return Path(f"{match[1]}:/{match[2]}")
    return path


def same_host_path(source, expected):
    # Keep the original exact comparison for POSIX paths.
    return bind_path(source) == expected if isinstance(expected, PureWindowsPath) else source == str(expected)


def matches_bind(source, expected):
    if same_host_path(source, expected):
        return True
    if not source.startswith(DESKTOP_BIND_PREFIX):
        return False
    # Docker Desktop exposes the same bind under a different prefix inside WSL.
    relative = Path(source[len(DESKTOP_BIND_PREFIX):])
    if relative.is_absolute() or ".." in relative.parts or len(relative.parts) != 2:
        return False
    try:
        return (WSL_BIND_ROOT / relative).samefile(expected)
    except OSError:
        return False


def storage(root, items):
    require(matches_bind(mounts(items[DATABASE])[PG], root / "postgresql/data"), "PostgreSQL mount mismatch")
    for service, item in items.items():
        binds = mounts(item)
        for dest, name in ((SKILLS, "skills"), (PROJECT, "project-config")):
            if dest in binds:
                require(matches_bind(binds[dest], root / name),
                        f"{service}: wrong mount for {name}, expected {root / name}")


def capture(config, root):
    items = containers()
    base = safe_dir(Path(root))
    storage(base, items)
    services = {name: {"image": item["Config"]["Image"], "id": item["Image"]} for name, item in items.items()}
    manager = MANAGEMENT if MANAGEMENT in items else CONFIG
    files = items[manager]["Config"]["Labels"]["com.docker.compose.project.config_files"].split(",")
    compose = [Path(file).name for file in files if "supabase" not in file]
    if "db" in items:
        compose.append("docker-compose-supabase" + (".prod.yml" if ".prod." in compose[0] else ".yml"))
    cluster = run("docker", "exec", DATABASE, "sh", "-ec", CONTROL, "_", PG)
    require(cluster.isdigit(), "Cannot identify PostgreSQL cluster")
    dirs = ["postgresql/data", "skills"] + [d for d in ("project-config", "nginx") if (base / d).exists()]
    for name in dirs:
        safe_dir(base / name)
    binds = mounts(items[manager])
    official = binds.get(WORKSPACE + "/" + OFFICIAL) or str(bind_path(binds[WORKSPACE]) / OFFICIAL)
    if isinstance(base, PureWindowsPath):
        official = str(bind_path(official))
    supabase = mounts(items["db"]) if "db" in items else {}
    volumes = {}
    for item in items.values():
        for dest, name in mounts(item).items():
            if dest in ("/etc/postgresql-custom", "/mnt/nexent/workdir") and not bind_path(name).is_absolute():
                created = run("docker", "volume", "inspect", "--format", "{{.CreatedAt}}", name)
                require(created, f"Cannot identify named volume: {name}")
                volumes[dest] = [name, created]
    return {"services": services, "compose": compose, "image": services[manager]["image"],
            "root": root, "dirs": dirs, "official": official, "cluster": cluster,
            "supabase": supabase, "volumes": volumes,
            "storage": {key: mounts(items[key]) for key in REUSED if key in items}}


def targets(meta):
    dirs = set(meta["dirs"])
    require({"postgresql/data", "skills"} <= dirs <= {"postgresql/data", "skills", "project-config", "nginx"},
            "Invalid Docker backup selection")
    root = safe_dir(Path(meta["root"]))
    return {f"{root.name}/{name}": str(root / name) for name in meta["dirs"]}


def pg_target(meta):
    return str(Path(meta["root"]) / "postgresql/data")


def helper(image, target, readonly=False):
    require("," not in str(target), "Unsupported bind mount path")
    return ["docker", "run", "--rm", "-i", "--network", "none", "--mount",
            f"type=bind,src={target},dst=/restore" + (",readonly" if readonly else ""),
            "--entrypoint", "sh", image, "-ec"]


def prepare(meta, config, old, sources, work, retry):
    root = safe_dir(Path(meta["root"]))
    require(root not in config.parents, "Recovery point must be outside the data directory")
    current = containers(True)
    storage(root, current)
    for key, saved in meta["storage"].items():
        require(current[key]["State"]["Running"] and mounts(current[key]) == saved, f"Check retained {key} storage")
    services = meta["services"]
    require(set(services) <= APPS | REUSED | AUTH | {DATABASE}, "Unexpected service in manifest")
    require(len({CONFIG, MANAGEMENT} & services.keys()) == 1 and DATABASE in services, "Incomplete service list")
    if meta["supabase"]:
        db = safe_dir(root / "volumes/db/data")
        require(same_host_path(meta["supabase"][PG], db) and (db / "PG_VERSION").is_file(),
                "Missing Supabase database")
    for name, created in meta["volumes"].values():
        require(run("docker", "volume", "inspect", "--format", "{{.CreatedAt}}", name) == created,
                f"Named volume changed: {name}")
    compose = ["docker", "compose", "-p", "nexent", "--profile", "*", "--env-file", config / ".env"]
    if (config / ".env.generated").is_file():
        compose.extend(["--env-file", config / ".env.generated"])
    for name in meta["compose"]:
        path = old / "deploy/docker/compose" / name
        require(Path(name).name == name and name.startswith("docker-compose") and path.is_file(),
                f"Missing old Compose file: {name}")
        compose.extend(["-f", path])
    # Use saved interpolation values, not the caller's application environment.
    env = {k: v for k, v in os.environ.items() if k.startswith("DOCKER_") or k in
           {"PATH", "HOME", "XDG_RUNTIME_DIR", "SSH_AUTH_SOCK", "SSH_AGENT_PID"}}
    if os.name == "nt":
        # Native process startup and Docker Desktop require the Windows system and profile paths.
        env.update({key: os.environ[key] for key in ("SYSTEMROOT", "USERPROFILE") if key in os.environ})
    env["ROOT_DIR"] = str(root)
    rendered = json.loads(run(*compose, "config", "--no-env-resolution", "--format", "json", env=env))
    for name, service in services.items():
        spec = rendered["services"][name]
        # Retained containers can use a mirror tag for the same local image.
        require((name in REUSED or spec["image"] == service["image"]) and
                run("docker", "image", "inspect", "--format", "{{.Id}}", spec["image"]) == service["id"],
                f"Restore the original local image for {name}")
        if name in REUSED:
            require(current[name]["Image"] == service["id"], f"Retained {name} image has changed")
        for entry in spec.get("env_file", []):
            path = Path(entry["path"] if isinstance(entry, dict) else entry)
            if path.parent == old / "deploy/env" and not (isinstance(entry, dict) and not entry.get("required", True)):
                require((config / path.name).is_file(), f"Missing original environment file: {path.name}")
        for mount in spec.get("volumes", []):
            dest = mount["target"]
            if dest in meta["volumes"]:
                require(rendered["volumes"][mount["source"]]["name"] == meta["volumes"][dest][0],
                        f"Old Compose named volume mismatch: {dest}")
            if mount.get("type") == "bind" and dest.endswith((".sql", ".py", ".yml")):
                require(bind_path(mount["source"]).is_file(), f"Missing old Compose file for {dest}")
            if dest == "/opt/nexent/sql":
                require((bind_path(mount["source"]) / "init.sql").is_file(), "Missing old SQL package")
            if (dest == PG and name == DATABASE) or dest in (SKILLS, PROJECT):
                expected = {PG: "postgresql/data", SKILLS: "skills", PROJECT: "project-config"}[dest]
                require(same_host_path(mount["source"], root / expected), f"Old Compose bind mismatch: {dest}")
            if name == "db" and dest == PG:
                require(meta["supabase"] and same_host_path(mount["source"], root / "volumes/db/data"),
                        "Old Supabase bind mismatch")
            if name in (CONFIG, MANAGEMENT) and dest in (WORKSPACE, WORKSPACE + "/" + OFFICIAL):
                path = bind_path(mount["source"])
                require(same_host_path(meta["official"], path / OFFICIAL if dest == WORKSPACE else path),
                        "Old official Skills mount mismatch")
    official = Path(meta["official"])
    require(official.name == OFFICIAL and official.parent != Path("/"), "Unsafe official Skills path")
    safe_dir(official.parent)
    if not official.exists():
        require(not official.is_symlink() and os.access(official.parent, os.W_OK), "Cannot restore official Skills")
    pg = pg_target(meta)
    image = services[DATABASE]["id"]
    for target, source in sources.items():
        path = safe_dir(Path(target))
        require(path != old and path not in old.parents, "Deployment is inside a recovery target")
        size = sum(p.stat().st_size for p in source.rglob("*") if p.is_file())
        run(*helper(image, path), 'test -w /restore && test "$(df -Pk /restore | awk \'END{print $4}\')" -ge "$1"',
            "_", str((size + 1023) // 1024))
    require(official not in config.parents and official not in old.parents, "Official Skills overlap recovery files")
    if official.exists():
        safe_dir(official)
    run(*helper(image, sources[pg], True), "pg_verifybackup /restore")
    control = run(*helper(image, pg, True), CONTROL, "_", "/restore")
    require(control == meta["cluster"] or retry and not control, "Current PostgreSQL cluster mismatch")
    return {"meta": meta, "compose": compose, "env": env, "image": image}


def stop():
    items = containers()
    for group in (APPS | AUTH, {DATABASE}):
        ids = [item["Id"] for key, item in items.items() if key in group]
        if ids:
            run("docker", "stop", "-t", "60", *ids)
    require(not (containers().keys() & (APPS | AUTH | {DATABASE})), "Writers still running")


def restore_data(plan, sources, official):
    meta = plan["meta"]
    target = Path(meta["official"])
    target.mkdir(exist_ok=True)
    for dest, source in [*sources.items(), (str(target), official)]:
        command = 'find /restore -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +; tar -C /restore -xf -'
        if dest == pg_target(meta):
            command += '; chown -R postgres:postgres /restore; chmod 700 /restore; pg_verifybackup /restore'
        stream(source, *helper(plan["image"], safe_dir(Path(dest))), command)


def check_services(names, meta, active):
    for name in names:
        require(name in active, f"{name} is not running")
        require(active[name]["Image"] == meta["services"][name]["id"], f"{name} image mismatch")
        health = active[name]["State"].get("Health", {}).get("Status", "healthy")
        require(health == "healthy", f"{name} health: {health}")
    if DATABASE in names:
        try:
            run("docker", "exec", DATABASE, "sh", "-ec", 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"')
        except RuntimeError as error:
            raise RuntimeError(f"{DATABASE} pg_isready failed") from error

    # Config and Runtime first exposed the readiness route in v2.6.0.
    legacy = re.fullmatch(r"v?2\.[45]\.\d+(?:[-.][\w.-]+)?", meta["version"])
    path = "/docs" if legacy else "/health/ready"
    for name, port in ((CONFIG, 5010), (MANAGEMENT, 5010), ("nexent-runtime", 5014)):
        if name in names:
            try:
                status = run("docker", "exec", name, "curl", "--noproxy", "*", "-sS", "--max-time", "3",
                             "-o", "/dev/null", "-w", "%{http_code}", f"http://127.0.0.1:{port}{path}")
            except RuntimeError as error:
                raise RuntimeError(f"{name} {path} request failed") from error
            require(status == "200", f"{name} {path} returned HTTP {status}")


def wait_for(names, meta):
    deadline = time.monotonic() + 300
    while True:
        active = containers()
        try:
            check_services(names, meta, active)
            return
        except RuntimeError as error:
            require(time.monotonic() < deadline, f"Timed out waiting for old services: {error}")
        time.sleep(2)


def start(plan):
    services = plan["meta"]["services"]
    for name, item in containers(True).items():
        if name in APPS | AUTH and name not in services:
            run("docker", "rm", item["Id"])
    for group in ({DATABASE, "db"}, {"auth", "kong"}, APPS):
        names = sorted(group & services.keys())
        if names:
            run(*plan["compose"], "up", "-d", "--pull", "never", "--no-deps", "--force-recreate",
                *names, env=plan["env"])
            wait_for(names, plan["meta"])


def verify(plan):
    services = plan["meta"]["services"]
    wait_for(services, plan["meta"])
    require(run("docker", "exec", DATABASE, "sh", "-ec", CONTROL, "_", PG) == plan["meta"]["cluster"],
            "Restored cluster mismatch")
