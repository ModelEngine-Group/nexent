# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Restore Helm releases without pruning storage or rerunning upgrade jobs."""

from contextlib import contextmanager
import json
import shutil
import time

from rollback import OFFICIAL, PG, PROJECT, SKILLS, WORKSPACE, require, run, safe_dir, stream, write

APP = "nexent"
INFRA = "nexent-infrastructure"
DATABASE = "nexent-postgresql"
CONFIG = "nexent-config"
STORAGE = {"PersistentVolumeClaim", "PersistentVolume"}
WRITERS = {"nexent-config", "nexent-runtime", "nexent-gateway", "nexent-northbound", "nexent-mcp",
           "nexent-data-process", "nexent-web", "nexent-ops", "nexent-supabase-auth", "nexent-supabase-kong",
           "nexent-supabase-db", "nexent-openssh-server"}
CONTROL = 'LC_ALL=C pg_controldata "$1" | awk -F ": *" \'/Database system identifier/{print $2}\''


def kube(*args, **kwargs):
    return run("kubectl", *args[:1], "-n", APP, *args[1:], **kwargs)


def get(*args):
    return json.loads(kube("get", *args, "-o", "json"))


def identity():
    return get("namespace", APP)["metadata"]["uid"]


@contextmanager
def lock():
    token = kube("create", "configmap", "nexent-upgrade-lock", "--from-literal=operation=rollback", "-o", "name")
    require(token == "configmap/nexent-upgrade-lock", "Cannot acquire upgrade lock")
    try:
        yield
    finally:
        kube("delete", token, "--ignore-not-found")


def owner(item):
    annotations = item["metadata"].get("annotations", {})
    if annotations.get("meta.helm.sh/release-namespace") == APP:
        return annotations.get("meta.helm.sh/release-name")


def deployments():
    result = {item["metadata"]["name"]: item for item in get("deployments")["items"]
              if owner(item) in (APP, INFRA)}
    require(DATABASE in result and owner(result[DATABASE]) == INFRA, "Missing Nexent PostgreSQL Deployment")
    return result


def spec(item):
    return item["spec"]["template"]["spec"]


def images(item):
    return {container["name"]: container["image"] for container in spec(item)["containers"]}


def claims(items, partial=False):
    result = {}
    for name, item in items.items():
        volumes = {v["name"]: v["persistentVolumeClaim"]["claimName"]
                   for v in spec(item).get("volumes", []) if "persistentVolumeClaim" in v}
        for container in spec(item)["containers"]:
            for mount in container.get("volumeMounts", []):
                path = mount["mountPath"].rstrip("/")
                if (name == DATABASE and path == PG or name == CONFIG and path in (WORKSPACE, SKILLS, PROJECT)
                        or name == "nexent-web" and path == PROJECT):
                    require(not mount.get("subPath") and not mount.get("subPathExpr"), "Partial recovery mount")
                    claim = volumes[mount["name"]]
                    require(result.setdefault(path, claim) == claim, "Conflicting PVC mounts")
    require(partial or set(result) == {PG, SKILLS, PROJECT, WORKSPACE} and len(set(result.values())) == 4,
            "Expected distinct full PostgreSQL, Skills, project and workspace PVCs")
    return result


def bindings(names):
    result = {}
    for name in sorted(names):
        pvc = get("pvc", name)
        require(pvc["status"]["phase"] == "Bound", f"Unbound PVC: {name}")
        volume = pvc["spec"]["volumeName"]
        pv = get("pv", volume)
        uid = pvc["metadata"]["uid"]
        require(pv["spec"]["claimRef"]["uid"] == uid, f"Unexpected PV binding: {name}")
        result[name] = [uid, volume, pv["metadata"]["uid"], "hostPath" in pv["spec"]]
    return result


def pods():
    return [p for p in get("pods")["items"] if p["status"].get("phase") not in ("Succeeded", "Failed")]


def app(pod):
    return pod["metadata"].get("labels", {}).get("app")


def database_id():
    database = next((p for p in pods() if app(p) == DATABASE and p["status"]["phase"] == "Running"), None)
    if database is None:
        return None
    return kube("exec", database["metadata"]["name"], "-c", "postgresql", "--", "sh", "-ec", CONTROL, "_", PG)


def revision(release):
    info = json.loads(run("helm", "status", release, "-n", APP, "-o", "json"))
    require(info["name"] == release and info["namespace"] == APP, "Helm release mismatch")
    return int(info["version"])


def capture(config, root):
    items = deployments()
    revisions = {}
    for release in (INFRA, APP):
        revisions[release] = revision(release)
        values = run("helm", "get", "values", release, "-n", APP, "--revision", str(revisions[release]), "-o", "json")
        write(config / (release + ".json"), json.loads(values) or {})
    volumes = {v["persistentVolumeClaim"]["claimName"] for item in items.values()
               for v in spec(item).get("volumes", []) if "persistentVolumeClaim" in v}
    services = {name: {"images": images(item), "replicas": item["spec"]["replicas"], "release": owner(item),
                       "ids": {}} for name, item in items.items()}
    mounted = claims(items)
    bound = bindings(volumes)
    nodes = {}
    for pod in pods():
        if app(pod) in services:
            for volume in pod["spec"].get("volumes", []):
                claim = volume.get("persistentVolumeClaim", {}).get("claimName")
                if claim in mounted.values() and bound[claim][3]:
                    node = pod["spec"]["nodeName"]
                    require(nodes.setdefault(claim, node) == node, f"Ambiguous hostPath nodes for {claim}")
            record = services[app(pod)]
            for status in pod["status"].get("containerStatuses", []):
                if status["name"] in record["images"] and status.get("imageID"):
                    record["ids"][status["name"]] = status["imageID"]
    cluster = database_id()
    require(cluster and cluster.isdigit(), "Cannot identify PostgreSQL cluster")
    config_images = services[CONFIG]["images"]
    return {"services": services, "image": config_images.get("nexent-management") or config_images[CONFIG], "cluster": cluster,
            "revisions": revisions, "claims": mounted, "bindings": bound, "nodes": nodes,
            "supabase": "nexent-supabase-db" in items}


def targets(meta):
    return {meta["claims"][path]: path for path in (PG, SKILLS, PROJECT)}


def pg_target(meta):
    return PG


def objects(work, manifest):
    # Use Helm's own YAML decoder. Never print rendered Secrets to the terminal.
    reader = work / "reader"
    (reader / "templates").mkdir(parents=True, exist_ok=True)
    (reader / "Chart.yaml").write_text("apiVersion: v2\nname: reader\nversion: 1.0.0\n")
    (reader / "manifest.txt").write_text(manifest)
    (reader / "templates/read.yaml").write_text(r"""
{{- $items := list -}}
{{- range regexSplit "(?m)^---[ \\t]*$" (.Files.Get "manifest.txt") -1 -}}
  {{- $item := fromYaml . -}}
  {{- if hasKey $item "Error" }}{{ fail "Bad release manifest" }}{{ end -}}
  {{- if $item.kind }}{{ $items = append $items $item }}{{ end -}}
{{- end -}}
{{ dict "kind" "List" "apiVersion" "v1" "items" $items | toJson }}
""")
    output = run("helm", "template", "reader", reader)
    return json.loads(output[output.index("{"):])["items"]


def chart_plan(meta, release, old, config, work):
    current = revision(release)
    require(current >= meta["revisions"][release], f"Unexpected revision for {release}")
    chart = work / release
    shutil.copytree(safe_dir(old / "deploy/k8s/helm" / release), chart,
                    ignore=shutil.ignore_patterns("generated-*.yaml"))
    # Physical recovery already contains the old schema. Exclude the migration Job.
    for template in ("sql-migration-job.yaml", "legacy-storage.yaml"):
        path = chart / "templates" / template
        if path.is_file():
            path.unlink()
    flags = [release, chart, "-n", APP, "-f", config / (release + ".json"), "--no-hooks"]
    rendered = objects(work, run("helm", "template", *flags, "--is-upgrade"))
    existing = objects(work, run("helm", "get", "manifest", release, "-n", APP))
    desired = {(obj["kind"], obj["metadata"]["name"]) for obj in rendered}
    retained = [obj for obj in existing if obj["kind"] in STORAGE and
                (obj["kind"], obj["metadata"]["name"]) not in desired]
    if retained:
        # Keep even new-only PVs in the Helm release. Helm must never prune them.
        (chart / "templates").mkdir(exist_ok=True)
        (chart / "retained.txt").write_text("\n---\n".join(map(json.dumps, retained)))
        (chart / "templates/retained.yaml").write_text('{{ .Files.Get "retained.txt" }}\n')
    desired = {obj["metadata"]["name"]: obj for obj in rendered if obj["kind"] == "Deployment"}
    recorded = {name: service["images"] for name, service in meta["services"].items() if service["release"] == release}
    require({name: images(item) for name, item in desired.items()} == recorded,
            f"Old chart deployments or images differ from {release} revision {meta['revisions'][release]}")
    if release == INFRA and current == meta["revisions"][release]:
        return None, desired
    command = ["helm", "upgrade", *flags, "--reset-values"]
    run(*command, "--dry-run=server")
    return command, desired


@contextmanager
def helper(plan, claim=None):
    volume = {"persistentVolumeClaim": {"claimName": claim}} if claim else {"emptyDir": {}}
    container = {"name": "restore", "image": plan["image"], "command": ["sleep", "3600"],
                 "volumeMounts": [{"name": "data", "mountPath": "/restore"}]}
    spec = {"restartPolicy": "Never", "containers": [container], "automountServiceAccountToken": False,
            "volumes": [{"name": "data", **volume}]}
    if claim is None:
        # Probe old application images without mounting business data or running their entrypoints.
        spec["initContainers"] = [
            {"name": f"image-{index}", "image": image, "imagePullPolicy": policy, "command": ["sh", "-c", "true"]}
            for index, (image, policy) in enumerate(plan["probes"])
        ]
    if claim in plan["meta"]["nodes"]:
        spec["nodeName"] = plan["meta"]["nodes"][claim]
    if plan["pullSecrets"]:
        spec["imagePullSecrets"] = plan["pullSecrets"]
    pod = {"apiVersion": "v1", "kind": "Pod", "metadata": {"generateName": "nexent-restore-"}, "spec": spec}
    name = kube("create", "-f", "-", "-o", "name", data=json.dumps(pod).encode())
    require(name.startswith("pod/nexent-restore-"), "Unexpected restore Pod")
    try:
        kube("wait", "--for=condition=Ready", name, "--timeout=180s")
        if claim is None:
            status = get(name)["status"]
            actual = {item["name"]: item["imageID"] for item in status.get("initContainerStatuses", [])}
            for index, expected in enumerate(plan["probes"].values()):
                require(actual.get(f"image-{index}") == expected, "Old application image ID mismatch")
            expected = plan["meta"]["services"][DATABASE]["ids"].get("postgresql")
            require(not expected or status["containerStatuses"][0]["imageID"] == expected, "PostgreSQL image ID mismatch")
        yield ["kubectl", "exec", "-n", APP, "-i", name, "--", "sh", "-ec"]
    finally:
        kube("delete", name, "--wait=true", "--timeout=180s", "--ignore-not-found")


def prepare(meta, config, old, sources, work, retry):
    items = deployments()
    require(bindings(meta["bindings"]) == meta["bindings"], "PVC or PV identity changed")
    mounted = claims(items, partial=True)
    require(PG in mounted and all(meta["claims"][path] == claim for path, claim in mounted.items()),
            "Current application PVC mounts changed")
    for pod in pods():
        for volume in pod["spec"].get("volumes", []):
            claim = volume.get("persistentVolumeClaim", {}).get("claimName")
            if claim in meta["nodes"]:
                require(pod["spec"].get("nodeName") == meta["nodes"][claim], "hostPath node changed")
    require(not any((app(p) or "").startswith(("nexent-sql-migrate", "nexent-system-bootstrap"))
                    for p in pods()), "A migration or bootstrap job is active")
    cluster = database_id()
    require(cluster == meta["cluster"] or cluster is None and (retry or items[DATABASE]["spec"]["replicas"] == 0),
            "Current PostgreSQL cluster mismatch")
    commands = {}
    rendered = {}
    for release in (INFRA, APP):
        commands[release], desired = chart_plan(meta, release, old, config, work)
        rendered.update(desired)
    require(claims(rendered) == meta["claims"], "Old chart uses different PVCs")
    probes = {}
    secrets = set()
    for name, item in rendered.items():
        secrets.update(entry["name"] for entry in spec(item).get("imagePullSecrets", []))
        if name not in WRITERS:
            continue
        for container in spec(item)["containers"]:
            expected = meta["services"][name]["ids"].get(container["name"])
            if expected:
                probes[container["image"], container.get("imagePullPolicy", "IfNotPresent")] = expected
    plan = {"meta": meta, "commands": commands, "image": meta["services"][DATABASE]["images"]["postgresql"],
            "probes": probes, "pullSecrets": [{"name": name} for name in sorted(secrets)]}
    with helper(plan) as execute:
        result = stream(sources[PG], *execute, "tar -C /restore -xf -; pg_verifybackup /restore; " + CONTROL,
                        "_", "/restore")
        require(result.splitlines()[-1:] == [meta["cluster"]], "Physical backup verification failed")
    return plan


def stop():
    items = deployments()
    for group in ([name for name in items if owner(items[name]) == APP and name in WRITERS], [DATABASE]):
        if not group:
            continue
        kube("scale", *["deployment/" + name for name in group], "--replicas=0")
        deadline = time.monotonic() + 300
        while True:
            current = deployments()
            if all(current[name]["spec"]["replicas"] == 0 and
                   not current[name].get("status", {}).get("replicas") for name in group) and not any(
                    app(p) in group for p in pods()):
                break
            require(time.monotonic() < deadline, "Pods did not terminate")
            time.sleep(2)


def restore_data(plan, sources, official):
    meta = plan["meta"]
    require(bindings(meta["bindings"]) == meta["bindings"], "Storage changed while stopping writers")
    for pod in pods():
        for volume in pod["spec"].get("volumes", []):
            require(volume.get("persistentVolumeClaim", {}).get("claimName") not in meta["claims"].values(),
                    "Another Pod still mounts recovery storage")
    for path, source in [*sources.items(), (WORKSPACE, official)]:
        with helper(plan, meta["claims"][path]) as execute:
            dest = "/restore"
            if path == WORKSPACE:
                dest += "/" + OFFICIAL
                run(*execute, 'test ! -L "$1"; mkdir -p "$1"', "_", dest)
            command = ('cd "$1"; test -w .; '
                       'find . -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +; tar -xf -')
            if path == PG:
                command += "; chown -R postgres:postgres .; chmod 700 .; pg_verifybackup ."
            stream(source, *execute, command, "_", dest)


def start(plan):
    for release in (INFRA, APP):
        if plan["commands"][release]:
            run(*plan["commands"][release])
        for name, service in plan["meta"]["services"].items():
            if service["release"] == release:
                kube("scale", "deployment/" + name, "--replicas=" + str(service["replicas"]))
                if service["replicas"]:
                    kube("rollout", "status", "deployment/" + name, "--timeout=300s")
        if release == INFRA:
            deadline = time.monotonic() + 300
            while True:
                try:
                    kube("exec", "deployment/" + DATABASE, "-c", "postgresql", "--", "pg_isready", "-q")
                    break
                except RuntimeError:
                    require(time.monotonic() < deadline, "PostgreSQL did not become ready")
                    time.sleep(2)
            require(database_id() == plan["meta"]["cluster"], "PostgreSQL did not recover the original cluster")


def verify(plan):
    meta = plan["meta"]
    require(bindings(meta["bindings"]) == meta["bindings"], "Restored storage mismatch")
    active = pods()
    for name, service in meta["services"].items():
        if name in WRITERS | {DATABASE}:
            ready = [p for p in active if app(p) == name and not p["metadata"].get("deletionTimestamp")]
            require(len(ready) == service["replicas"], f"Replica count differs for {name}")
        for pod in (p for p in active if app(p) == name):
            for status in pod["status"].get("containerStatuses", []):
                expected = service["ids"].get(status["name"])
                require(not expected or status["imageID"] == expected, f"Unexpected image ID for {name}")
