# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Install one current Web package inside clean, disposable offline VMs."""

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import PurePosixPath
from urllib.parse import urlsplit
import re
import shutil
import socket
import ssl
import subprocess
import time
from uuid import uuid4

import httpx
from websockets.exceptions import ConnectionClosed, InvalidHandshake
from websockets.sync.client import connect
import yaml

from shared.asset_registry import AssetDependencyError
from shared.config import load_secret_env

CASE = "DEPLOY-WEB-STATIC-D5-001"
WEB_ACCESS_LOG = "/mnt/nexent-data/logs/web/nexent_web.log"


def missing(detail):
    return AssetDependencyError("deployment", "web_static_lab", CASE, detail=detail)


def failure_summary(result):
    # Keep deployment-stage errors only. Never include command arguments, request
    # bodies, shell assignments, credential lines, terminal escapes or long opaque values.
    secrets = [str(value) for value in load_secret_env().values() if value]
    messages = []
    for line in (result.stdout + "\n" + result.stderr).splitlines():
        if not re.search(r"error|fail|denied|not found|cannot|unable|unsupported|unknown|invalid|not installed",
                         line, re.IGNORECASE):
            continue
        if re.search(r"passw|secret|token|credential|authorization|bearer|private.?key|postgres://|://[^/]+@",
                     line, re.IGNORECASE):
            continue
        for value in secrets:
            line = line.replace(value, "[redacted]")
        line = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", line)
        line = re.sub(r"[a-zA-Z0-9_+=/-]{32,}|https?://\S+\?\S+", "[redacted]", line)
        if line.strip():
            messages.append(line.strip()[:220])
    return " | ".join(dict.fromkeys(messages[-10:]))


def command(argv, *, timeout=90, check=True, stdin=None):
    result = subprocess.run(argv, input=stdin, capture_output=True, timeout=timeout, text=True)
    if check and result.returncode:
        # Command output from deployment tools may contain credentials.
        # Only report an operation name, never the payload passed to it.
        if argv[:2] == ["orbctl", "run"]:
            operation = argv[8:10]
        elif argv[:2] == ["incus", "exec"]:
            operation = argv[4:6]
        else:
            operation = argv[:2]
        label = " ".join(PurePosixPath(str(part)).name for part in operation if str(part).isascii())[:90]
        detail = failure_summary(result)
        raise RuntimeError(f"Lab operation {label} failed with exit code {result.returncode}: {detail}")
    return result


def eventually(read, seconds=180):
    deadline = time.monotonic() + seconds
    while True:
        result = read()
        if result:
            return result
        if time.monotonic() >= deadline:
            raise AssertionError("Timed out waiting for the selected Web deployment")
        time.sleep(0.3)


def wait_for_guest_boot(guest):
    def ready():
        try:
            return guest("true", timeout=10, check=False).returncode == 0
        except subprocess.TimeoutExpired:
            return False

    eventually(ready)


@contextmanager
def disposable_vm(lab, on_cleaned):
    snapshot = lab["snapshot"]
    provider = lab.get("provider", "incus")
    name = "web-d5-" + uuid4().hex[:20]
    if provider == "orbstack":
        if not shutil.which("orbctl") or not re.fullmatch(r"[a-zA-Z0-9][\w.-]*", snapshot):
            raise missing("The offline lab needs the configured OrbStack test template")
        if command(["orbctl", "clone", snapshot, name], timeout=600, check=False).returncode:
            raise missing("Cannot clone the configured OrbStack test template")
        try:
            def guest(*args, **options):
                return command(["orbctl", "run", "-m", name, "-u", "root", "-w", "/", *map(str, args)], **options)
            wait_for_guest_boot(guest)
            yield guest
        finally:
            command(["orbctl", "delete", "--force", name], timeout=180)
            assert name not in command(["orbctl", "list", "-q"]).stdout.splitlines()
            on_cleaned()
        return
    if provider != "incus" or not shutil.which("incus"):
        raise missing("The offline lab needs an Incus client and its prepared VM snapshot")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", snapshot):
        raise missing("Select an existing local VM/snapshot in the lab profile")
    created = command(["incus", "copy", snapshot, name], timeout=600, check=False)
    if created.returncode:
        raise missing("Cannot clone the configured offline VM snapshot")
    try:
        command(["incus", "start", name], timeout=120)
        def guest(*args, **options):
            return command(["incus", "exec", name, "--", *map(str, args)], **options)
        wait_for_guest_boot(guest)
        yield guest
    finally:
        command(["incus", "delete", "--force", name], timeout=180)
        remaining = json.loads(command(["incus", "list", name, "--format", "json"]).stdout)
        assert all(item["name"] != name for item in remaining)
        on_cleaned()


def request_page(client, origin):
    try:
        response = client.get(origin + "/zh/newchat", timeout=2)
        return response.is_success and "text/html" in response.headers.get("content-type", "")
    except httpx.RequestError:
        return False


def opposite(origin):
    return ("http" if origin.startswith("https:") else "https") + ":" + origin.split(":", 1)[1]


def tls_context():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def voice(client, origin):
    ws_url = "ws" + origin.removeprefix("http") + "/api/voice/stt/ws"
    headers = client.build_request("GET", origin + "/api/voice/stt/ws").headers
    return connect(ws_url, ssl=tls_context() if ws_url.startswith("wss:") else None,
                   additional_headers={"Cookie": headers.get("cookie", "")}, open_timeout=3, close_timeout=1,
                   proxy=None)


def ready_voice(client, origin):
    def open_connection():
        connection = None
        try:
            connection = voice(client, origin)
            if connection.ping().wait(2):
                return connection
        except (InvalidHandshake, OSError, TimeoutError, EOFError, ConnectionClosed):
            pass
        if connection is not None:
            connection.close()
        return None
    return eventually(open_connection, seconds=60)


def assert_one_protocol(client, origin):
    eventually(lambda: request_page(client, origin))
    page = client.get(origin + "/zh/newchat")
    scripts = re.findall(r'<script[^>]+src="([^"]+)"', page.text)
    assert scripts, "The page contained no loadable application bundle"
    script = client.get(str(page.url.join(scripts[0])))
    assert script.is_success and "javascript" in script.headers.get("content-type", "")
    # A redirect is also a failed single-protocol contract.
    wrong = opposite(origin)
    try:
        result = client.get(wrong + "/zh/newchat", timeout=2)
    except httpx.RequestError:
        pass
    else:
        assert result.status_code >= 400
    ready_voice(client, origin).close()
    try:
        wrong_ws = voice(client, wrong)
    except (InvalidHandshake, OSError, TimeoutError, EOFError):
        pass
    else:
        wrong_ws.close()
        raise AssertionError("The wrong WebSocket protocol was accepted")


class Release:
    def __init__(self, guest, variant, profile, record):
        self.guest, self.variant, self.profile = guest, variant, profile
        self.record = record
        self.kubernetes = variant == "helm"
        self.target = "k8s" if self.kubernetes else "docker"
        self.bundle = PurePosixPath(profile["bundle"])
        self.manifest = {}
        self.root = "/var/tmp/nexent-web-d5"
        self.host = ""

    def kubectl(self, *args, **kw):
        return self.guest("kubectl", "-n", "nexent", *args, **kw)

    def exec_management(self, *args, **kw):
        if self.kubernetes:
            return self.kubectl("exec", "deployment/nexent-config", "-c", "nexent-config", "--", *args, **kw)
        return self.guest("docker", "exec", "nexent-config", *args, **kw)

    def check_guest_docker(self):
        if shutil.which("docker"):
            parent = command(["docker", "info", "--format", "{{.ID}}"], check=False)
            guest_id = self.guest("docker", "info", "--format", "{{.ID}}").stdout.strip()
            if parent.returncode == 0 and guest_id == parent.stdout.strip():
                raise missing("The guest Docker CLI points at the controller daemon")

    def preflight(self):
        self.guest("curl", "--version")
        public = self.guest("curl", "--noproxy", "*", "-ksS", "--max-time", "4", "-o", "/dev/null",
                            "https://registry-1.docker.io/v2/", check=False)
        if public.returncode == 0:
            raise missing("The fixture can reach a public image registry; use an offline lab snapshot")
        self.record("offline-preflight", public_registry_reachable=False)
        local_addresses = self.guest("hostname", "-I").stdout.split()
        if self.kubernetes:
            if self.profile.get("start_k3s"):
                self.guest("systemctl", "start", "k3s", timeout=180)
                eventually(lambda: self.guest("kubectl", "get", "nodes", "-o", "name", check=False).stdout.strip())
                self.guest("kubectl", "wait", "--for=condition=Ready", "nodes", "--all", "--timeout=180s")
            server = self.guest("kubectl", "config", "view", "--minify", "-o",
                                "jsonpath={.clusters[0].cluster.server}").stdout.strip()
            if urlsplit(server).hostname not in {"localhost", "127.0.0.1", "::1", *local_addresses}:
                raise missing("The cloned guest must use its own Kubernetes API")
        else:
            if self.guest("pgrep", "-x", "dockerd", check=False).returncode:
                self.guest("systemctl", "start", "docker", timeout=120)
            eventually(lambda: self.guest("pgrep", "-x", "dockerd", check=False).returncode == 0)
            self.check_guest_docker()
            driver = self.profile.get("docker_storage_driver") or os.environ.get("NEXENT_WEB_D5_DOCKER_DRIVER")
            if driver and self.guest("docker", "info", "--format", "{{.Driver}}").stdout.strip() != driver:
                if driver not in {"vfs", "fuse-overlayfs"} or self.guest("docker", "ps", "-aq").stdout.strip():
                    raise missing("Select a supported driver on the empty test guest")
                self.guest("python3", "-c",
                           "import json,sys; from pathlib import Path; p=Path('/etc/docker/daemon.json'); "
                           "cfg=json.loads(p.read_text()) if p.exists() else {}; cfg['storage-driver']=sys.argv[1]; "
                           "cfg.setdefault('features',{})['containerd-snapshotter']=False; p.write_text(json.dumps(cfg))",
                           driver)
                self.guest("systemctl", "restart", "docker", timeout=120)
                assert self.guest("docker", "info", "--format", "{{.Driver}}").stdout.strip() == driver
        if self.kubernetes:
            namespaces = json.loads(self.guest("kubectl", "get", "namespaces", "-o", "json").stdout)["items"]
            if any(row["metadata"]["name"] == "nexent" for row in namespaces):
                raise missing("The VM snapshot must start without a Nexent installation")
            nodes = json.loads(self.guest("kubectl", "get", "nodes", "-o", "json").stdout)["items"]
            if len(nodes) != 1:
                raise missing("This offline VM fixture imports its bundle on the single guest Kubernetes node")
            node_ips = [item["address"] for item in nodes[0]["status"]["addresses"] if item["type"] == "InternalIP"]
            if not node_ips:
                raise missing("The offline Kubernetes node needs a reachable InternalIP")
            self.host = node_ips[0]
        elif self.guest("docker", "ps", "-aq", "--filter", "name=nexent-").stdout.strip():
            raise missing("The cloned Docker fixture already contains a Nexent stack")
        else:
            self.host = local_addresses[0]
        self.guest("test", "-x", self.bundle / "deploy.sh")
        self.guest("test", "-s", self.bundle / "manifest.yaml")
        self.guest("mkdir", "-p", self.root)
        self.guest("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
                   "-subj", "/CN=web-static-d5", "-keyout", self.root + "/custom.key", "-out", self.root + "/custom.pem")
        if ":" in self.host:
            self.host = "[" + self.host + "]"

    def load(self):
        self.manifest = yaml.safe_load(self.guest("cat", self.bundle / "manifest.yaml").stdout)
        images = [ref.rsplit("/", 1)[-1].split(":")[0] for ref in self.manifest["images"]]
        assert images.count("nexent-web") == 1 and "nexent-gateway" in images
        assert "nginx" not in images, "Web must ship without a separate TLS proxy image"
        load = ["bash", self.bundle / "load-images.sh", self.target]
        if self.kubernetes and self.profile.get("containerd_snapshotter"):
            load = ["env", "CONTAINERD_SNAPSHOTTER=" + self.profile["containerd_snapshotter"], *load]
        self.guest(*load, timeout=1200)
        checksum = self.guest("sha256sum", self.bundle / "checksums.txt").stdout.split()[0]
        self.record("images-loaded", version=self.manifest["version"], count=len(images), archive_index_sha256=checksum)

    def deploy(self, mode):
        args = ["bash", self.bundle / "deploy.sh", "--defaults", self.target, "--https-mode", mode,
                "--app-version", self.manifest["version"], "--components", self.manifest["components"],
                "--image-source", self.manifest["imageSource"], "--sandbox-mode", "disabled"]
        if self.kubernetes:
            persistence = self.profile.get("persistence_mode", "dynamic")
            args.extend(["--persistence-mode", persistence, "--runtime-replicas", "1"])
            if persistence == "dynamic":
                args.extend(["--storage-class", self.profile["storage_class"]])
        else:
            args.extend(["--root-dir", self.root, "--port-policy", self.variant])
        if mode == "custom":
            args.extend(["--https-cert-file", self.root + "/custom.pem", "--https-key-file", self.root + "/custom.key"])
        self.record("deployment-started", mode=mode)
        result = self.guest(*args, timeout=1800, check=False)
        self.record("deployment-finished", mode=mode, exit_code=result.returncode)
        if result.returncode:
            raise RuntimeError(f"{self.variant} {mode} deployment failed: {failure_summary(result)}")

    def resource(self, kind, name):
        return json.loads(self.kubectl("get", kind, name, "-o", "json").stdout)

    def web_pod_uid(self):
        uid, = self.kubectl("get", "pods", "-l", "app=nexent-web", "-o",
                            "jsonpath={.items[*].metadata.uid}").stdout.split()
        return uid

    def check_two_web_replicas(self, verify_logs):
        workload = "deployment/nexent-web"
        original = self.resource("deployment", "nexent-web")["spec"]["replicas"]

        def ready_pods(count):
            pods = json.loads(self.kubectl("get", "pods", "-l", "app=nexent-web", "-o", "json").stdout)["items"]
            if len(pods) == count and all(any(condition["type"] == "Ready" and condition["status"] == "True"
                                              for condition in pod["status"].get("conditions", [])) for pod in pods):
                return {pod["metadata"]["name"]: pod["metadata"]["uid"] for pod in pods}

        def execute(pod, *args):
            return self.kubectl("exec", pod, "-c", "nexent-web", "--", *args).stdout

        try:
            self.kubectl("scale", workload, "--replicas=2")
            verify_logs(eventually(lambda: ready_pods(2)), execute)
        finally:
            self.kubectl("scale", workload, f"--replicas={original}")
            eventually(lambda: ready_pods(original))
        self.record("web-replica-log-rotation", replicas=2, restored_replicas=original)

    def latest_web_health_head_entry(self):
        return self.kubectl("exec", "deployment/nexent-web", "-c", "nexent-web", "--",
                            "awk", '$3 == "/healthz" && $4 == "HEAD" && $5 == 200 { entry = $0 } END { print entry }',
                            WEB_ACCESS_LOG).stdout.strip()

    def assert_web_request_retained(self, uid, log_entry):
        self.kubectl("exec", "deployment/nexent-web", "-c", "nexent-web", "--", "sh", "-ec",
                     'for file in "$1" "$1".[0-9]*; do '
                     'if [ -f "$file" ] && grep -Fxq -- "$2" "$file"; then exit 0; fi; '
                     'done; exit 1',
                     "sh", f"/mnt/nexent-data/logs/web-history/{uid}/nexent_web.log", log_entry)

    def origin(self, scheme):
        port = 30000 if self.kubernetes else 3000
        return f"{scheme}://{self.host}:{port}"

    def inspect_web(self, scheme, origin, mode):
        if self.kubernetes:
            service = self.resource("service", "nexent-web")["spec"]
            pod = self.resource("deployment", "nexent-web")["spec"]["template"]["spec"]
            assert len(pod["containers"]) == 1
            web, = pod["containers"]
            assert [p["containerPort"] for p in web["ports"]] == [3000]
            port, = service["ports"]
            assert port["port"] == 3000 and port["targetPort"] in {3000, web["ports"][0]["name"]}
            assert service["type"] == "NodePort" and port["nodePort"] == 30000
            assert web["imagePullPolicy"] == "Never"
            for key in ("startupProbe", "livenessProbe", "readinessProbe"):
                probe = web[key]["httpGet"]
                assert probe["port"] in {3000, web["ports"][0]["name"]} and probe.get("scheme", "HTTP") == scheme.upper()
            self.kubectl("wait", "--for=condition=available", "deployment/nexent-web", "--timeout=120s")
            assert not self.kubectl("get", "deployment", "nexent-nginx", "--ignore-not-found", "-o", "name").stdout.strip()
        else:
            config = json.loads(self.guest("docker", "inspect", "nexent-web").stdout)[0]
            assert set(config["NetworkSettings"]["Ports"]) == {"3000/tcp"}
            assert {p["HostPort"] for p in config["NetworkSettings"]["Ports"]["3000/tcp"]} == {"3000"}
            assert not self.guest("docker", "ps", "-q", "--filter", "name=^/nexent-nginx$").stdout.strip()
        if scheme == "https":
            if self.kubernetes:
                pem = base64.b64decode(self.resource("secret", "nexent-web-tls")["data"]["server.pem"]).decode()
            else:
                pem = self.guest("docker", "exec", "nexent-web", "cat", "/etc/nginx/ssl/server.pem").stdout
            custom = self.guest("cat", self.root + "/custom.pem").stdout
            assert (ssl.PEM_cert_to_DER_cert(custom) == ssl.PEM_cert_to_DER_cert(pem)) == (mode == "custom")
            url = urlsplit(origin)
            with socket.create_connection((url.hostname, url.port), timeout=3) as sock:
                with tls_context().wrap_socket(sock, server_hostname=url.hostname) as secure:
                    assert secure.getpeercert(True) == ssl.PEM_cert_to_DER_cert(pem)
        self.exec_management("python", "-c", "from urllib.request import urlopen; "
                             "assert urlopen('http://nexent-gateway:5013/health/ready',timeout=5).status==200; "
                             "assert urlopen('http://nexent-gateway:5013/nb/v1/health',timeout=10).status==200")


def sign_in(client, origin, profile):
    variable = profile.get("admin_password_env", "NEXENT_WEB_D5_ADMIN_PASSWORD")
    password = os.environ.get(variable) or load_secret_env().get(variable)
    if not password:
        raise missing("Set the test administrator password for the offline fixture")
    def authenticate():
        try:
            response = client.post(origin + "/api/user/signin",
                                   json={"email": profile.get("admin_email", "suadmin@nexent.com"), "password": password})
        except httpx.RequestError:
            return None
        return None if response.status_code in {502, 503, 504} else response

    response = eventually(authenticate, seconds=60)
    assert response.status_code == 200, f"Fresh deployment sign-in returned HTTP {response.status_code}"
    refresh = client.post(origin + "/api/user/refresh_token", headers={"Origin": origin, "X-Refresh-Request-Id": uuid4().hex})
    assert refresh.status_code == 200, f"Same-origin session refresh returned HTTP {refresh.status_code}"
    return response.json()["data"]["user"]["id"]


def observe_switch(release, client, before, target, action):
    """Observe both live entry protocols and the old established connection throughout the cutover."""
    seen_new = False
    observations = 0
    with ready_voice(client, before) as current:
        assert current.ping().wait(2)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(action)
            while True:
                old = request_page(client, before)
                new = request_page(client, target)
                if new:
                    # Recheck after observing the new page; sequential samples can straddle a legitimate cutover.
                    assert not request_page(client, before)
                    try:
                        still_connected = current.ping().wait(1)
                    except (ConnectionClosed, OSError):
                        still_connected = False
                    assert not still_connected, "An established connection survived the new protocol becoming public"
                    seen_new = True
                elif seen_new:
                    assert not old, "The old protocol reappeared during cutover"
                observations += 1
                if future.done():
                    future.result()
                    break
                time.sleep(0.15)
    assert observations > 0
    return observations


def web_pod_logged(release, pod, pattern):
    for previous in ((), ("--previous",)):
        logs = release.kubectl("logs", pod["metadata"]["name"], "-c", "nexent-web", *previous, "--tail=100", check=False)
        if logs.returncode == 0 and re.search(pattern, logs.stdout, re.IGNORECASE):
            return True
    return False


def wrong_kubernetes_certificates(release, client, origin):
    """Cold-start the real Web Deployment with each bad Secret, then recover its original certificate."""
    service = release.resource("deployment", "nexent-web")
    replicas = service["spec"]["replicas"]
    valid = release.resource("secret", "nexent-web-tls")["data"]
    assert replicas > 0
    release.guest("openssl", "genrsa", "-out", release.root + "/mismatch.key", "2048")
    mismatch_key = base64.b64encode(release.guest("cat", release.root + "/mismatch.key").stdout.encode()).decode()

    def stop():
        release.kubectl("scale", "deployment/nexent-web", "--replicas=0")
        eventually(lambda: not json.loads(release.kubectl("get", "pods", "-l", "app=nexent-web", "-o", "json").stdout)["items"])

    def set_data(data):
        patch = [{"op": "replace", "path": "/data", "value": data}]
        release.kubectl("patch", "secret", "nexent-web-tls", "--type=json", "--patch-file=/dev/stdin", stdin=json.dumps(patch))

    def endpoints_ready():
        endpoints = release.resource("endpoints", "nexent-web")
        return any(subset.get("addresses") for subset in endpoints.get("subsets", []))

    def failed(pattern):
        pods = json.loads(release.kubectl("get", "pods", "-l", "app=nexent-web", "-o", "json").stdout)["items"]
        for pod in pods:
            for container in pod["status"].get("containerStatuses", []):
                waiting = container["state"].get("waiting", {}).get("reason")
                if (container["name"] == "nexent-web" and (container["restartCount"] or waiting == "CrashLoopBackOff")
                        and web_pod_logged(release, pod, pattern)):
                    return True
        return False

    failures = (
        ("certificate-missing", {"server.key": valid["server.key"]},
         r"(?=[^\n]*server\.pem)[^\n]*(?:No such file or directory|could not open file)"),
        ("certificate-invalid", {**valid, "server.pem": base64.b64encode(b"bad").decode()},
         r"(?:could not (?:find|read) certificate|unable to load certificate)[^\n]*server\.pem"),
        ("certificate-key-mismatch", {**valid, "server.key": mismatch_key}, r"key values mismatch"),
    )
    for category, data, pattern in failures:
        stop()
        try:
            set_data(data)
            release.kubectl("scale", "deployment/nexent-web", f"--replicas={replicas}")
            try:
                eventually(lambda: failed(pattern))
            except AssertionError:
                raise AssertionError(f"Web did not report the injected TLS fault: {category}") from None
            release.record("expected-tls-fault", category=category)
            assert not endpoints_ready()
            assert not request_page(client, origin) and not request_page(client, opposite(origin))
            for url in (origin, opposite(origin)):
                try:
                    connection = voice(client, url)
                except (InvalidHandshake, OSError, TimeoutError, EOFError):
                    continue
                connection.close()
                raise AssertionError("An unready Web pod with an invalid TLS Secret upgraded a voice connection")
        finally:
            stop()
            set_data(valid)
            release.kubectl("scale", "deployment/nexent-web", f"--replicas={replicas}")
        assert_one_protocol(client, origin)


def assert_independent_web_logs(pods, exec_web):
    """Exercise the image's rotation configuration on two live replicas of one release."""
    assert len(pods) == len(set(pods.values())) == 2
    directory = "/mnt/nexent-data/logs/web"
    history = "/mnt/nexent-data/logs/web-history"
    markers = {pod: f"/assets/d5-{uuid4().hex}.js" for pod in pods}

    def request(pod, path):
        status = exec_web(pod, "curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}",
                          "http://127.0.0.1:3000" + path)
        assert status == "404"

    def logged(pod, filename, path):
        return f" {path} GET 404 " in exec_web(pod, "cat", filename)

    for pod, uid in pods.items():
        assert exec_web(pod, "printenv", "POD_UID").strip() == uid
        mount_opts = exec_web(pod, "awk", "-v", f"path={history}", "$5 == path {print $6}", "/proc/self/mountinfo")
        assert "ro" in mount_opts.strip().split(",")
        request(pod, markers[pod])

    def rotate(pod):
        for suffix in ("", "_error", "_crond"):
            exec_web(pod, "logrotate", "--force", "--wait-for-state-lock", "--state",
                     f"{directory}/.logrotate{suffix}.status", f"/run/nexent-web/logrotate{suffix}.conf")

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(rotate, pods))

    for pod in pods:
        peer = next(other for other in pods if other != pod)
        peer_view = f"{history}/{pods[pod]}"
        for suffix in ("", "_error", "_crond"):
            filename = f"nexent_web{suffix}.log"
            state = f".logrotate{suffix}.status"
            assert filename in exec_web(peer, "cat", f"{peer_view}/{state}")
            archive = exec_web(peer, "cat", f"{peer_view}/{filename}.1")
            if suffix == "_crond":
                assert "crond:" in archive
            else:
                assert markers[pod] in archive and markers[peer] not in archive

    for pod in pods:
        path = markers[pod] + ".after"

        def reopened():
            request(pod, path)
            return all(logged(pod, f"{directory}/nexent_web{suffix}.log", path) for suffix in ("", "_error"))

        eventually(reopened, seconds=10)
    for pod in pods:
        peer = next(other for other in pods if other != pod)
        for suffix in ("", "_error"):
            assert not logged(pod, f"{directory}/nexent_web{suffix}.log", markers[peer] + ".after")


def deployment_trial(variant, profile, evidence, verify_replica_logs):
    if not profile.get("enabled") or variant not in profile.get("labs", {}):
        raise missing(f"Enable and configure the dedicated {variant} offline VM snapshot")
    lab = profile["labs"][variant]
    if not lab.get("bundle") or not PurePosixPath(lab["bundle"]).is_absolute():
        raise missing("Set bundle to the absolute path of the current offline package inside the test VM")
    events = []
    start_time = time.monotonic()

    def record(operation, **values):
        events.append({"operation": operation, "elapsed_seconds": round(time.monotonic() - start_time, 2), **values})
        evidence("web-stages-" + variant, {"events": events})

    def cleaned():
        evidence("web-cleanup-" + variant, {"owned_guest_removed": True})

    @contextmanager
    def diagnose(guest):
        try:
            yield
        except Exception:
            if variant == "helm":
                columns = ("custom-columns=NAME:.metadata.name,PHASE:.status.phase,"
                           "READY:.status.containerStatuses[*].ready,RESTARTS:.status.containerStatuses[*].restartCount,"
                           "LAST_EXIT:.status.containerStatuses[*].lastState.terminated.reason")
                try:
                    pods = guest("kubectl", "get", "pods", "-n", "nexent", "-o", columns, "--no-headers",
                                 "--request-timeout=5s", check=False, timeout=10)
                    evidence("web-failure-helm", {"pods": pods.stdout.splitlines()})
                except (OSError, subprocess.SubprocessError):
                    pass
            else:
                inventory = guest("docker", "ps", "-a", "--format", "{{.Names}} {{.Status}}", check=False).stdout
                errors = {}
                for service in ("nexent-config", "nexent-runtime", "nexent-gateway", "nexent-web"):
                    result = guest("docker", "logs", "--tail", "150", service, check=False)
                    errors[service] = failure_summary(result)
                evidence("web-failure-" + variant, {"containers": inventory.splitlines(), "errors": errors})
            raise

    with (disposable_vm(lab, cleaned) as guest, diagnose(guest),
          httpx.Client(verify=False, trust_env=False, timeout=20) as client):
        release = Release(guest, variant, lab, record)
        release.preflight()
        start = release.guest("date", "+%s").stdout.strip()
        release.load()
        release.deploy("disabled")
        origin = release.origin("http")
        eventually(lambda: request_page(client, origin))
        admin = sign_in(client, origin, lab)
        assert_one_protocol(client, origin)
        release.inspect_web("http", origin, "disabled")

        release.deploy("disabled")
        eventually(lambda: request_page(client, origin))
        assert sign_in(client, origin, lab) == admin
        assert_one_protocol(client, origin)
        release.inspect_web("http", origin, "disabled")
        samples = []
        if release.kubernetes:
            release.check_two_web_replicas(verify_replica_logs)
            old_web_uid = release.web_pod_uid()
            assert client.head(origin + "/healthz").is_success
            health_log_entry = eventually(release.latest_web_health_head_entry, seconds=10)
        for mode in ("self-signed", "disabled", "custom"):
            scheme = "http" if mode == "disabled" else "https"
            target = release.origin(scheme)
            samples.append(observe_switch(release, client, origin, target, lambda: release.deploy(mode)))
            assert sign_in(client, target, lab) == admin
            assert_one_protocol(client, target)
            release.inspect_web(scheme, target, mode)
            if release.kubernetes and mode == "self-signed":
                assert release.web_pod_uid() != old_web_uid
                release.assert_web_request_retained(old_web_uid, health_log_entry)
                record("web-access-log-retained", web_pod_replaced=True)
            origin = target
        if release.kubernetes:
            wrong_kubernetes_certificates(release, client, origin)
        else:
            end = release.guest("date", "+%s").stdout.strip()
            pulls = release.guest("docker", "events", "--since", start, "--until", end,
                                  "--filter", "type=image", "--filter", "event=pull", "--format", "{{.Action}}").stdout
            assert not pulls.strip(), "The offline deployment attempted an external image pull"
        evidence("web-deployment-" + variant, {"protocol_transition_samples": samples, "version": release.manifest["version"]})
